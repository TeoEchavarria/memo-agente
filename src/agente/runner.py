"""Ejecuta un job declarativo (ver jobs.py): las tasks en orden de dependencias, con los estados de Databricks.

Tipos de task que ejecuta:
  python_wheel_task (entry_point process_google_tasks) -> la corrida de siempre sobre la lista CLAUDE de Google Tasks
  spark_python_task    -> un script .py del workspace (ver guiones.py)
  notebook_task        -> una tarea-agente: un `claude -p` con el prompt del archivo, las skills y los MCP elegidos
  run_job_task         -> dispara otro job y espera su resultado (asi se encadenan los jobs)
  condition_task       -> compara dos valores; las tasks dependientes usan `outcome: "true"|"false"`
Cualquier otro tipo de Databricks se salta (queda "Skipped") sin perder nada del YAML."""
from __future__ import annotations

import json
import logging
import os
import re
import threading
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

from . import corrida, declaracion, entrada, eventos, guiones, jobs as J, limite_plan
from .api import MemoAPI, TopeAgotado
from .config import Config, Politica
from .ejecutor import ejecutar

log = logging.getLogger("agente.runner")
HISTORIAL = 50
ESQUEMA_PROMPT = {"type": "object", "properties": {"result": {"type": "string", "description": "El resultado de la tarea, en texto."}},
                  "required": ["result"], "additionalProperties": False}
SISTEMA_BASE = "Eres un agente que ejecuta una tarea de un job. Responde solo con el resultado pedido, sin preambulos."
RESERVADOS = {"skills", "mcp_servers", "max_usd"}


def ahora_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


# ------------------------------------------------------------------ estado que lee la interfaz (solo metadatos)
class Estado:
    def __init__(self, cfg: Config):
        self._cerrojo = threading.RLock()
        self.ruta = cfg.workdir / "jobs-estado.json"
        try:
            self.datos = json.loads(self.ruta.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            self.datos = {}
        self.datos.setdefault("jobs", {})
        self.datos.setdefault("atendidos", [])

    def job(self, clave: str) -> dict:
        return self.datos["jobs"].setdefault(clave, {"runs": []})

    def guardar(self) -> None:
        with self._cerrojo:                      # varios hilos (seguimiento de eventos, agentes en paralelo) escriben el mismo archivo
            self.datos["actualizado"] = ahora_iso()
            self.datos["atendidos"] = self.datos["atendidos"][-200:]
            try:
                self.ruta.parent.mkdir(parents=True, exist_ok=True)
                tmp = self.ruta.with_suffix(".tmp")
                tmp.write_text(json.dumps(self.datos), encoding="utf-8")
                os.replace(tmp, self.ruta)
            except (OSError, TypeError, ValueError, RuntimeError) as e:   # RuntimeError: otro hilo toco el dict mientras se serializaba
                log.warning("no pude escribir el estado de los jobs: %s", e)

    def cerrar_huerfanos(self) -> int:
        """Un run que sigue en `Running` cuando el proceso arranca es de una ejecucion anterior que se corto (contenedor parado, reinicio): no puede
        seguir corriendo. Se marca `Failed` con el motivo, junto con sus tasks. Solo lo llama el bucle permanente al arrancar. Devuelve cuantos cerro."""
        n = 0
        for reg in self.datos["jobs"].values():
            for run in reg.get("runs", []):
                if run.get("estado") == "Running" and not run.get("fin"):
                    run.update(estado="Failed", fin=ahora_iso(), error="Interrupted: the agent was restarted while this run was in progress.")
                    for fila in run.get("tareas", []):
                        if fila.get("estado") in ("Running", "Pending"):
                            fila.update(estado="Failed" if fila["estado"] == "Running" else "Skipped", fin=ahora_iso(),
                                        error=fila.get("error") or "Interrupted: the agent was restarted.")
                    n += 1
        if n:
            self.guardar()
        return n

    def ultimo_disparo(self, clave: str) -> datetime | None:
        try:
            return datetime.fromisoformat(self.job(clave)["ultimo_disparo"])
        except (KeyError, ValueError, TypeError):
            return None


# ------------------------------------------------------------------ interpolacion
_REF = re.compile(r"\{\{\s*([A-Za-z0-9_.\-]+)\s*\}\}")


def interpolar(texto: str, params: dict, valores: dict, locales: dict | None = None) -> str:
    """{{job.parameters.x}}, {{tasks.k.values.v}}, {{tasks.k.output}} y {{x}} (parametros de la propia task)."""
    def f(m):
        ref = m.group(1)
        if ref.startswith("job.parameters."):
            return str(params.get(ref[len("job.parameters."):], m.group(0)))
        mm = re.fullmatch(r"tasks\.([^.]+)\.(?:values\.)?(.+)", ref)
        if mm:
            clave, campo = mm.groups()
            return str((valores.get(clave) or {}).get("output" if campo == "output" else campo, m.group(0)))
        return str((locales or {}).get(ref, m.group(0)))
    return _REF.sub(f, texto)


def _comparar(op: str, a: str, b: str) -> bool:
    try:
        x, y = float(a), float(b)
    except ValueError:
        x, y = a, b
    return {"EQUAL_TO": x == y, "NOT_EQUAL": x != y, "GREATER_THAN": x > y, "GREATER_THAN_OR_EQUAL": x >= y,
            "LESS_THAN": x < y, "LESS_THAN_OR_EQUAL": x <= y}[op]


# ------------------------------------------------------------------ dependencias (run_if)
def _categoria(estado: str) -> str:
    return "ok" if estado == "Succeeded" else "fail" if estado in ("Failed", "Upstream failed") else "skip"


def decidir(t: J.Tarea, estados: dict, valores: dict) -> str | None:
    """None = se ejecuta; si no, el estado final de la task sin ejecutarla ("Upstream failed" o "Excluded")."""
    if not t.depende:
        return None
    cats = []
    for dk, outcome in t.depende:
        c = _categoria(estados[dk])
        if c == "ok" and outcome is not None and str((valores.get(dk) or {}).get("outcome")) != outcome:
            c = "skip"                                         # la condicion fue por la otra rama
        cats.append(c)
    n_ok, n_fail = cats.count("ok"), cats.count("fail")
    cumple = {"ALL_SUCCESS": n_ok == len(cats), "ALL_DONE": True, "AT_LEAST_ONE_SUCCESS": n_ok > 0,
              "NONE_FAILED": n_fail == 0, "AT_LEAST_ONE_FAILED": n_fail > 0, "ALL_FAILED": n_fail == len(cats)}[t.run_if]
    if cumple:
        return None
    return "Upstream failed" if n_fail else "Excluded"


# ------------------------------------------------------------------ tasks
class Ctx:
    def __init__(self, cfg: Config, api: MemoAPI, pol: Politica, estado: Estado, todos: dict[str, J.Job], dormir=time.sleep):
        self.cfg, self.api, self.pol, self.estado, self.todos = cfg, api, pol, estado, todos
        self.disparador = "manual"
        self.run: dict | None = None            # run en curso: ahi se copian los eventos de las tasks


def _tarea_wheel(ctx: Ctx, t: J.Tarea, disparador: str) -> dict:
    punto = str(t.cfg.get("entry_point", "process_google_tasks"))
    if punto != "process_google_tasks":
        return {"estado": "Skipped", "error": f"Unknown entry_point '{punto}' (memo-agente only has process_google_tasks)."}
    ruta_ev = ctx.cfg.workdir / "eventos" / f"{(ctx.run or {}).get('id', 'sin-run')}-wheel.jsonl"
    ruta_ev.unlink(missing_ok=True)
    anterior = os.environ.get(eventos.VARIABLE)
    os.environ[eventos.VARIABLE] = str(ruta_ev)
    try:
        with (eventos.Seguimiento(ruta_ev, ctx.run, ctx.estado.guardar) if ctx.run is not None else _nada()):
            r = entrada.correr_fuentes(ctx.cfg, ctx.api, ctx.pol, disparador) if hasattr(ctx.api, "lista") else corrida.correr(ctx.cfg, ctx.api, ctx.pol, disparador)
    finally:
        os.environ.pop(eventos.VARIABLE, None) if anterior is None else os.environ.__setitem__(eventos.VARIABLE, anterior)
        ruta_ev.unlink(missing_ok=True)
    est = {"ok": "Succeeded", "recortada": "Succeeded", "omitida": "Skipped"}.get(r["estado"], "Failed")
    err = r.get("motivo") if est == "Skipped" else "; ".join(r.get("errores", []))[:300] or None
    return {"estado": est, "usd": r.get("usd", 0.0), "tokens": r.get("tokens", 0), "error": err,
            "valores": {"output": f"{len(r.get('tareas', []))} task(s) worked"}, "reintentar": est == "Skipped"}


def _tarea_agente(ctx: Ctx, job: J.Job, t: J.Tarea, params: dict, valores: dict) -> dict:
    cfg = ctx.cfg
    ruta = str(t.cfg.get("notebook_path", ""))
    try:
        prompt = declaracion.leer_prompt(cfg.ajustes_dir, cfg.config_dir, ruta)
    except (FileNotFoundError, ValueError):
        return {"estado": "Failed", "error": f"Prompt file not found: {ruta}"}
    p = J.parametros_tarea(t)
    prompt = interpolar(prompt, params, valores, p)
    skills = J.lista(p.get("skills"))
    servidores = J.lista(p.get("mcp_servers"))
    try:
        usd_max = float(p.get("max_usd", "0.5"))
    except ValueError:
        usd_max = 0.5
    rundir = cfg.espacio_dir / "jobs" / job.clave / t.key
    rundir.mkdir(parents=True, exist_ok=True)
    mcp_tarea = None
    if servidores:
        lectura = {s: ctx.pol.servidores_mcp.get(s, ()) for s in servidores}
        mcp_tarea = (declaracion.subconjunto_mcp(cfg.ajustes_dir, cfg.config_dir, servidores, rundir / "mcp.json"), lectura)
    lim = limite_plan.activo(cfg.workdir)
    if lim:                                                             # E4: sin llamar a Claude; se reintenta tras el reinicio
        return {"estado": "Skipped", "error": f"{limite_plan.ETIQUETA} until {lim['hasta']}", "reintentar": True}
    try:
        corrida_memo = ctx.api.iniciar_corrida(f"job:{job.clave}")      # el tope de consumo lo impone Memo
    except TopeAgotado as e:
        return {"estado": "Skipped", "error": f"Usage limit reached: {e}", "reintentar": True}
    s = ejecutar(cfg, ctx.pol, prompt, esquema=ESQUEMA_PROMPT, sistema=SISTEMA_BASE, modo="preparar", con_herramientas=True,
                 cwd=rundir, usd_max=min(usd_max, float(corrida_memo.get("usd_corrida", usd_max))), timeout=t.timeout or 600,
                 skills_texto=declaracion.texto_skills(cfg.ajustes_dir, cfg.config_dir, skills), mcp_tarea=mcp_tarea)
    try:
        ctx.api.cerrar_corrida(corrida_memo["corrida_id"], estado="error" if s.error else "ok", tokens=s.tokens,
                               tokens_cache_lectura=s.tokens_cache_lectura, usd=round(s.usd, 4), resumen=f"{job.clave}/{t.key}")
    except Exception as e:  # noqa: BLE001
        log.error("no pude cerrar la corrida %s: %s", corrida_memo.get("corrida_id"), e)
    if not s.datos and str(s.error or "").startswith(limite_plan.ETIQUETA):
        return {"estado": "Skipped", "error": s.error, "usd": s.usd, "tokens": s.tokens, "reintentar": True}
    if not s.datos:
        return {"estado": "Failed", "error": s.error or "No result", "usd": s.usd, "tokens": s.tokens}
    return {"estado": "Succeeded", "usd": s.usd, "tokens": s.tokens, "valores": {"output": str(s.datos.get("result", ""))}}


class _nada:
    def __enter__(self): return self
    def __exit__(self, *a): return False


def _tarea_script(ctx: Ctx, job: J.Job, t: J.Tarea, params: dict, valores: dict) -> dict:
    cfg = ctx.cfg
    ruta = str(t.cfg.get("python_file", ""))
    try:
        script = declaracion.ruta_ws(cfg.ajustes_dir, ruta) if ruta.startswith(declaracion.WS) else declaracion.dentro(cfg.ajustes_dir, ruta)
        if not script.is_file():
            script = declaracion.ruta_ws(cfg.config_dir, ruta) if ruta.startswith(declaracion.WS) else declaracion.dentro(cfg.config_dir, ruta)
    except ValueError:
        return {"estado": "Failed", "error": f"Invalid script path: {ruta}"}
    if not script.is_file():
        return {"estado": "Failed", "error": f"Script not found: {ruta}"}
    args = [interpolar(str(a), params, valores) for a in (t.cfg.get("parameters") or [])]
    confianza = J.es_de_confianza(t)
    extra = {"AGENTE_JOB": job.clave, "AGENTE_TASK_KEY": t.key, "AGENTE_DISPARADOR": ctx.disparador} if confianza else None
    ruta_ev = cfg.workdir / "eventos" / f"{(ctx.run or {}).get('id', 'sin-run')}-{t.key}.jsonl"
    if confianza:
        ruta_ev.parent.mkdir(parents=True, exist_ok=True)
        ruta_ev.unlink(missing_ok=True)
        extra[eventos.VARIABLE] = str(ruta_ev)
    with (eventos.Seguimiento(ruta_ev, ctx.run, ctx.estado.guardar) if confianza and ctx.run is not None else _nada()):
        r = guiones.ejecutar(script, args, cfg.espacio_dir / "jobs" / job.clave / t.key, t.timeout or (3600 if confianza else 600), extra, confianza=confianza)
    ruta_ev.unlink(missing_ok=True)
    salida = {"estado": r["estado"], "error": r["error"], "valores": {"output": r["output"]}}
    res = entrada.leer_resultado(r["output"]) if confianza else None
    if res:                                                     # el pipeline de Google Tasks informa su costo y su estado
        salida["usd"], salida["tokens"] = float(res.get("usd") or 0), int(res.get("tokens") or 0)
        salida["valores"]["output"] = f"{len(res.get('tareas') or [])} task(s) worked"
        if res.get("estado") == "omitida":
            salida.update(estado="Skipped", error=res.get("motivo"), reintentar=True)
    return salida


def _tarea_condicion(t: J.Tarea, params: dict, valores: dict) -> dict:
    izq = interpolar(str(t.cfg.get("left", "")), params, valores)
    der = interpolar(str(t.cfg.get("right", "")), params, valores)
    ok = _comparar(str(t.cfg.get("op", "")).upper(), izq, der)
    return {"estado": "Succeeded", "valores": {"outcome": "true" if ok else "false"}}


def _ejecutar_tarea(ctx: Ctx, job: J.Job, t: J.Tarea, disparador: str, params: dict, valores: dict, pila: tuple) -> dict:
    if t.tipo == "wheel":
        return _tarea_wheel(ctx, t, disparador)
    if t.tipo == "agent":
        return _tarea_agente(ctx, job, t, params, valores)
    if t.tipo == "script":
        return _tarea_script(ctx, job, t, params, valores)
    if t.tipo == "condition":
        return _tarea_condicion(t, params, valores)
    if t.tipo == "run_job":
        destino = ctx.todos.get(J.objetivo_run_job(t))
        if destino is None:
            return {"estado": "Failed", "error": f"Job '{J.objetivo_run_job(t)}' does not exist."}
        pj = {k: interpolar(str(v), params, valores) for k, v in (t.cfg.get("job_parameters") or {}).items()}
        r = correr_job(ctx, destino, disparador, pj, pila)
        return {"estado": "Succeeded" if r["estado"] == "Succeeded" else "Failed", "usd": r["usd"], "tokens": r["tokens"],
                "error": None if r["estado"] == "Succeeded" else f"Job '{destino.nombre}' finished as {r['estado']}.",
                "valores": {"output": r["estado"], "run_id": r["id"]}}
    return {"estado": "Skipped", "error": f"{t.nombre_tipo} is not supported by memo-agente."}


def correr_job(ctx: Ctx, job: J.Job, disparador: str, parametros: dict | None = None, pila: tuple = (), solo: str | None = None) -> dict:
    """Ejecuta el job completo (o solo la task `solo`, sin mirar sus dependencias) y registra el run en el estado que
    lee la interfaz. Nunca lanza."""
    if job.clave in pila:
        return {"id": "", "estado": "Failed", "usd": 0.0, "tokens": 0, "reintentar": False}
    pila = pila + (job.clave,)
    ctx.disparador = disparador
    params = {**job.parametros, **(parametros or {})}
    run = {"id": uuid.uuid4().hex[:10], "inicio": ahora_iso(), "fin": None, "estado": "Running", "disparador": disparador, "tareas": [], "parametros": dict(params)}
    reg = ctx.estado.job(job.clave)
    reg["runs"] = ([run] + reg.get("runs", []))[:HISTORIAL]
    ctx.estado.guardar()
    run_previo, ctx.run = ctx.run, run
    estados: dict[str, str] = {}
    valores: dict[str, dict] = {}
    usd, tokens, reintentar = 0.0, 0, False
    t0 = time.monotonic()
    try:
        orden_t = [t for t in J.orden(job) if solo is None or t.key == solo]
        if solo is not None and not orden_t:
            raise ValueError(f"Task '{solo}' does not exist.")
        for t in orden_t:
            fila = {"key": t.key, "tipo": t.nombre_tipo, "estado": "Pending", "inicio": None, "fin": None, "usd": 0.0, "tokens": 0, "error": None}
            run["tareas"].append(fila)
        for t, fila in zip(orden_t, run["tareas"]):
            if job.timeout and time.monotonic() - t0 > job.timeout:
                fila["estado"] = estados[t.key] = "Canceled"
                fila["error"] = "The job timeout was reached."
                continue
            if t.desactivada and solo is None:
                fila["estado"] = estados[t.key] = "Skipped"
                fila["error"] = "The task is disabled."
                continue
            saltar = None if solo is not None else decidir(t, estados, valores)
            if saltar:
                fila["estado"] = estados[t.key] = saltar
                continue
            fila["estado"], fila["inicio"] = "Running", ahora_iso()
            ctx.estado.guardar()
            r: dict = {"estado": "Failed"}
            for intento in range(t.reintentos + 1):
                try:
                    r = _ejecutar_tarea(ctx, job, t, disparador, params, valores, pila)
                except Exception as e:  # noqa: BLE001 - un fallo de una task no tumba al agente
                    log.exception("task %s/%s fallo", job.clave, t.key)
                    r = {"estado": "Failed", "error": str(e)[:300]}
                if r["estado"] != "Failed":
                    break
            fila.update(estado=r["estado"], fin=ahora_iso(), usd=round(r.get("usd", 0.0), 4), tokens=r.get("tokens", 0), error=r.get("error"))
            estados[t.key] = r["estado"]
            valores[t.key] = r.get("valores") or {}
            fila["salida"] = str(valores[t.key].get("output", ""))[:2000]
            usd, tokens, reintentar = usd + r.get("usd", 0.0), tokens + r.get("tokens", 0), reintentar or bool(r.get("reintentar"))
            ctx.estado.guardar()
    except Exception as e:  # noqa: BLE001
        log.exception("el job %s fallo", job.clave)
        run["error"] = str(e)[:300]
        estados["_"] = "Failed"
    finally:
        ctx.run = run_previo
    run["estado"] = "Failed" if any(_categoria(e) == "fail" for e in estados.values()) else "Succeeded"
    run.update(fin=ahora_iso(), usd=round(usd, 4), tokens=tokens)
    ctx.estado.guardar()
    return {"id": run["id"], "estado": run["estado"], "usd": usd, "tokens": tokens, "reintentar": reintentar}
