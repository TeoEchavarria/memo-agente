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
import secrets
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import httpx

from . import catalogo as CT, consulta, declaracion, equipos, permisos, proyectos, secretos, sesiones
from . import jobs as J
from . import github
from .hilos import Hilos

log = logging.getLogger("ajustes")
MAX_CUERPO = 96 * 1024
RUTA_MEMO = re.compile(r"[A-Za-z0-9_\-./]*")
CABECERA = ("X-Requested-With", "memo-agente")
RAIZ = Path(__file__).resolve().parents[2]


class Falta(Exception):
    """404 con mensaje legible."""


def hosts_permitidos(env: dict) -> set[str]:
    extra = {h.strip().lower() for h in env.get("UI_HOSTS", "").split(",") if h.strip()}
    return {"localhost", "127.0.0.1", "[::1]", "ajustes"} | extra      # `ajustes` = el nombre interno del servicio: lo llama el agente (Docker)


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
            "google": {"client": "ui" if (g.get("google") or {}).get("client_id") and (g.get("google") or {}).get("client_secret") else None,
                       "connected": bool((g.get("google") or {}).get("refresh_token")), "email": (g.get("google") or {}).get("email") or None},
            "ghprojects": {"token": origen("ghprojects", "token", "GITHUB_PROJECTS_TOKEN")},
            "azure": {"token": origen("azure", "token", "AZURE_DEVOPS_TOKEN")},
            "read_only": solo_lectura(env)}


# ------------------------------------------------------------------ proyectos
def _equipo_vista(m: equipos.Modelo, e: equipos.Equipo) -> dict:
    return {"id": e.id, "name": e.nombre,
            "members": [{"login": x.login, "name": m.personas[x.login].nombre, "role": x.rol} for x in e.miembros]}


def lista_equipos(d: Path, semillas: Path, workdir: Path | None = None) -> dict:
    """C6: cada equipo trae `budget` (tope editable) y `spend` (gastado 24 h / tope, agotado) y `owned` (proyectos que paga)."""
    import os
    from .fuentes.local import hace, leer_costes
    m, error = equipos.leer(d)
    ps = proyectos.cargar_proyectos(semillas, d)
    desde = hace(24)
    gasto = equipos.estado_presupuestos(m, leer_costes(workdir or Path(os.environ.get("WORKDIR", "/work")), desde), desde)
    return {"teams": [{**_equipo_vista(m, e), "projects": [p.id for p in ps.values() if e.id in p.equipos],
                       "owned": [p.id for p in ps.values() if equipos.equipo_dueno(p, m) == e.id],
                       "budget": e.presupuesto or {}, "spend": gasto.get(e.id)} for e in m.equipos.values()],
            "people": [{"login": p.login, "name": p.nombre, "teams": equipos.equipos_de(m, p.login)} for p in m.personas.values()],
            "error": error or None}


def _en_uso(d: Path, semillas: Path) -> dict[str, list[str]]:
    uso: dict[str, list[str]] = {}
    for p in proyectos.cargar_proyectos(semillas, d).values():
        for e in p.equipos:
            uso.setdefault(e, []).append(p.id)
    return uso


def _owner_fuente(d: Path, env: dict, semillas: Path) -> str:
    """El `owner` de la primera fuente que lo declara (hoy GitHub Projects de Teo). Sin red: solo lee la configuracion."""
    from . import fuentes as F
    try:
        for f in F.cargar(_cfg_fuentes(d, env, semillas)).lista:
            o = (getattr(f, "spec", None) or {}).get("owner") or getattr(f, "owner", "")
            if o:
                return str(o)
    except Exception:  # noqa: BLE001 - sin fuentes no hay owner: el ambito sigue funcionando
        log.debug("no source owner", exc_info=True)
    return ""


def yo_actual(d: Path, env: dict, semillas: Path, m: equipos.Modelo) -> str:
    return equipos.yo(m, None) or equipos.yo(m, _owner_fuente(d, env, semillas))


def _scope(m: equipos.Modelo, scope: str | None) -> str:
    """`scope` ausente = `all` (Android y la web de Memo no lo mandan). Desconocido: ValueError -> 400."""
    scope = (scope or "").strip() or equipos.TODOS
    if not equipos.ambito_valido(scope, m):
        raise ValueError("Unknown scope.")
    return scope


def modo_equipo(d: Path, env: dict) -> bool:
    """C5: el login se exige con `AUTH=github` y equipos configurados. Sin equipos.json todo sigue como hoy."""
    return env.get("AUTH", "").strip().lower() == "github" and not equipos.cargar_equipos(d).vacio


def yo_vista(d: Path, env: dict, semillas: Path, sesion: str | None = None) -> dict:
    """`GET /me` (C3 + C5): quien soy, mis roles y que ambitos ofrece el selector.
    En modo equipo `login` sale de la sesion (`auth: true` si hay sesion); si no, del ajuste local, como antes."""
    m = equipos.cargar_equipos(d)
    equipo = modo_equipo(d, env)
    login = (sesion or "") if equipo else yo_actual(d, env, semillas, m)
    p = m.personas.get(login)
    aid = equipos.agente_id(env)
    return {"login": login or None, "name": p.nombre if p else (login or None), "scopes": equipos.ambitos(login, m),
            "agent": {"id": aid, "aliases": equipos.alias_de(m, aid)},           # E1: identidad de esta instancia
            "auth_required": equipo, "auth": bool(sesion) if equipo else None,
            "role": equipos.rol_global(m, login) if login else None,
            "roles": {e: equipos.rol_en(m, login, e) for e in equipos.equipos_de(m, login)} if login else {}}


GITHUB_AUTORIZAR = "https://github.com/login/oauth/authorize"
GITHUB_TOKEN_URL = "https://github.com/login/oauth/access_token"
GITHUB_USER_URL = "https://api.github.com/user"
_OAUTH_GH: dict = {}                   # state del login de GitHub -> vence


def github_configurado(env: dict) -> bool:
    return bool(env.get("GITHUB_OAUTH_CLIENT_ID", "").strip() and env.get("GITHUB_OAUTH_CLIENT_SECRET", "").strip())


def login_github(env: dict, code: str, redirect_uri: str) -> str:
    """Canjea el `code` y devuelve el login (minusculas). El token de GitHub se descarta aqui mismo."""
    r = httpx.post(GITHUB_TOKEN_URL, headers={"Accept": "application/json"}, timeout=10, data={
        "client_id": env["GITHUB_OAUTH_CLIENT_ID"], "client_secret": env["GITHUB_OAUTH_CLIENT_SECRET"],
        "code": code, "redirect_uri": redirect_uri})
    r.raise_for_status()
    tok = (r.json() or {}).get("access_token")
    if not tok:
        raise ValueError("GitHub did not return a token.")
    u = httpx.get(GITHUB_USER_URL, headers={"Authorization": f"Bearer {tok}", "Accept": "application/vnd.github+json"}, timeout=10)
    u.raise_for_status()
    login = str((u.json() or {}).get("login") or "").strip().lower()
    if not login:
        raise ValueError("GitHub did not return a login.")
    return login


def lista_ambientes(d: Path, semillas: Path) -> dict:
    """D2: la cadena de ramas de cada proyecto con las reglas de su ambiente (sin cadena: solo la rama base como dev)."""
    out = []
    for p in proyectos.cargar_proyectos(semillas, d).values():
        out.append({"project": p.id, "auto_validate": p.auto_validate, "configured": bool(p.ramas),
                    "branches": [{"nombre": r.nombre, "ambiente": r.ambiente, "auto_merge": r.auto_merge, "auto_validate": r.auto_validate,
                                  "autorizacion": r.autorizacion} for r in p.cadena]})
    return {"environments": out}


def lista_proyectos(d: Path, semillas: Path, env: dict | None = None, scope: str | None = None) -> dict:
    ps = proyectos.cargar_proyectos(semillas, d)
    tallas = proyectos.cargar_tallas(semillas)
    m, error = equipos.leer(d)
    sc = _scope(m, scope)
    login = yo_actual(d, env or {}, semillas, m) if sc == equipos.MIO else ""
    return {"projects": [{**proyectos._a_dict(p), "token": bool(secretos.token_proyecto(d, p.id)),
                          "teams": [{"id": e, "name": m.equipos[e].nombre} for e in p.equipos if e in m.equipos]}  # ids borrados a mano: se ignoran
                         for p in ps.values() if equipos.en_ambito(sc, login, p, None, m)],
            "scope": sc, "total": len(ps),
            "teams_error": error or None,
            "sizes": [{"key": k, "description": t.descripcion, "agents": t.agentes, "assess": t.valorar,
                       "reviewer": t.revisor, "max_usd": t.usd_max} for k, t in tallas.items()]}


_OAUTH: dict = {}                      # state del login de Google -> vence (memoria: el login dura segundos)
ESTADOS_TAREA = {"nueva": "New", "respondida": "Answered", "espera_usuario": "Waiting for you", "necesita_ok": "Needs approval",
                 "aprobada": "Approved", "rechazada": "Rejected", "hecha": "Done", "ya_esta": "Already done"}


def _cfg_fuentes(d: Path, env: dict, semillas: Path):
    from .config import Config
    url, token = memo_efectivo(d, env)
    return Config(memo_url=url, memo_token=token, workdir=Path(env.get("WORKDIR", "/work")), config_dir=semillas, ajustes_dir=d)


def _estado_fuente(f, sincronizar: bool) -> tuple[dict, list]:
    """Lee las tareas de una fuente. Nunca lanza: un fallo se devuelve como `error` de esa fuente."""
    info = {"id": f.id, "type": f.tipo, "label": f.etiqueta or f.tipo, "connected": True, "synced": False, "error": None}
    try:
        items = f.tareas(sincronizar).get("items", [])
        info["synced"] = sincronizar
        return info, items
    except httpx.HTTPStatusError as e:
        try:
            detalle = str(e.response.json().get("detail", ""))[:200]
        except ValueError:
            detalle = ""
        info["error"] = f"{f.etiqueta or f.tipo} answered {e.response.status_code}" + (f": {detalle}" if detalle else "")
    except (httpx.HTTPError, OSError):
        info["error"] = f"Could not reach {f.etiqueta or f.tipo}."
    except Exception as e:  # noqa: BLE001 - ErrorFuente, TopeAgotado, etc.: se muestran, no tumban la pantalla
        info["error"] = str(e)[:240]
    return info, []


def actividad(d: Path, env: dict, semillas: Path, sincronizar: bool = False, scope: str | None = None) -> dict:
    """Lo que el agente esta leyendo de TODAS las fuentes de tareas (Google Tasks, GitHub Projects, Azure DevOps, Memo), los reintentos y los
    ultimos runs. Solo lectura: `sincronizar` le pide a cada fuente que lea su origen ahora; sin eso devuelve lo ultimo que ya tenia."""
    from . import fuentes as F
    work = Path(env.get("WORKDIR", "/work"))
    out = {"read_at": time.strftime("%Y-%m-%dT%H:%M:%S"), "memo": {"connected": False, "synced": False, "error": None}, "sources": [],
           "tasks": [], "runs": [], "last_trigger": None, "max_failures": 2}
    fallos: dict = {}
    try:
        est = json.loads((work / "estado.json").read_text(encoding="utf-8"))
        fallos, out["last_trigger"] = est.get("fallos", {}), est.get("ultimo_disparo")
    except (OSError, ValueError):
        pass
    ps = proyectos.cargar_proyectos(semillas, d)
    eqm = equipos.cargar_equipos(d)
    sc = _scope(eqm, scope)                                      # antes de leer fuentes: un ambito malo no gasta lecturas
    login = yo_actual(d, env, semillas, eqm) if sc == equipos.MIO else ""
    out["scope"], out["total_tasks"] = sc, 0
    aid = out["agent_id"] = equipos.agente_id(env)
    for f in F.cargar(_cfg_fuentes(d, env, semillas)).lista:
        info, items = _estado_fuente(f, sincronizar)
        out["sources"].append(info)
        if f.tipo == "memo":
            out["memo"] = {"connected": True, "synced": info["synced"], "error": info["error"]}
        for t in items:
            sol = proyectos.resolver(str(t.get("titulo", "")), ps)
            out["total_tasks"] += 1
            if not equipos.en_ambito(sc, login, sol.proyecto, t, eqm):
                continue
            # C2: dueño guardado en la sincronizacion; los validadores se calculan al vuelo (un cambio de rol aplica enseguida)
            owner = t.get("owner")
            validadores = equipos.dueno(t.get("asignados"), sol.proyecto, eqm, None).validadores if t.get("owner_origen") else []
            out["tasks"].append({"owner": owner, "owner_name": eqm.personas[owner].nombre if owner in eqm.personas else None,
                                 "owner_source": t.get("owner_origen"), "validators": validadores,"id": t.get("id"), "source": f.id, "title": sol.titulo[:140], "project": sol.proyecto.id if sol.proyecto else None,
                                 "repo": sol.vista.alias if sol.vista else None, "unknown_project": sol.error or None, "size": sol.talla if sol.proyecto else None,
                                 "state": t.get("estado"), "state_label": ESTADOS_TAREA.get(t.get("estado"), str(t.get("estado"))),
                                 "attempts": int(t.get("intentos") or 0), "failures": int(fallos.get(t.get("id"), 0)),
                                 "last_run": t.get("ultima_corrida"), "updated": t.get("actualizado"), "summary": str(t.get("resumen") or "")[:300],
                                 # C4: estado del tablero (nombre configurado), desde cuándo, PR entregado y enlace al ticket
                                 "board_state": t.get("estado_tablero"), "board_key": t.get("estado_tablero_clave"),
                                 "state_since": t.get("estado_desde"), "pr": t.get("pr"), "url": t.get("url"),
                                 **_quien(t, aid)})
    try:
        runs = json.loads((work / "jobs-estado.json").read_text(encoding="utf-8")).get("jobs", {}).get("memo_agent", {}).get("runs", [])
    except (OSError, ValueError):
        runs = []
    del_ambito = {pid for pid, p in ps.items() if equipos.en_ambito(sc, login, p, None, eqm)}
    por_id = {t["id"]: t for t in out["tasks"] if t.get("id")}
    for r in runs[:8]:
        if sc != equipos.TODOS and not eqm.vacio and not del_ambito & set((r.get("recursos") or {}).get("proyectos", [])):
            continue                                             # solo los runs que tocaron proyectos del ambito
        out["runs"].append({"id": r.get("id"), "start": r.get("inicio"), "state": r.get("estado"), "trigger": r.get("disparador"),
                            "usd": r.get("usd", 0), "projects": (r.get("recursos") or {}).get("proyectos", []),
                            "last_event": ((r.get("eventos") or [{}])[-1]).get("texto", "")[:160], **_responsable_run(r, por_id)})
    return out


def _quien(t: dict, aid: str) -> dict:
    """E3: `claimed_by` (reclamo vigente), `assigned_to` (E1) y `mine` (esta instancia puede iniciarlo). Sin tablero compartido: todo mio."""
    if not t.get("compartido"):
        return {"shared": False, "claimed_by": None, "heartbeat": None, "assigned_to": None, "mine": True}
    asignado = t.get("de") if t.get("motivo") == "no_asignado" else aid
    por = t.get("reclamado_por")
    return {"shared": True, "claimed_by": por, "heartbeat": t.get("latido") if por else None, "assigned_to": asignado,
            "mine": t.get("motivo") != "no_asignado" and por in (None, aid)}


def agentes(d: Path, env: dict, semillas: Path, proyecto: str) -> dict:
    """E3 · `GET /projects/<id>/agents`: cada instancia vista en los reclamos del tablero (E2) con su ultimo latido y ticket actual.
    Sin servidor nuevo: sale de la misma lectura que Activity. El gasto solo se conoce de esta instancia (sus runs locales)."""
    a = actividad(d, env, semillas, scope=equipos.TODOS)
    aid, vistos = a["agent_id"], {}

    def fila(x):
        return vistos.setdefault(x, {"id": x, "me": x == aid, "heartbeat": None, "current": None, "usd": None, "assigned": 0})
    for t in (t for t in a["tasks"] if t.get("project") == proyecto):
        if t.get("assigned_to"):
            fila(t["assigned_to"])["assigned"] += 1
        por = t.get("claimed_by")
        if por and (fila(por)["heartbeat"] or "") < (t.get("heartbeat") or ""):
            vistos[por].update(heartbeat=t["heartbeat"], current={"id": t["id"], "title": t["title"]})
    fila(aid)["usd"] = round(sum(float(r.get("usd") or 0) for r in a["runs"] if proyecto in (r.get("projects") or [])), 4)
    return {"project": proyecto, "me": aid, "agents": sorted(vistos.values(), key=lambda x: (not x["me"], x["id"]))}


def limite_plan_vista(env: dict, horas: int = 24) -> dict:
    """E4 · `GET /plan-limit`: si la suscripcion esta en pausa (`Paused · plan limit`) y los tokens por hora de cada instancia.
    Esta instancia sale de sus runs locales; la otra solo se conoce por lo que publica en el tablero (por ahora, su marca de limite)."""
    from datetime import datetime, timedelta, timezone
    from . import limite_plan
    work = Path(env.get("WORKDIR", "/work"))
    aid = equipos.agente_id()
    ahora = datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0)
    cubetas = {(ahora - timedelta(hours=i)).strftime("%Y-%m-%dT%H:00Z"): 0 for i in range(horas - 1, -1, -1)}
    try:
        jobs = json.loads((work / "jobs-estado.json").read_text(encoding="utf-8")).get("jobs", {})
    except (OSError, ValueError):
        jobs = {}
    for j in jobs.values():
        for r in j.get("runs", []) if isinstance(j, dict) else []:
            try:
                h = datetime.fromisoformat(str(r.get("inicio"))).astimezone(timezone.utc).strftime("%Y-%m-%dT%H:00Z")
            except (TypeError, ValueError):
                continue
            if h in cubetas:
                cubetas[h] += int(r.get("tokens") or 0)
    est = limite_plan.estado(work)
    agentes_v = [{"id": aid, "me": True, "hours": [{"hour": h, "tokens": t} for h, t in cubetas.items()]}]
    if est["by"] and est["by"] != aid:
        agentes_v.append({"id": est["by"], "me": False, "hours": None})      # la otra instancia: vista por su marca, sin gasto
    return {**est, "me": aid, "agents": agentes_v}


def _responsable_run(r: dict, por_id: dict) -> dict:
    """D1: el responsable de un run es el dueño del ticket que trabajo (campo `tarea` de sus eventos). Sin ticket conocido,
    o con tickets de dueños distintos, va en null (por ejemplo "Agent working in...")."""
    tareas = [por_id[e["tarea"]] for e in (r.get("eventos") or []) if isinstance(e, dict) and e.get("tarea") in por_id]
    duenos = {t.get("owner") for t in tareas}
    if len(duenos) != 1 or None in duenos:
        return {"owner": None, "owner_name": None, "owner_source": None}
    t = tareas[0]
    return {"owner": t["owner"], "owner_name": t.get("owner_name"), "owner_source": t.get("owner_source")}


PERIODOS = (1, 7, 30)


def equipo_vista(d: Path, env: dict, semillas: Path, scope: str | None = None, days: str | None = None, sincronizar: bool = False) -> dict:
    """`GET /team` (C4): una columna por persona (vista del lider). Sin `scope` = `all`; `days` en 1/7/30 (por defecto 30).
    El coste mide uso del agente, no rendimiento."""
    from datetime import datetime, timedelta, timezone
    from .fuentes.local import leer_costes
    try:
        dias = int(days) if days not in (None, "") else 30
    except ValueError:
        raise ValueError("days must be 1, 7 or 30.") from None
    if dias not in PERIODOS:
        raise ValueError("days must be 1, 7 or 30.")
    eqm = equipos.cargar_equipos(d)
    sc = _scope(eqm, scope)
    act = actividad(d, env, semillas, sincronizar, sc)
    ahora = datetime.now(timezone.utc).replace(tzinfo=None)
    desde = (ahora - timedelta(days=dias)).isoformat(timespec="seconds")
    costes = leer_costes(Path(env.get("WORKDIR", "/work")), desde)
    yo_login = yo_actual(d, env, semillas, eqm)
    out = equipos.vista_lider(act["tasks"], costes, eqm, proyectos.cargar_proyectos(semillas, d),
                              sc, desde, ahora.isoformat(timespec="seconds"), yo_login, dias)
    # C6 (R8): coste por equipo dueno. En `all`/`mine`, los equipos donde soy lead (o todos si no lo soy de ninguno), sin duplicar.
    mios = [e for e in eqm.equipos if yo_login in equipos.leads(eqm, e)]
    ids = [sc] if sc in eqm.equipos else (mios or list(eqm.equipos))
    out["by_team"] = equipos.totales_por_equipo(costes, ids, desde)
    out["errors"] = [s["error"] for s in act["sources"] if s.get("error")]
    out["read_at"] = act["read_at"]
    return out


def lista_fuentes(d: Path, env: dict, semillas: Path) -> dict:
    """Las fuentes configuradas con su estado de conexion (sin leer sus tareas) y los tipos disponibles."""
    from . import fuentes as F
    cfg = _cfg_fuentes(d, env, semillas)
    out = []
    for spec in F.leer_config(d) or ([{"id": "memo", "tipo": "memo"}] if cfg.memo_url else []):
        f = F.construir(spec, cfg, F.Local(cfg.workdir, d))
        try:
            est = f.estado() if f else {"connected": False, "error": "Invalid source."}
        except Exception as e:  # noqa: BLE001
            est = {"connected": False, "error": str(e)[:200]}
        out.append({"id": spec.get("id"), "type": spec.get("tipo"), "label": getattr(f, "etiqueta", "") or spec.get("tipo"),
                    "config": {k: v for k, v in spec.items() if k not in ("id", "tipo")}, **{k: est.get(k) for k in ("connected", "error", "email", "synced")}})
    return {"sources": out, "types": list(F.TIPOS), "explicit": bool(F.leer_config(d))}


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
                if solo_lectura(env) and ruta not in ("/query", "/auth/logout"):   # una consulta SELECT no escribe nada
                    return self._json(403, {"detail": "The workspace is in read-only mode."})
                if self.headers.get(CABECERA[0]) != CABECERA[1]:
                    return self._json(403, {"detail": "Missing confirmation header."})
            self.quien = None
            if modo_equipo(d, env) and not (ruta == "/health" or ruta.startswith("/auth/") or (metodo == "GET" and ruta == "/me")):
                rol_fijo = "dev" if self._token_servicio() else None       # el agente: rol `dev` en todo, nunca `lead`
                self.quien = None if rol_fijo else sesiones.leer(d, sesiones.de_cookie(self.headers.get("Cookie")))
                if not rol_fijo and not self.quien:
                    return self._json(401, {"detail": "Sign in with GitHub first.", "login": "/api/settings/auth/login"})
                m = equipos.cargar_equipos(d)
                eqs = {pid: list(p.equipos) for pid, p in proyectos.cargar_proyectos(semillas, d).items()}
                if not permisos.permitido(m, self.quien, metodo, ruta, eqs, rol_fijo):
                    rol, acc = permisos.rol_para(m, self.quien or "", metodo, ruta, eqs)
                    minimo = equipos.MATRIZ.get(acc or "", "")
                    return self._json(403, {"detail": f"Your role ({rol_fijo or rol or 'none'}) cannot do this; it needs {minimo or 'a rule'}.",
                                            "role": rol_fijo or rol, "required": minimo or None})
                if metodo != "GET":
                    log.info("%s %s by %s", metodo, ruta, self.quien or "agent")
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
            if metodo == "GET" and ruta == "/plan-limit":                 # E4
                return 200, limite_plan_vista(env)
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
            if ruta == "/sources" and metodo == "GET":
                return 200, lista_fuentes(d, env, semillas)
            m = re.fullmatch(r"/sources/([a-z][a-z0-9]{0,14})", ruta)
            if m and metodo in ("PUT", "DELETE"):
                from . import fuentes as F
                implicito = bool(memo_efectivo(d, env)[0])
                if metodo == "PUT":
                    F.guardar_spec(d, F.validar_spec(m.group(1), self._cuerpo()), implicito)
                    log.info("source %s saved", m.group(1))
                else:
                    try:
                        F.borrar_spec(d, m.group(1), implicito)
                    except KeyError:
                        raise Falta("Source not found.") from None
                    log.info("source %s removed", m.group(1))
                return 200, lista_fuentes(d, env, semillas)
            if ruta == "/google/login" and metodo == "GET":
                return self._google_login()
            if ruta == "/google/callback" and metodo == "GET":
                return self._google_callback()
            if ruta == "/projects/activity" and metodo == "GET":
                sync, scope = self._qs("sync", "scope")
                return 200, actividad(d, env, semillas, sync == "1", scope)
            if ruta == "/me" and metodo == "GET":
                return 200, yo_vista(d, env, semillas, sesiones.leer(d, sesiones.de_cookie(self.headers.get("Cookie"))))
            if ruta == "/auth/login" and metodo == "GET":
                return self._auth_login()
            if ruta == "/auth/callback" and metodo == "GET":
                return self._auth_callback()
            if ruta == "/auth/logout" and metodo == "POST":
                sesiones.borrar(d, sesiones.de_cookie(self.headers.get("Cookie")))
                return self._json_cookie(200, {"ok": True}, self._cookie("", 0))
            if ruta == "/auth/check" and metodo == "GET":              # para `auth_request` de nginx (/files/*)
                ok = not modo_equipo(d, env) or bool(sesiones.leer(d, sesiones.de_cookie(self.headers.get("Cookie"))))
                return (200, {"ok": True}) if ok else (401, {"detail": "Sign in with GitHub first."})
            if ruta == "/team" and metodo == "GET":
                scope, days, sync = self._qs("scope", "days", "sync")
                return 200, equipo_vista(d, env, semillas, scope, days, sync == "1")
            if ruta == "/github/repos" and metodo == "GET":
                tk = (secretos.leer(d).get("github") or {}).get("token") or env.get("GITHUB_TOKEN", "").strip()
                if not tk or secretos.es_ejemplo(tk):
                    return 200, {"connected": False, "repos": []}
                try:
                    return 200, {"connected": True, "repos": github.listar(tk, parse_qs(urlsplit(self.path).query).get("q", [""])[0])}
                except httpx.HTTPError:
                    return 200, {"connected": True, "repos": [], "error": "GitHub did not accept the saved token."}
            if ruta == "/projects" and metodo == "GET":
                return 200, lista_proyectos(d, semillas, env, self._qs("scope")[0])
            if ruta == "/environments" and metodo == "GET":
                return 200, lista_ambientes(d, semillas)
            mb = re.fullmatch(r"/teams/([a-z][a-z0-9_-]{0,40})/budget", ruta)
            if mb and metodo == "PUT":                                   # C6: tope por equipo (se suma al global)
                m_eq, err = equipos.leer(d)
                if err or mb.group(1) not in m_eq.equipos:
                    raise ValueError(err or f"Unknown team: {mb.group(1)}.")
                cuerpo = equipos.a_dict(m_eq)
                for e in cuerpo["equipos"]:
                    if e["id"] == mb.group(1):
                        e["presupuesto"] = self._cuerpo()
                equipos.guardar(d, cuerpo, _en_uso(d, semillas))
                log.info("team budget saved: %s", mb.group(1))
                return 200, lista_equipos(d, semillas)
            if ruta == "/teams" and metodo == "GET":
                return 200, lista_equipos(d, semillas)
            if ruta == "/teams" and metodo == "PUT":                    # el archivo entero; la cabecera la exige `_atender`
                equipos.guardar(d, self._cuerpo(), _en_uso(d, semillas))
                log.info("teams saved")
                return 200, lista_equipos(d, semillas)
            m = re.fullmatch(r"/projects/([a-z][a-z0-9_-]{0,40})/threads(?:/([A-Za-z0-9_-]{1,64}))?", ruta)
            if m and metodo == "GET":
                hilos = Hilos(Path(env.get("WORKDIR", "/work")) / "hilos")
                if m.group(2):
                    return 200, {"id": m.group(2), "messages": hilos.leer(m.group(1), m.group(2), 200)}
                hs = hilos.listar(m.group(1))
                if self._qs("mine")[0] == "1":                         # C3: "Only my threads"; el universal siempre se ve
                    login = yo_actual(d, env, semillas, equipos.cargar_equipos(d))
                    hs = [h for h in hs if h["universal"] or (login and h.get("owner") == login)]
                return 200, {"threads": hs}
            m = re.fullmatch(r"/projects/([a-z][a-z0-9_-]{0,40})/agents", ruta)
            if m and metodo == "GET":                                   # E3: instancias, latido, ticket actual y gasto
                return 200, agentes(d, env, semillas, m.group(1))
            m = re.fullmatch(r"/projects/([a-z][a-z0-9_-]{0,40})/active", ruta)
            if m and metodo == "GET":                                   # D3: tickets activos con avance, responsables e iteracion
                from . import avance, fuentes as F
                ps = proyectos.cargar_proyectos(semillas, d)
                filas = []
                for f in F.cargar(_cfg_fuentes(d, env, semillas)).lista:
                    if hasattr(f, "filas_avance"):
                        filas += f.filas_avance()
                grupos = avance.activos(filas)
                for g in grupos:                                        # solo lo del proyecto: la epica o alguno de sus hijos lo nombra
                    g["items"] = [i for i in g["items"] if any(getattr(proyectos.resolver(str(t), ps).proyecto, "id", None) == m.group(1)
                                                               for t in [i["title"]] + [c["title"] for c in i.get("children", [])])]
                return 200, {"project": m.group(1), "iterations": [g for g in grupos if g["items"]]}
            m = re.fullmatch(r"/projects/([a-z][a-z0-9_-]{0,40})", ruta)
            if m and metodo == "PUT":
                c = self._cuerpo()
                pedidos = c.get("equipos") if isinstance(c.get("equipos"), list) else []
                faltan = [e for e in pedidos if e not in equipos.cargar_equipos(d).equipos]
                if faltan:
                    raise ValueError(f"Unknown team: {', '.join(map(str, faltan))}.")
                proyectos.guardar(semillas, d, m.group(1), c)
                tk = c.get("token")
                if isinstance(tk, str) and tk.strip():
                    secretos.guardar_token_proyecto(d, m.group(1), tk)
                log.info("project %s saved", m.group(1))
                return 200, lista_proyectos(d, semillas)
            if m and metodo == "DELETE":
                try:
                    proyectos.borrar(semillas, d, m.group(1))
                except KeyError:
                    raise Falta("Project not found.") from None
                secretos.borrar_token_proyecto(d, m.group(1))
                log.info("project %s deleted", m.group(1))
                return 200, lista_proyectos(d, semillas)
            m = re.fullmatch(r"/projects/([a-z][a-z0-9_-]{0,40})/(environments|promote)", ruta)
            if m and (metodo, m.group(2)) in (("GET", "environments"), ("POST", "promote")):   # D4: panel Ambientes
                from . import panel_ambientes as PA
                try:
                    if metodo == "GET":
                        return 200, PA.vista(d, semillas, env, m.group(1))
                    res = PA.promover(d, semillas, env, m.group(1), self._cuerpo())
                except KeyError:
                    raise Falta("Project not found.") from None
                log.info("promote %s: %s", m.group(1), res.get("motivo"))
                return 200, res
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

        def _token_servicio(self) -> bool:
            esperado = env.get("AJUSTES_TOKEN", "").strip()
            dado = self.headers.get("Authorization", "")
            return bool(esperado) and secrets.compare_digest(dado.encode(), f"Bearer {esperado}".encode())

        def _base(self) -> str:
            """`AUTH_URL_BASE` (https://… fijo, recomendado en equipo) o el Host de la peticion."""
            return env.get("AUTH_URL_BASE", "").strip().rstrip("/") or f"http://{self.headers.get('Host', 'localhost:8080')}"

        def _cookie(self, valor: str, edad: int) -> str:
            seguro = "; Secure" if self._base().startswith("https://") else ""
            return f"{sesiones.COOKIE}={valor}; HttpOnly{seguro}; SameSite=Lax; Path=/; Max-Age={edad}"

        def _json_cookie(self, codigo: int, cuerpo, cookie: str):
            datos = json.dumps(cuerpo).encode()
            self.send_response(codigo)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(datos)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("Set-Cookie", cookie)
            self.end_headers()
            self.wfile.write(datos)
            return None, None

        def _auth_login(self):
            if not github_configurado(env):
                return 400, {"detail": "Set GITHUB_OAUTH_CLIENT_ID and GITHUB_OAUTH_CLIENT_SECRET first."}
            estado = secrets.token_urlsafe(24)
            _OAUTH_GH[estado] = time.time() + 600
            for k in [k for k, v in _OAUTH_GH.items() if v < time.time()]:
                _OAUTH_GH.pop(k, None)
            from urllib.parse import urlencode
            q = urlencode({"client_id": env["GITHUB_OAUTH_CLIENT_ID"].strip(), "scope": "read:user", "state": estado,
                           "redirect_uri": f"{self._base()}/api/settings/auth/callback", "allow_signup": "false"})
            return self._redirigir(f"{GITHUB_AUTORIZAR}?{q}")

        def _auth_callback(self):
            code, estado = self._qs("code", "state")
            if not code or not github_configurado(env) or _OAUTH_GH.pop(estado, 0) < time.time():
                return self._redirigir("/#/?login=error")
            try:
                login = login_github(env, code, f"{self._base()}/api/settings/auth/callback")
            except (ValueError, KeyError, httpx.HTTPError) as e:
                log.warning("github login failed: %s", type(e).__name__)
                return self._redirigir("/#/?login=error")
            if login not in equipos.cargar_equipos(d).personas:
                log.info("github login rejected: %s is not a member", login)
                return 403, {"detail": "Not a member."}
            sid = sesiones.crear(d, login)
            log.info("signed in: %s", login)
            return self._redirigir("/", self._cookie(sid, sesiones.DURACION))

        def _redirigir(self, destino: str, cookie: str | None = None):
            self.send_response(302)
            if cookie:
                self.send_header("Set-Cookie", cookie)
            self.send_header("Location", destino)
            self.send_header("Content-Length", "0")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            return None, None

        def _redirect_uri(self) -> str:
            return f"http://{self.headers.get('Host', 'localhost:8080')}/api/settings/google/callback"

        def _google_login(self):
            if solo_lectura(env):
                return 403, {"detail": "The workspace is in read-only mode."}
            from .fuentes.google_tasks import GoogleAuth
            auth = GoogleAuth(d, Path(env.get("WORKDIR", "/work")))
            if not auth.configurado():
                return 400, {"detail": "Save the Google client ID and secret in Connections first."}
            estado = secrets.token_urlsafe(24)
            _OAUTH[estado] = time.time() + 600
            for k in [k for k, v in _OAUTH.items() if v < time.time()]:
                _OAUTH.pop(k, None)
            return self._redirigir(auth.url_login(self._redirect_uri(), estado))

        def _google_callback(self):
            if solo_lectura(env):                                # el callback guarda el login: no debe saltarse el modo solo lectura
                return 403, {"detail": "The workspace is in read-only mode."}
            from .fuentes.base import ErrorFuente
            from .fuentes.google_tasks import GoogleAuth
            code, estado, error = self._qs("code", "state", "error")
            if error or not code or _OAUTH.pop(estado, 0) < time.time():
                return self._redirigir("/#/connections?google=error")
            try:
                tok = GoogleAuth(d, Path(env.get("WORKDIR", "/work"))).intercambiar(code, self._redirect_uri())
                if not tok["refresh_token"]:
                    return self._redirigir("/#/connections?google=norefresh")
                secretos.guardar_login_google(d, tok["refresh_token"], tok.get("email", ""))
            except (ErrorFuente, ValueError, httpx.HTTPError) as e:
                log.warning("google login failed: %s", e)
                return self._redirigir("/#/connections?google=error")
            log.info("google connected")
            return self._redirigir("/#/connections?google=ok")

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
