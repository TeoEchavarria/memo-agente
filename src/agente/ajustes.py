"""Servicio interno de la interfaz: guarda conexiones, jobs, skills y servidores MCP, y reenvia (solo lectura) Memo.

Solo lo alcanza nginx por la red de Compose (no publica puertos). La interfaz no tiene login, asi que aqui se
defiende contra paginas externas: valida `Host` (DNS rebinding) y `Origin`, y exige una cabecera propia en toda
escritura. Nunca devuelve ni registra una credencial.

    python -m agente.ajustes            (escucha en :8000)
"""
from __future__ import annotations

import json
import logging
import os
import re
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from . import catalogo as CT, consulta, declaracion, secretos
from . import jobs as J

log = logging.getLogger("ajustes")
MAX_CUERPO = 96 * 1024
RUTA_MEMO = re.compile(r"[A-Za-z0-9_\-./]*")
CABECERA = ("X-Requested-With", "memo-agente")
RAIZ = Path(__file__).resolve().parents[2]


class Falta(Exception):
    """404 con mensaje legible."""


def hosts_permitidos(env: dict) -> set[str]:
    extra = {h.strip().lower() for h in env.get("UI_HOSTS", "").split(",") if h.strip()}
    return {"localhost", "127.0.0.1", "[::1]"} | extra


def solo_lectura(env: dict) -> bool:
    return env.get("UI_SOLO_LECTURA", "") in ("1", "true", "yes")


# ------------------------------------------------------------------ conexiones
def memo_efectivo(d: Path, env: dict) -> tuple[str, str]:
    """(url, token) a usar: lo guardado desde la interfaz, o si no lo de .env (ignorando los valores de ejemplo)."""
    g = secretos.leer(d).get("memo") or {}
    url = g.get("url") or env.get("MEMO_URL", "").strip()
    token = g.get("token") or env.get("MEMO_TOKEN", "").strip()
    return ("" if secretos.es_ejemplo(url) else url.rstrip("/")), ("" if secretos.es_ejemplo(token) else token)


def estado_conexiones(d: Path, env: dict) -> dict:
    g = secretos.leer(d)

    def origen(cid: str, campo: str, var: str):
        if (g.get(cid) or {}).get(campo):
            return "ui"
        v = env.get(var, "").strip()
        return "env" if v and not secretos.es_ejemplo(v) else None
    url, _ = memo_efectivo(d, env)
    return {"memo": {"host": urlsplit(url).netloc if url else "", "url": origen("memo", "url", "MEMO_URL"),
                     "token": origen("memo", "token", "MEMO_TOKEN")},
            "github": {"token": origen("github", "token", "GITHUB_TOKEN")},
            "claude": {"token": origen("claude", "token", "CLAUDE_CODE_OAUTH_TOKEN")},
            "read_only": solo_lectura(env)}


# ------------------------------------------------------------------ jobs
def _resumen_job(j: J.Job) -> dict:
    nivel = {} if j.errores else J.niveles(j)
    tareas = []
    for t in j.tareas:
        p = J.parametros_tarea(t)
        tareas.append({"key": t.key, "type": t.nombre_tipo, "kind": t.tipo, "description": t.descripcion,
                       "depends_on": [{"task_key": k, "outcome": o} for k, o in t.depende], "run_if": t.run_if,
                       "skills": J.lista(p.get("skills")), "mcp_servers": J.lista(p.get("mcp_servers")),
                       "max_usd": p.get("max_usd", ""), "level": nivel.get(t.key, 0),
                       "target_job": J.objetivo_run_job(t) if t.tipo == "run_job" else "",
                       "notebook_path": str(t.cfg.get("notebook_path", "")) if t.tipo == "agent" else "",
                       "python_file": str(t.cfg.get("python_file", "")) if t.tipo == "script" else "",
                       "arguments": [str(a) for a in (t.cfg.get("parameters") or [])] if t.tipo == "script" else [],
                       "disabled": t.desactivada, "spec": t.raw,
                       "condition": {k: str(t.cfg.get(k, "")) for k in ("op", "left", "right")} if t.tipo == "condition" else None,
                       "timeout_seconds": t.timeout, "max_retries": t.reintentos})
    return {"key": j.clave, "name": j.nombre, "file": j.archivo, "description": j.descripcion, "paused": j.pausado,
            "tags": j.etiquetas, "parameters": j.parametros, "timeout_seconds": j.timeout, "max_concurrent_runs": j.max_concurrentes,
            "schedule": {"cron": j.cron.texto if j.cron else "", "timezone": j.zona,
                         "source": "memo" if J.es_de_memo(j) else ("cron" if j.cron else "none")},
            "tasks": tareas, "errors": j.errores, "warnings": j.avisos}


def _jobs(d: Path, semillas: Path):
    todos, rotos = declaracion.cargar_jobs(d, semillas)
    return todos, rotos


def _job(d: Path, semillas: Path, clave: str) -> J.Job:
    todos, _ = _jobs(d, semillas)
    j = next((x for x in todos if x.clave == clave), None)
    if not j:
        raise Falta("This job does not exist.")
    return j


def _texto_archivo(d: Path, semillas: Path, j: J.Job) -> tuple[Path, str]:
    ruta = declaracion.archivo_de(d, j.clave, semillas)
    return ruta, ruta.read_text(encoding="utf-8")


def _validar_resultado(d: Path, semillas: Path, ruta: Path, clave: str, nuevo: str) -> None:
    """El YAML nuevo debe cargar sin errores (tambien entre jobs: ciclos, destinos) ANTES de escribirlo."""
    propios = J.parse(nuevo, ruta.name)
    otros = [x for x in _jobs(d, semillas)[0] if x.archivo != ruta.name]
    if {j.clave for j in propios} & {x.clave for x in otros}:
        raise ValueError("A job with the same key already exists in another file.")
    todos = otros + propios
    J.validar_todos(todos, {s["name"] for s in declaracion.listar_skills(d, semillas)}, set(declaracion.leer_mcp(d, semillas)))
    for j in propios:
        if j.errores:
            raise ValueError(f"{j.nombre}: {j.errores[0]}")


def job_detalle(d: Path, semillas: Path, clave: str) -> dict:
    j = _job(d, semillas, clave)
    _, texto = _texto_archivo(d, semillas, j)
    prompts = {}
    for t in j.tareas:
        if t.tipo == "agent":
            try:
                prompts[t.key] = declaracion.leer_prompt(d, semillas, str(t.cfg.get("notebook_path", "")))
            except (FileNotFoundError, ValueError):
                prompts[t.key] = ""
    return {**_resumen_job(j), "yaml": texto, "prompts": prompts}


def job_guardar(d: Path, semillas: Path, clave: str, cuerpo: dict) -> dict:
    existentes, _ = _jobs(d, semillas)
    actual = next((x for x in existentes if x.clave == clave), None)
    texto = cuerpo.get("yaml")
    if texto is None:
        if actual:
            raise ValueError("Send the YAML to save.")
        nombre = str(cuerpo.get("name") or clave).strip()[:80] or clave
        texto = J.plantilla(clave, nombre)
    if not isinstance(texto, str):
        raise ValueError("Invalid YAML text.")
    stem = actual.archivo[:-4] if actual else clave
    nuevos = declaracion.guardar_archivo_job(d, stem, texto, semillas)
    if actual is None and cuerpo.get("yaml") is None:                       # job nuevo desde la plantilla: crea el archivo de su primera task
        destino = f"{declaracion.WS}memo-agente/{clave}/main.md"
        try:
            declaracion.leer_ws(d, semillas, destino)
        except FileNotFoundError:
            declaracion.guardar_ws(d, destino, "Describe here what Claude should do in this task.\n")
    if actual is None and clave not in {j.clave for j in nuevos}:
        raise ValueError(f"The YAML must define the job '{clave}' under resources.jobs.")
    return job_detalle(d, semillas, clave if actual or clave in {j.clave for j in nuevos} else nuevos[0].clave)


def job_borrar(d: Path, semillas: Path, clave: str) -> dict:
    j = _job(d, semillas, clave)
    mismos = [x for x in _jobs(d, semillas)[0] if x.archivo == j.archivo]
    if len(mismos) > 1:
        raise ValueError("This file defines several jobs. Remove the job from the YAML instead.")
    if any(t.tipo == "run_job" and J.objetivo_run_job(t) == clave for x in _jobs(d, semillas)[0] for t in x.tareas):
        raise ValueError("Another job triggers this one. Remove that task first.")
    destino = d / "jobs" / j.archivo
    destino.unlink(missing_ok=True)
    if (semillas / "jobs" / j.archivo).exists():                      # que no reviva desde las semillas
        (d / "jobs").mkdir(parents=True, exist_ok=True)
    return {"deleted": clave}


def tarea_guardar(d: Path, semillas: Path, clave: str, key: str, cuerpo: dict) -> dict:
    j = _job(d, semillas, clave)
    tarea = cuerpo.get("task")
    if not isinstance(tarea, dict):
        raise ValueError("Send the task as an object.")
    tarea = {"task_key": key, **tarea}
    ruta, texto = _texto_archivo(d, semillas, j)
    nuevo = J.poner_tarea(texto, clave, tarea)
    _validar_resultado(d, semillas, ruta, clave, nuevo)
    prompt = cuerpo.get("prompt")
    if prompt is not None:
        nb = (tarea.get("notebook_task") or {}).get("notebook_path")
        if not nb:
            raise ValueError("Only agent tasks (notebook_task) have a prompt.")
        declaracion.guardar_prompt(d, nb, str(prompt))
    declaracion.escribir(ruta, nuevo)
    return job_detalle(d, semillas, clave)


def tarea_borrar(d: Path, semillas: Path, clave: str, key: str) -> dict:
    j = _job(d, semillas, clave)
    ruta, texto = _texto_archivo(d, semillas, j)
    nuevo = J.quitar_tarea(texto, clave, key)
    _validar_resultado(d, semillas, ruta, clave, nuevo)
    declaracion.escribir(ruta, nuevo)
    return job_detalle(d, semillas, clave)


def job_clonar(d: Path, semillas: Path, clave: str) -> dict:
    j = _job(d, semillas, clave)
    _, texto = _texto_archivo(d, semillas, j)
    existentes = {x.clave for x in _jobs(d, semillas)[0]}
    n, nueva = 1, f"{clave}-copy"
    while nueva in existentes:
        n += 1
        nueva = f"{clave}-copy{n}"
    nuevo = J.clonar(texto, clave, nueva, f"{j.nombre} (copy)")
    declaracion.guardar_archivo_job(d, nueva, nuevo, semillas)
    return job_detalle(d, semillas, nueva)


def job_pausar(d: Path, semillas: Path, clave: str, pausado: bool) -> dict:
    j = _job(d, semillas, clave)
    ruta, texto = _texto_archivo(d, semillas, j)
    declaracion.escribir(ruta, J.poner_pausa(texto, clave, pausado))
    return job_detalle(d, semillas, clave)


def job_correr(d: Path, semillas: Path, clave: str, tarea: str | None = None, parametros: dict | None = None) -> dict:
    j = _job(d, semillas, clave)
    if j.errores:
        raise ValueError("Fix the job's errors before running it.")
    if tarea and not j.tarea(tarea):
        raise Falta("This task does not exist.")
    if not isinstance(parametros or {}, dict):
        raise ValueError("Parameters must be an object.")
    return {"requested": declaracion.pedir_corrida(d, clave, tarea, parametros)}


def job_ajustes(d: Path, semillas: Path, clave: str, cuerpo: dict) -> dict:
    """Description, schedule, parameters y tags del job, escritos con las claves de Databricks."""
    j = _job(d, semillas, clave)
    ruta, texto = _texto_archivo(d, semillas, j)
    nuevo = texto
    if "description" in cuerpo:
        nuevo = J.poner_campo(nuevo, clave, "description", str(cuerpo["description"])[:500] or None)
    if "schedule" in cuerpo:
        sch = cuerpo["schedule"] or {}
        nuevo = J.poner_schedule(nuevo, clave, str(sch.get("cron", "")), str(sch.get("timezone") or "UTC"), bool(sch.get("paused", False)))
    if "parameters" in cuerpo:
        if not isinstance(cuerpo["parameters"], dict):
            raise ValueError("Parameters must be an object.")
        nuevo = J.poner_parametros(nuevo, clave, cuerpo["parameters"])
    if "tags" in cuerpo:
        if not isinstance(cuerpo["tags"], dict):
            raise ValueError("Tags must be an object.")
        nuevo = J.poner_etiquetas(nuevo, clave, cuerpo["tags"])
    _validar_resultado(d, semillas, ruta, clave, nuevo)
    declaracion.escribir(ruta, nuevo)
    return job_detalle(d, semillas, clave)


# ------------------------------------------------------------------ skills y MCP
def skills(d: Path, semillas: Path) -> dict:
    todos, _ = _jobs(d, semillas)
    uso: dict[str, list[str]] = {}
    for j in todos:
        for t in j.tareas:
            for s in J.lista(J.parametros_tarea(t).get("skills")):
                uso.setdefault(s, []).append(j.nombre)
    return {"skills": [{**s, "used_by": sorted(set(uso.get(s["name"], [])))} for s in declaracion.listar_skills(d, semillas)]}


def mcp(d: Path, semillas: Path, pol_lectura: dict) -> dict:
    todos, _ = _jobs(d, semillas)
    uso: dict[str, list[str]] = {}
    for j in todos:
        for t in j.tareas:
            for s in J.lista(J.parametros_tarea(t).get("mcp_servers")):
                uso.setdefault(s, []).append(j.nombre)
    lectura = declaracion.leer_lectura(d) or {}
    salida = []
    for nombre, spec in declaracion.leer_mcp(d, semillas).items():       # los VALORES de env/headers jamas salen
        salida.append({"name": nombre, "type": spec.get("type") or ("http" if spec.get("url") else "stdio"),
                       "command": spec.get("command", ""), "args": spec.get("args", []), "url": spec.get("url", ""),
                       "env_keys": sorted((spec.get("env") or {}).keys()), "header_keys": sorted((spec.get("headers") or {}).keys()),
                       "read_tools": lectura.get(nombre, pol_lectura.get(nombre, [])), "used_by": sorted(set(uso.get(nombre, [])))})
    return {"servers": salida}


def lectura_base(semillas: Path) -> dict:
    try:
        from .config import leer_declaracion
        return {k: list(v.get("lectura", [])) for k, v in (leer_declaracion(semillas).get("servidores_mcp") or {}).items()}
    except Exception:  # noqa: BLE001
        return {}


# ------------------------------------------------------------------ servidor
def crear_manejador(d: Path, env: dict, semillas: Path = RAIZ / "config"):
    permitidos = hosts_permitidos(env)
    base_lectura = lectura_base(semillas)
    cat = CT.Catalogo(Path(env.get("VOLUMES_DIR", "/Volumes")), d / "catalog.json", Path(env.get("WORKDIR", "/work")))

    class H(BaseHTTPRequestHandler):
        server_version = "ajustes"
        sys_version = ""

        def log_message(self, fmt, *a):                      # nunca registra cuerpos; solo metodo y ruta
            log.info("%s %s", self.command, self.path.split("?")[0])

        def _json(self, codigo: int, cuerpo) -> None:
            datos = json.dumps(cuerpo).encode()
            self.send_response(codigo)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(datos)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(datos)

        def _origen_ok(self) -> bool:
            h = self.headers.get("Host", "").lower()
            nombre = h[: h.index("]") + 1] if h.startswith("[") and "]" in h else h.split(":")[0]
            if nombre not in permitidos:
                return False
            origen = self.headers.get("Origin")
            return origen is None or urlsplit(origen).netloc.lower() == h

        def _cuerpo(self, opcional: bool = False) -> dict:
            if opcional and not int(self.headers.get("Content-Length", "0") or 0):
                return {}
            if "application/json" not in self.headers.get("Content-Type", ""):
                raise ValueError("Send the body as JSON.")
            try:
                n = int(self.headers.get("Content-Length", "0"))
            except ValueError:
                n = 0
            if not 0 < n <= MAX_CUERPO:
                raise ValueError("The body must be JSON of at most 96 KB.")
            try:
                datos = json.loads(self.rfile.read(n))
            except ValueError:
                raise ValueError("The body is not valid JSON.") from None
            if not isinstance(datos, dict):
                raise ValueError("The body must be a JSON object.")
            return datos

        def _raw(self, maximo: int) -> bytes:
            try:
                n = int(self.headers.get("Content-Length", "0"))
            except ValueError:
                n = 0
            if not 0 <= n <= maximo:
                raise CT.CatalogoError("Files can be up to 10 MB.")
            return self.rfile.read(n) if n else b""

        def _qs(self, *claves: str) -> list[str]:
            q = parse_qs(urlsplit(self.path).query)
            return [q.get(k, [""])[0] for k in claves]

        def _atender(self, metodo: str) -> None:
            if not self._origen_ok():
                return self._json(403, {"detail": "Host not allowed."})
            ruta = self.path.split("?")[0]
            if metodo != "GET":
                if solo_lectura(env) and ruta != "/query":                   # una consulta SELECT no escribe nada
                    return self._json(403, {"detail": "The workspace is in read-only mode."})
                if self.headers.get(CABECERA[0]) != CABECERA[1]:
                    return self._json(403, {"detail": "Missing confirmation header."})
            try:
                codigo, cuerpo = self._despachar(metodo, ruta)
            except Falta as e:
                codigo, cuerpo = 404, {"detail": str(e)}
            except CT.NoExiste as e:
                codigo, cuerpo = 404, {"detail": str(e)}
            except ValueError as e:
                codigo, cuerpo = 400, {"detail": str(e)}
            except FileNotFoundError:
                codigo, cuerpo = 404, {"detail": "Not found."}
            except OSError:
                log.exception("fallo de disco")
                codigo, cuerpo = 500, {"detail": "Could not write to the workspace volume."}
            if codigo is not None:
                self._json(codigo, cuerpo)

        def _despachar(self, metodo: str, ruta: str):
            if metodo == "GET" and ruta == "/health":
                return 200, {"ok": True}
            if metodo == "GET" and ruta.startswith("/memo/"):
                return self._memo(self.path[len("/memo/"):])
            m = re.fullmatch(r"/connections(?:/([a-z]+))?", ruta)
            if m:
                cid = m.group(1)
                if metodo == "GET" and not cid:
                    return 200, estado_conexiones(d, env)
                if cid in secretos.IDS and metodo == "PUT":
                    secretos.guardar(d, cid, self._cuerpo())
                    log.info("connection %s saved", cid)
                    return 200, estado_conexiones(d, env)
                if cid in secretos.IDS and metodo == "DELETE":
                    secretos.borrar(d, cid)
                    log.info("connection %s removed", cid)
                    return 200, estado_conexiones(d, env)
            if ruta == "/jobs" and metodo == "GET":
                todos, rotos = _jobs(d, semillas)
                return 200, {"jobs": [_resumen_job(j) for j in todos], "broken_files": rotos}
            m = re.fullmatch(r"/jobs/([A-Za-z0-9_\-]{1,60})(?:/(run|pause|resume|settings|clone)|/tasks/([A-Za-z0-9_\-.]{1,100})(?:/(run))?)?", ruta)
            if m:
                clave, accion, tk, rest = m.groups()
                if accion == "settings":
                    accion, rest = None, "settings"
                if tk and rest == "run" and metodo == "POST":
                    log.info("job %s task %s: run", clave, tk)
                    return 202, job_correr(d, semillas, clave, tk, self._cuerpo(opcional=True).get("parameters"))
                if not tk and rest == "settings" and metodo == "PUT":
                    log.info("job %s settings saved", clave)
                    return 200, job_ajustes(d, semillas, clave, self._cuerpo())
                if tk:
                    if metodo == "PUT":
                        return 200, tarea_guardar(d, semillas, clave, tk, self._cuerpo())
                    if metodo == "DELETE":
                        return 200, tarea_borrar(d, semillas, clave, tk)
                elif accion == "clone" and metodo == "POST":
                    log.info("job %s cloned", clave)
                    return 201, job_clonar(d, semillas, clave)
                elif accion and metodo == "POST":
                    log.info("job %s: %s", clave, accion)
                    if accion == "run":
                        cuerpo = self._cuerpo(opcional=True)
                        return 202, job_correr(d, semillas, clave, None, cuerpo.get("parameters"))
                    return 200, job_pausar(d, semillas, clave, accion == "pause")
                elif not accion:
                    if metodo == "GET":
                        return 200, job_detalle(d, semillas, clave)
                    if metodo == "PUT":
                        log.info("job %s saved", clave)
                        return 200, job_guardar(d, semillas, clave, self._cuerpo())
                    if metodo == "DELETE":
                        log.info("job %s deleted", clave)
                        return 200, job_borrar(d, semillas, clave)
            if ruta == "/workspace/files" and metodo == "GET":
                return 200, {"files": declaracion.listar_ws(d, semillas)}
            m = re.fullmatch(r"/workspace/file", ruta)
            if m:
                q = parse_qs(urlsplit(self.path).query).get("path", [""])[0]
                if metodo == "GET":
                    return 200, {"path": q, "content": declaracion.leer_ws(d, semillas, q)}
                if metodo == "PUT":
                    c = self._cuerpo().get("content")
                    if not isinstance(c, str):
                        raise ValueError("Send the file text as 'content'.")
                    declaracion.guardar_ws(d, q, c)
                    log.info("workspace file saved: %s", q)
                    return 200, {"path": q, "bytes": len(c.encode())}
                if metodo == "DELETE":
                    declaracion.borrar_ws(d, q)
                    log.info("workspace file deleted: %s", q)
                    return 200, {"deleted": q}
            if ruta == "/query" and metodo == "POST":
                sql = self._cuerpo().get("sql")
                if not isinstance(sql, str):
                    raise ValueError("Send the query as 'sql'.")
                return 200, consulta.consultar(sql, cat.tablas())
            if ruta.startswith("/catalog/"):
                r = self._catalogo(metodo, ruta, cat)
                if r is not None:
                    return r
            if ruta == "/skills" and metodo == "GET":
                return 200, skills(d, semillas)
            m = re.fullmatch(r"/skills/([^/]{1,80})", ruta)
            if m:
                n = m.group(1)
                if metodo == "GET":
                    return 200, {"name": n, "content": declaracion.leer_skill(d, semillas, n)}
                if metodo == "PUT":
                    c = self._cuerpo().get("content")
                    if not isinstance(c, str):
                        raise ValueError("Send the SKILL.md text as 'content'.")
                    declaracion.guardar_skill(d, n, c)
                    log.info("skill %s saved", n)
                    return 200, {"name": n, "content": c}
                if metodo == "DELETE":
                    declaracion.borrar_skill(d, n)
                    log.info("skill %s deleted", n)
                    return 200, {"deleted": n}
            if ruta == "/mcp" and metodo == "GET":
                return 200, mcp(d, semillas, base_lectura)
            m = re.fullmatch(r"/mcp/([^/]{1,80})", ruta)
            if m:
                n = m.group(1)
                if metodo == "PUT":
                    c = self._cuerpo()
                    lectura = c.get("read_tools")
                    declaracion.guardar_mcp(d, n, c.get("server") or {}, lectura if isinstance(lectura, list) else None, semillas)
                    log.info("mcp %s saved", n)
                    return 200, mcp(d, semillas, base_lectura)
                if metodo == "DELETE":
                    declaracion.borrar_mcp(d, n, semillas)
                    log.info("mcp %s deleted", n)
                    return 200, mcp(d, semillas, base_lectura)
            return (405 if metodo not in ("GET",) else 404), {"detail": "Not found."}

        def _catalogo(self, metodo: str, ruta: str, cat):
            if ruta == "/catalog/tree" and metodo == "GET":
                return 200, {"catalogs": cat.arbol()}
            if ruta == "/catalog/objects" and metodo == "POST":
                c = self._cuerpo()
                log.info("catalog: create %s", c.get("kind"))
                return 201, cat.crear(str(c.get("kind", "")), str(c.get("parent", "")), str(c.get("name", "")), str(c.get("comment", "")), str(c.get("source", "")))
            m = re.fullmatch(r"/catalog/objects/(catalog|schema|volume|table)/([a-z0-9_.]{1,200})", ruta)
            if m:
                kind, full = m.groups()
                if metodo == "GET":
                    return 200, cat.detalle(kind, full)
                if metodo == "PATCH":
                    c = self._cuerpo()
                    nuevo = full
                    if "name" in c:
                        nuevo = cat.renombrar(kind, full, str(c["name"]))
                    if "comment" in c:
                        cat.comentario(kind, nuevo, str(c["comment"]))
                    log.info("catalog: update %s", kind)
                    return 200, cat.detalle(kind, nuevo)
                if metodo == "DELETE":
                    cat.borrar(kind, full, self._qs("confirm")[0])
                    log.info("catalog: delete %s", kind)
                    return 200, {"deleted": full}
            if ruta == "/catalog/file":
                vol, sub, modo = self._qs("volume", "path", "mode")
                if metodo == "GET":
                    if modo == "download":
                        datos = cat.leer(vol, sub)
                        nombre = re.sub(r"[^A-Za-z0-9._-]", "_", sub.rsplit("/", 1)[-1] or "file")
                        self.send_response(200)
                        for k, v in (("Content-Type", "application/octet-stream"), ("Content-Length", str(len(datos))), ("Content-Disposition", f'attachment; filename="{nombre}"'),
                                     ("X-Content-Type-Options", "nosniff"), ("Content-Security-Policy", "default-src 'none'; sandbox"), ("Cache-Control", "no-store")):
                            self.send_header(k, v)
                        self.end_headers()
                        self.wfile.write(datos)
                        return None, None
                    if cat.es_directorio(vol, sub):
                        return 200, {"type": "directory", "items": cat.listar(vol, sub)}
                    return 200, {"type": "file", **cat.vista_previa(vol, sub)}
                if metodo == "PUT":
                    cat.escribir(vol, sub, self._raw(CT.MAX_ARCHIVO))
                    log.info("catalog: file saved")
                    return 200, {"saved": sub}
                if metodo == "PATCH":
                    cat.renombrar_archivo(vol, sub, str(self._cuerpo().get("name", "")))
                    return 200, {"renamed": sub}
                if metodo == "DELETE":
                    cat.borrar_archivo(vol, sub)
                    log.info("catalog: file deleted")
                    return 200, {"deleted": sub}
            if ruta == "/catalog/mkdir" and metodo == "POST":
                c = self._cuerpo()
                cat.mkdir(str(c.get("volume", "")), str(c.get("path", "")))
                return 201, {"created": c.get("path")}
            return None

        def _memo(self, resto: str):
            ruta, _, consulta = resto.partition("?")
            if not RUTA_MEMO.fullmatch(ruta) or ".." in ruta:
                raise ValueError("Invalid path.")
            url, token = memo_efectivo(d, env)
            if not url:
                return 503, {"detail": "Memo is not connected."}
            destino = f"{url}/api/claude/{ruta}" + (f"?{consulta}" if consulta else "")
            req = urllib.request.Request(destino, headers={"Accept": "application/json"})
            if token:
                req.add_header("Authorization", f"Bearer {token}")
            try:
                with urllib.request.urlopen(req, timeout=20) as r:     # noqa: S310 - la URL la puso el propio usuario
                    codigo, datos, tipo = r.status, r.read(5_000_000), r.headers.get("Content-Type", "application/json")
            except urllib.error.HTTPError as e:
                codigo, datos, tipo = e.code, e.read(65536), e.headers.get("Content-Type", "application/json")
            except (urllib.error.URLError, OSError, ValueError):
                return 502, {"detail": "Could not reach Memo."}
            self.send_response(codigo)
            self.send_header("Content-Type", tipo)
            self.send_header("Content-Length", str(len(datos)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(datos)
            return None, None

        def do_GET(self): self._atender("GET")
        def do_PUT(self): self._atender("PUT")
        def do_POST(self): self._atender("POST")
        def do_DELETE(self): self._atender("DELETE")
        def do_PATCH(self): self._atender("PATCH")

    return H


def servir(puerto: int = 8000, d: Path | None = None, env: dict | None = None, semillas: Path = RAIZ / "config") -> ThreadingHTTPServer:
    env = dict(os.environ) if env is None else env
    d = d or secretos.directorio(env)
    try:
        declaracion.sembrar(d, semillas)
        CT.Catalogo(Path(env.get("VOLUMES_DIR", "/Volumes")), d / "catalog.json", Path(env.get("WORKDIR", "/work"))).sembrar()
    except OSError as e:
        log.warning("no pude sembrar los ejemplos: %s", e)
    return ThreadingHTTPServer(("0.0.0.0", puerto), crear_manejador(d, env, semillas))


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    srv = servir(int(os.environ.get("AJUSTES_PUERTO", "8000")), semillas=Path(os.environ.get("CONFIG_DIR", RAIZ / "config")))
    log.info("ajustes escuchando en :%s", srv.server_address[1])
    srv.serve_forever()
