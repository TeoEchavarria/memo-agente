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

from . import autopilot, bugs, catalogo as CT, consulta, declaracion, dependencias, entrega, equipos, permisos, proyectos, repos, secretos, sesiones
from . import jobs as J
from . import github
from .hilos import Hilos

log = logging.getLogger("ajustes")
MAX_CUERPO = 96 * 1024
MAX_CUERPO_BUGS = 6 * 1024 * 1024          # un reporte de bug lleva hasta dos capturas en base64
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


_CONFIG_VIVO: dict = {}        # proyecto -> (cuando, cache): lo que un Refresh leyo en vivo (la interfaz no puede escribir en /work)


def _workdir(env: dict | None) -> Path:
    return Path((env or {}).get("WORKDIR") or os.environ.get("WORKDIR") or "/work")


def estado_config(d: Path, env: dict | None, p) -> dict | None:
    """Lo que se sabe del `.memo-agente.yml` de un proyecto (cache del agente, o lo ultimo leido en vivo si es mas nuevo). None si no lo usa."""
    from . import configrepo
    o = configrepo.origen_de(p)
    if o is None:
        return None
    repo, rama, ruta, _al = o
    c = configrepo.leer_cache(_workdir(env), p.id) or {}
    v = _CONFIG_VIVO.get(p.id)
    if v and (time.time() - v[0] < 900) and str(v[1].get("leido", "")) >= str(c.get("leido", "")):
        c = v[1]
    return {"repo": p.config_repo, "full_repo": repo, "path": ruta, "branch": rama, "estado": c.get("estado") or "pending", "sha": (c.get("sha") or "")[:7], "leido": c.get("leido"),
            "errores": list(c.get("errores") or []), "avisos": list(c.get("avisos") or []), "origen": list(p.origen), "tiene_texto": bool(c.get("texto"))}


def config_proyecto(d: Path, env: dict, semillas: Path, pid: str, sincronizar: bool = False, con_texto: bool = False) -> dict:
    """Detalle del archivo de configuracion de un proyecto; con `sincronizar` lo lee de GitHub ahora (sin escribir: el volumen es de solo lectura)."""
    from . import configrepo
    p = proyectos.cargar_proyectos(semillas, d, _workdir(env)).get(pid)
    if p is None:
        raise Falta("Project not found.")
    o = configrepo.origen_de(p)
    if o is None:
        return {"enabled": False, "repos": [{"alias": r.alias, "repo": r.repo} for r in p.repos], "default_path": proyectos.RUTA_YAML}
    if sincronizar:
        repo, rama, ruta, aliases = o
        r = configrepo.bajar(_workdir(env), pid, repo, rama, ruta, aliases, _token_github(d, env, pid), guardar=False)
        _CONFIG_VIVO[pid] = (time.time(), r)
        _pedir_sync(d)                                           # y que el agente la guarde: la interfaz no puede escribir en /work
    out = {"enabled": True, **(estado_config(d, env, p) or {}), "repos": [{"alias": r.alias, "repo": r.repo} for r in p.repos], "default_path": proyectos.RUTA_YAML}
    if con_texto:
        v = _CONFIG_VIVO.get(pid)
        out["text"] = ((v[1] if v else None) or configrepo.leer_cache(_workdir(env), pid) or {}).get("texto", "")
    return out


def validar_config(d: Path, env: dict, semillas: Path, pid: str, cuerpo: dict) -> dict:
    """Valida un `.memo-agente.yml` sin guardarlo (el editor lo llama mientras escribes): errores con linea, avisos y un resumen de lo que dejaria."""
    from . import configrepo
    p = proyectos.cargar_proyectos(semillas, d, _workdir(env), sin_yaml=True).get(pid)
    if p is None:
        raise Falta("Project not found.")
    texto = (cuerpo or {}).get("text")
    if not isinstance(texto, str):
        raise ValueError("Send the file as {text}.")
    r = configrepo.parsear(texto, tuple(x.alias for x in p.repos))
    resumen = {a: [{"branch": b["rama"], "env": b["ambiente"], "auto_merge": b["auto_merge"], "pipelines": len(b["pipelines"])} for b in v.get("ramas", [])]
               for a, v in (r.datos.get("repos") or {}).items()} if r.ok else {}
    return {"ok": r.ok, "errors": r.errores, "warnings": r.avisos, "summary": resumen, "owns": r.datos.get("origen", []) if r.ok else []}


def plantilla_config(d: Path, env: dict, semillas: Path, pid: str) -> dict:
    from . import configrepo
    p = proyectos.cargar_proyectos(semillas, d, _workdir(env), sin_yaml=True).get(pid)
    if p is None:
        raise Falta("Project not found.")
    return {"text": configrepo.plantilla_desde(p)}


def proponer_config(d: Path, env: dict, semillas: Path, pid: str, cuerpo: dict) -> dict:
    """Abre un PR que crea o actualiza el `.memo-agente.yml` con el texto dado (validado antes). Nunca escribe directo ni se fusiona solo."""
    from . import configrepo
    p = proyectos.cargar_proyectos(semillas, d, _workdir(env)).get(pid)
    if p is None:
        raise Falta("Project not found.")
    o = configrepo.origen_de(p)
    if o is None:
        raise ValueError("Choose the repository and file that hold the configuration first.")
    repo, rama, ruta, aliases = o
    texto = (cuerpo or {}).get("text")
    if not isinstance(texto, str):
        raise ValueError("Send the file as {text}.")
    r = configrepo.parsear(texto, aliases)
    if not r.ok:
        raise ValueError("The file has errors: " + "; ".join(r.errores[:3]))
    try:
        pr = configrepo.proponer_pr(repo, rama, ruta, texto, _token_github(d, env, pid), str((cuerpo or {}).get("title") or ""))
    except repos.ErrorGit as e:
        raise ValueError(str(e)) from None
    log.info("config PR opened for %s: %s", pid, pr["url"])
    return {"ok": True, **pr}


def fijar_origen_config(d: Path, env: dict, semillas: Path, pid: str, cuerpo: dict) -> dict:
    """Elige que repo y que archivo trae la configuracion del proyecto (`{repo: alias, path}`); `{}` lo desactiva. Es un ajuste de la interfaz (no del YAML)."""
    p = proyectos.cargar_proyectos(semillas, d, _workdir(env), sin_yaml=True).get(pid)
    if p is None:
        raise Falta("Project not found.")
    base = proyectos._a_dict(p)
    repo = str((cuerpo or {}).get("repo") or "").strip()
    base["config"] = {"repo": repo, "path": str((cuerpo or {}).get("path") or proyectos.RUTA_YAML).strip()} if repo else {}
    proyectos.guardar(semillas, d, pid, base)
    _CONFIG_VIVO.pop(pid, None)
    log.info("config source of %s set to %s", pid, repo or "(none)")
    return config_proyecto(d, env, semillas, pid, sincronizar=bool(repo))
def lista_ambientes(d: Path, semillas: Path) -> dict:
    """D2: la cadena de ramas de cada proyecto con las reglas de su ambiente (sin cadena: solo la rama base como dev)."""
    out = []
    for p in proyectos.cargar_proyectos(semillas, d).values():
        out.append({"project": p.id, "auto_validate": p.auto_validate, "configured": bool(p.ramas),
                    "branches": [{"nombre": r.nombre, "ambiente": r.ambiente, "auto_merge": r.auto_merge, "auto_validate": r.auto_validate,
                                  "autorizacion": r.autorizacion} for r in p.cadena]})
    return {"environments": out}


def lista_proyectos(d: Path, semillas: Path, env: dict | None = None, scope: str | None = None) -> dict:
    ps = proyectos.cargar_proyectos(semillas, d, _workdir(env))
    tallas = proyectos.cargar_tallas(semillas)
    m, error = equipos.leer(d)
    sc = _scope(m, scope)
    login = yo_actual(d, env or {}, semillas, m) if sc == equipos.MIO else ""
    return {"projects": [{**proyectos._a_dict(p), "token": bool(secretos.token_proyecto(d, p.id)), "config_status": estado_config(d, env, p),
                          "teams": [{"id": e, "name": m.equipos[e].nombre} for e in p.equipos if e in m.equipos]}  # ids borrados a mano: se ignoran
                         for p in ps.values() if equipos.en_ambito(sc, login, p, None, m)],
            "scope": sc, "total": len(ps),
            "teams_error": error or None,
            "sizes": [{"key": k, "description": t.descripcion, "agents": t.agentes, "assess": t.valorar,
                       "reviewer": t.revisor, "max_usd": t.usd_max} for k, t in tallas.items()]}


_OAUTH: dict = {}                      # state del login de Google -> vence (memoria: el login dura segundos)
ESTADOS_TAREA = {"nueva": "New", "respondida": "Answered", "espera_usuario": "Waiting for you", "necesita_ok": "Needs approval",
                 "aprobada": "Approved", "rechazada": "Rejected", "hecha": "Done", "ya_esta": "Already done", "fuera": "Not started"}


def _cfg_fuentes(d: Path, env: dict, semillas: Path):
    from .config import Config
    url, token = memo_efectivo(d, env)
    return Config(memo_url=url, memo_token=token, workdir=Path(env.get("WORKDIR", "/work")), config_dir=semillas, ajustes_dir=d)


def _estado_fuente(f, sincronizar: bool) -> tuple[dict, list]:
    """Lee las tareas de una fuente. Nunca lanza: un fallo se devuelve como `error` de esa fuente."""
    info = {"id": f.id, "type": f.tipo, "label": f.etiqueta or f.tipo, "connected": True, "synced": False, "error": None}
    try:
        res = f.tareas(sincronizar)
        items = res.get("items", [])
        info["states"] = list(res.get("estados") or [])                  # los estados propios de esta fuente (Backlog, Ready... / To Do...); vacio en Google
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


_ULTIMO_SYNC = {"t": 0.0}


def _pedir_sync(d: Path) -> None:
    """Un Refresh lee las fuentes EN VIVO (lo ves ya) y ademas le pide al agente que las guarde en su almacen: si no, a los 15 s la pantalla volveria a
    leer el almacen, que no las tiene. Como mucho una peticion cada 10 s (varias pestanas o clics seguidos no llenan la carpeta)."""
    if time.time() - _ULTIMO_SYNC["t"] < 10:
        return
    _ULTIMO_SYNC["t"] = time.time()
    try:
        declaracion.pedir_sincronizacion(d)
    except OSError:
        pass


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
    if sincronizar:
        _pedir_sync(d)
    lap = _lapidas(d)
    aid = out["agent_id"] = equipos.agente_id(env)
    for f in F.cargar(_cfg_fuentes(d, env, semillas)).lista:
        info, items = _estado_fuente(f, sincronizar)
        out["sources"].append(info)
        if f.tipo == "memo":
            out["memo"] = {"connected": True, "synced": info["synced"], "error": info["error"]}
        for t in items:
            if t.get("id") in lap:                                  # borrado desde la interfaz: ya no se muestra (el agente lo purga al sincronizar)
                continue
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
                                 "awaiting": t.get("awaiting") or {"espera_usuario": "pregunta", "necesita_ok": "aprobacion"}.get(t.get("estado")),
                                 "prs": [str(u) for u in (t.get("prs") or [])][:8], "question": str(t.get("pregunta") or "")[:400], "native": str(t.get("nativo") or ""), "spent": float(t.get("gasto") or 0),
                                 "closed": bool(t.get("cerrado")), "resolving_conflict": bool(t.get("conflicto")), "after": [str(x) for x in t.get("depende") or []], "waiting": t.get("espera") or None, "content_id": str(t.get("contenido") or ""), "parent_content": str(t.get("padre") or ""), "children_total": int(t.get("hijos") or 0), "children_done": int(t.get("hijos_hechos") or 0),
                                 "url": str(t.get("url") or "") if str(t.get("url") or "").startswith("http") else "",
                                 # C4: estado del tablero (nombre configurado), desde cuándo y PR entregado
                                 "board_state": t.get("estado_tablero"), "board_key": t.get("estado_tablero_clave"),
                                 "state_since": t.get("estado_desde"), "pr": t.get("pr"),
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
    from . import mapa_api
    visibles = [p for p in proyectos.cargar_proyectos(semillas, d).values() if equipos.en_ambito(sc, yo_login, p, None, eqm)]
    pasos = mapa_api.pasos_por_persona(d, Path(env.get("WORKDIR", "/work")), visibles)
    for x in out["people"]:
        x["steps"] = pasos.get(x["login"], [])
    out["errors"] = [s["error"] for s in act["sources"] if s.get("error")]
    out["read_at"] = act["read_at"]
    return out


ACCIONES = ("answer", "approve", "reject", "validate", "changes", "start", "close", "reopen")


def _estado_solicitud(t: dict, max_fallos: int) -> str:
    """Lo que la persona ve de primerazo: que espera de ella o en que va. (`hecha` no basta: puede faltar validar.)"""
    aw = t.get("awaiting")
    if aw:
        return {"validacion": "validate", "pregunta": "answer", "aprobacion": "approve"}[aw]
    if t.get("failures", 0) >= max_fallos:
        return "failed"
    if t.get("state") == "fuera":
        return "idle"                                              # esta en el tablero pero nadie lo mando al agente
    return "done" if t.get("state") in ("hecha", "ya_esta") else "working"


def _prs(urls: list, ficha: dict) -> list[dict]:
    vistos, out = set(), []
    for p in (ficha.get("prs") or []) + [{"url": u} for u in urls]:
        u = str(p.get("url") or "")
        if u.startswith("http") and u not in vistos:
            vistos.add(u)
            n = u.rstrip("/").rsplit("/", 1)[-1]
            out.append({"url": u, "number": int(n) if n.isdigit() else None, "alias": p.get("alias") or ""})
    return out


_CACHE_BUGS: dict = {}        # repo -> (cuando, issues abiertos): el parecido no pide a GitHub mas de una vez por minuto


def config_bugs(d: Path, env: dict) -> dict:
    """Donde caen los reportes: repo (`BUGS_REPO`) y token (el de GitHub guardado o de .env). Solo booleanos hacia la interfaz."""
    repo = (env.get("BUGS_REPO", "") or bugs.REPO_POR_DEFECTO).strip()
    tk = (secretos.leer(d).get("github") or {}).get("token") or env.get("GITHUB_TOKEN", "").strip()
    return {"repo": repo if bugs.repo_valido(repo) else "", "token": "" if secretos.es_ejemplo(tk) else tk}


def _destino_bugs(d: Path, env: dict) -> tuple[str, str]:
    c = config_bugs(d, env)
    if not c["repo"]:
        raise ValueError("BUGS_REPO must look like owner/name.")
    if not c["token"]:
        raise ValueError("Connect GitHub first (Connections) so bug reports can be filed.")
    return c["repo"], c["token"]


def _manejar_bugs(fn):
    try:
        return fn()
    except bugs.ErrorBugs as e:
        raise ValueError(str(e)) from None
    except httpx.HTTPError:
        log.exception("GitHub no respondio al reporte de bug")
        raise ValueError("GitHub did not answer. Try again in a moment.") from None


def bugs_parecidos(d: Path, env: dict, cuerpo: dict) -> dict:
    repo, tk = _destino_bugs(d, env)
    reporte = _reporte_bugs(cuerpo)
    c = _CACHE_BUGS.get(repo)
    if not c or time.time() - c[0] > 60:
        c = (time.time(), _manejar_bugs(lambda: bugs.abiertos(repo, tk)))
        _CACHE_BUGS[repo] = c
    return {"repo": repo, "matches": bugs.parecidos(reporte, c[1])}


def _proyecto_de_repo(d: Path, semillas: Path, repo: str) -> str:
    return next((pid for pid, p in proyectos.cargar_proyectos(semillas, d).items() if p.repo.lower() == repo.lower()), "")


def version(env: dict) -> str:
    """Commit con el que se construyo la imagen (`make ui`), o vacio."""
    v = (env.get("MEMO_VERSION") or "").strip()
    return v if re.fullmatch(r"[0-9A-Za-z._-]{1,40}", v) else ""


def bugs_enviar(d: Path, env: dict, cuerpo: dict, semillas: Path = RAIZ / "config") -> dict:
    repo, tk = _destino_bugs(d, env)
    reporte = _reporte_bugs(cuerpo)
    entorno = {**{k: cuerpo.get(k) for k in ("browser", "viewport")}, "version": version(env)}
    modo = cuerpo.get("mode")
    if modo == "join":
        n = cuerpo.get("issue")
        if not isinstance(n, int) or n < 1:
            raise ValueError("Pick the issue to join.")
        r = _manejar_bugs(lambda: bugs.sumarse(repo, tk, n, reporte))
    elif modo == "new":
        r = _manejar_bugs(lambda: bugs.crear(repo, tk, reporte, entorno, proyecto=_proyecto_de_repo(d, semillas, repo)))
    else:
        raise ValueError("mode must be new or join.")
    _CACHE_BUGS.pop(repo, None)
    return r


def _reporte_bugs(cuerpo: dict) -> dict:
    return {"title": str(cuerpo.get("title") or "")[:200], "found": str(cuerpo.get("found") or ""), "expected": str(cuerpo.get("expected") or ""),
            "page": str(cuerpo.get("page") or "")[:200], "requests": bugs.limpiar_peticiones(cuerpo.get("requests")),
            "errors": bugs.limpiar_errores(cuerpo.get("errors")),
            "screenshot": cuerpo.get("screenshot") or "", "path_screenshot": cuerpo.get("path_screenshot") or ""}


_CACHE_CHECKS: dict = {}      # url -> (cuando, checks)
_CACHE_PR: dict = {}          # url -> (cuando, estado): GitHub se consulta a lo mas una vez por minuto por PR (lo ya mergeado/cerrado, por una hora)


def _token_github(d: Path, env: dict, proyecto: str) -> str:
    return secretos.token_proyecto(d, proyecto) or (secretos.leer(d).get("github") or {}).get("token") or env.get("GITHUB_TOKEN", "").strip()


def _estado_prs(d: Path, env: dict, proyecto: str, prs: list[dict]) -> None:
    """Pone `state` (open | draft | merged | closed | "") a cada PR, mirando GitHub en vivo (con cache). Sin token queda vacio."""
    tk = _token_github(d, env, proyecto)
    ahora = time.time()
    for p in prs:
        c = _CACHE_PR.get(p["url"])
        if c and ahora - c[0] < (3600 if c[1] in ("merged", "closed") else 45):
            p["state"], p["base"], p["head"] = c[1], c[2], c[3]
            continue
        info = entrega.info_pr(p["url"], tk) if tk else {"state": "", "base": "", "head": ""}
        p["state"], p["base"], p["head"] = info["state"], info["base"], info.get("head", "")
        _CACHE_PR[p["url"]] = (ahora, p["state"], p["base"], p["head"])
    for p in prs:                                                   # comprobaciones de los PR abiertos: cache de 8 s mientras hay pendientes (se ve cuando terminan), 45 s si no
        if p.get("state") not in ("open", "draft") or not tk:
            continue
        c = _CACHE_CHECKS.get(p["url"])
        if not c or ahora - c[0] > (8 if c[1]["state"] == "pending" else 45):
            c = (ahora, entrega.checks_pr(p["url"], tk))
            _CACHE_CHECKS[p["url"]] = c
        p["checks"] = c[1]


def _etiqueta(url: str) -> str:
    """ID corto y legible del ticket a partir de su enlace: `#12` (issue/PR de GitHub), `ADO-123` (Azure DevOps); vacio si no se reconoce."""
    m = re.search(r"/(?:issues|pull)/(\d+)\b", url) or None
    if m:
        return "#" + m.group(1)
    m = re.search(r"/_workitems/edit/(\d+)", url) or re.search(r"/workitems/(\d+)", url)
    return "ADO-" + m.group(1) if m else ""


def _ligar_epicas(out: list[dict]) -> None:
    """Pone a cada solicitud su epica (`parent`: el `id` de la solicitud padre, si el tablero la tiene entre sus items), sus `children` y si es `epic`.
    Una epica puede tener mas hijos en el tablero (`children_total`) que solicitudes aqui (lo ya hecho que el agente no conocio)."""
    por_contenido = {r["content_id"]: r["id"] for r in out if r["content_id"]}
    for r in out:
        r["parent"] = por_contenido.get(r.pop("parent_content"))
    hijos: dict = {}
    for r in out:
        if r["parent"]:
            hijos.setdefault(r["parent"], []).append(r["id"])
    por_id = {r["id"]: r for r in out}
    for r in out:
        r["children"] = hijos.get(r["id"], [])
        r["epic"] = bool(r["children"]) or r["children_total"] > 0
        if r["epic"]:                                              # GitHub solo cuenta como hechas las sub-issues CERRADAS: una tarjeta en Done tambien es avance
            hechas = sum(1 for h in r["children"] if por_id[h].get("state") == "done" or str(por_id[h].get("native", "")).lower() == "done")
            r["children_closed"] = max(r.get("children_closed", 0), sum(1 for h in r["children"] if por_id[h].get("closed")))      # solo lo CERRADO esta completo
            r["children_done"] = max(r.get("children_done", 0), hechas)
            r["children_total"] = max(r.get("children_total", 0), len(r["children"]))


LIMITES_AGENTE = {"tokens_hora": (0, 5_000_000), "tokens_dia": (0, 20_000_000), "usd_corrida": (0.1, 20.0), "tickets_a_la_vez": (1, 4)}


def limites_agente(d: Path, env: dict) -> dict:
    """Los topes de gasto del agente (tokens por hora y por dia, USD por corrida), lo gastado y si puede correr ahora. Es lo que el agente lee de
    `/ajustes/agente-config.json`: NO es la configuracion de Memo, que solo gobierna a Memo."""
    from .fuentes.local import Local
    work = Path(env.get("WORKDIR", "/work"))
    return {**Local(work, d).config(), "agent": _agente_vivo(work)}


def _agente_vivo(work: Path) -> dict:
    """Si el agente da señales: su latido (uno por vuelta del bucle) es reciente, o esta dentro de una corrida (el bucle no late mientras corre)."""
    from datetime import datetime, timedelta, timezone
    from .fuentes.local import leer_json
    try:
        visto = (work / "latido").stat().st_mtime
    except OSError:
        visto = 0.0
    corte = (datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(minutes=65)).isoformat(timespec="seconds")
    corriendo = any(isinstance(x, dict) and x.get("estado") == "en_curso" and x.get("inicio", "") >= corte for x in leer_json(work / "corridas.json", [])[-20:])
    return {"alive": corriendo or time.time() - visto < 900, "running": corriendo, "seen": datetime.fromtimestamp(visto, timezone.utc).isoformat(timespec="seconds") if visto else None}


def fijar_limites(d: Path, env: dict, semillas: Path, cuerpo: dict) -> dict:
    """Cambia los topes del agente. 0 en tokens = sin tope. Si con el cambio el agente puede volver a trabajar, se le despierta para que retome lo suyo."""
    from .fuentes.local import escribir_json, leer_json
    ruta = d / "agente-config.json"
    cfg = leer_json(ruta, {})
    for k, (lo, hi) in LIMITES_AGENTE.items():
        if k not in cuerpo:
            continue
        try:
            v = float(cuerpo[k]) if k == "usd_corrida" else int(cuerpo[k])
        except (TypeError, ValueError):
            raise ValueError(f"{k} must be a number.") from None
        if not lo <= v <= hi:
            raise ValueError(f"{k} must be between {lo:,} and {hi:,}.")
        cfg[k] = v
    if "activo" in cuerpo:
        cfg["activo"] = bool(cuerpo["activo"])
    escribir_json(ruta, cfg)
    c = limites_agente(d, env)
    despierta = False
    if c["permitido"]:
        try:
            despierta = bool(job_correr(d, semillas, "memo_agent"))
        except (ValueError, Falta, OSError):
            despierta = False
    log.info("agent limits saved")
    return {**c, "woken": despierta}


def _marcar_detenidas(d: Path, env: dict, out: list[dict]) -> None:
    """`stopped`: por que una solicitud que el agente debe trabajar NO avanza, para no dejar la etiqueta de la fuente (p. ej. «Needs info» cuando ya
    contestaste). Va despues de otro ticket -> `waiting`; tope de tokens alcanzado -> `budget` (con cuando se libera); ya tiene tu respuesta y no hay una corrida
    en marcha -> `queued`."""
    from datetime import datetime, timedelta, timezone
    from .fuentes.local import Local, leer_json
    work = Path(env.get("WORKDIR", "/work"))
    esperando = [r for r in out if r["state"] == "working" and r["store_state"] in ("nueva", "respondida")]
    if not esperando:
        return
    c = Local(work, d).config()
    corte = (datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(minutes=30)).isoformat(timespec="seconds")
    corriendo = any(x.get("estado") == "en_curso" and x.get("inicio", "") >= corte for x in leer_json(work / "corridas.json", []))
    for r in esperando:
        w = r.get("waiting") or ({"por": r["after"], "motivo": "The agent checks the order on its next read."} if r.get("after") and r["updated"] is None else None)
        if w:                                                        # `Depends on #12`: no lo arregla ningun tope
            r["stopped"] = {"kind": "waiting", "label": "Waiting for " + ", ".join(w["por"]), "reason": w["motivo"], "problem": bool(w.get("problema"))}
        elif c.get("plan"):                                            # el cupo del plan de Claude (5 h / semanal): no se arregla subiendo topes, se espera al reinicio
            r["stopped"] = {"kind": "plan", "label": "Paused · plan limit", "reason": "Claude plan limit reached", "resume_at": c["plan"]["hasta"]}
        elif not c["permitido"]:
            ventana = c["ultima_hora"] if "hora" in c["motivo"] else c["ultimas_24h"]
            tope = c["config"]["tokens_hora" if "hora" in c["motivo"] else "tokens_dia"]
            r["stopped"] = {"kind": "budget", "label": "Paused · token limit", "reason": "hourly token limit reached" if "hora" in c["motivo"] else "daily token limit reached", "used": ventana["tokens"], "cap": tope, "resume_at": c["reanuda"]}
        elif r["store_state"] == "respondida" and not corriendo:
            r["stopped"] = {"kind": "queued", "label": "Answered · queued", "reason": "The agent has your answer and continues on its next run."}


def solicitudes(d: Path, env: dict, semillas: Path, proyecto: str, sincronizar: bool = False) -> dict:
    """Las solicitudes de un proyecto ya combinadas (fuente + hilo + ficha), con las que esperan algo de ti primero. Solo lectura."""
    from .hilos import Hilos, limpiar_titulo
    act = actividad(d, env, semillas, sincronizar)
    hilos = Hilos(Path(env.get("WORKDIR", "/work")) / "hilos")
    orden = {"validate": 0, "merge": 0, "answer": 0, "approve": 0, "failed": 1, "working": 2, "idle": 3, "done": 4}
    out = []
    for t in act["tasks"]:
        if t["project"] != proyecto:
            continue
        ficha = hilos.ficha(proyecto, t["id"]) or {}
        ms = hilos.leer(proyecto, t["id"])
        estado = _estado_solicitud(t, act["max_failures"])
        prs = _prs(t["prs"], ficha)
        if prs and estado in ("done", "validate"):
            _estado_prs(d, env, proyecto, prs)
            if estado == "done" and any(p["state"] in ("open", "draft") for p in prs):
                estado = "merge"                                  # validado, pero el PR sigue abierto: falta aceptarlo
        out.append({"id": t["id"], "source": t["source"], "owner": t.get("owner"), "owner_name": t.get("owner_name"), "title": (ficha.get("tema") or limpiar_titulo(t["title"]) or t["title"])[:80], "full_title": t["title"],
                    "state": estado, "summary": str(ficha.get("resumen") or t["summary"] or "").splitlines()[0][:160] if (ficha.get("resumen") or t["summary"]) else "",
                    "prs": prs, "awaiting": t["awaiting"], "question": str(ficha.get("pregunta") or t["question"] or "")[:300],
                    "updated": t["updated"], "repo": t["repo"], "size": t["size"], "has_ficha": bool(ficha), "url": t["url"], "key": _etiqueta(t["url"]), "native": t["native"], "spent": t["spent"], "store_state": t["state"], "failures": t["failures"],
                    "closed": bool(t.get("closed")), "resolving_conflict": bool(t.get("resolving_conflict")), "after": t.get("after") or [], "waiting": t.get("waiting"), "content_id": t["content_id"], "parent_content": t["parent_content"], "children_total": t["children_total"], "children_done": t["children_done"],
                    "thread": {"messages": len(ms), "closed": bool(ms) and ms[-1].get("tipo") == "cierre"}})
    _ligar_epicas(out)
    for r in out:                                                   # ya contestaste: la pregunta de antes (que quedo como resumen) no debe seguir bajo el titulo
        if r["state"] == "working" and r["store_state"] == "respondida":
            r["summary"] = "Working on your answer."
    _marcar_detenidas(d, env, out)
    conf = autopilot.cargar(d)
    por_id = {r["id"]: r for r in out}
    for r in out:                                                   # modo autonomo: el estado de cada epica, derivado de sus tareas y su gasto
        if r["epic"]:
            hijas = [{"id": h["id"], "estado": h["store_state"], "awaiting": h["awaiting"], "fallos": h["failures"], "gasto": h["spent"], "num": autopilot.numero(h["url"]),
                      "fuera": h["store_state"] == "fuera"} for h in (por_id[i] for i in r["children"])]
            r["autopilot"] = autopilot.estado_epica(hijas, conf.get(r["content_id"]), act["max_failures"])
    out.sort(key=lambda r: (orden[r["state"]], -(_ts(r["updated"]))))
    return {"requests": out, "sources": act["sources"], "last_trigger": act["last_trigger"]}


def eventos_proyecto(d: Path, env: dict, semillas: Path, proyecto: str, tope: int = 60) -> dict:
    """Linea de tiempo del proyecto: lo ultimo que paso en sus solicitudes (peticion, pregunta, respuesta, entrega, espera de validacion, cierre) y
    sus runs. Se deriva de los hilos y del estado de los runs que ya se guardan; no escribe nada. Lo mas reciente primero."""
    from .hilos import UNIVERSAL, Hilos, limpiar_titulo
    work = Path(env.get("WORKDIR", "/work"))
    hilos = Hilos(work / "hilos")
    out = []
    for h in hilos.listar(proyecto):
        if h["id"] == UNIVERSAL:
            continue
        ficha = hilos.ficha(proyecto, h["id"]) or {}
        ms = hilos.leer(proyecto, h["id"])
        titulo = ficha.get("tema") or h.get("tema") or limpiar_titulo(next((m["texto"] for m in ms), "")) or h["id"]
        prs = _prs([], ficha)
        primero = True
        for m in ms:
            de, tipo, texto = m.get("de", ""), m.get("tipo", ""), str(m.get("texto", ""))
            kind = None
            if primero and de == "usuario":
                kind = "request"
            elif tipo == "pregunta":
                kind = "question"
            elif de == "usuario" and tipo == "respuesta":
                kind = "reply"
            elif de == "entrega" and not texto.startswith("PR description"):
                kind = "delivery"
            elif de == "sistema" and texto.startswith("Waiting for the user to validate"):
                kind = "waiting"
            elif de == "sistema" and texto.startswith("Merged PR"):
                kind = "merged"
            elif de == "sistema" and texto.startswith("Promoted "):
                kind = "promoted"
            elif tipo == "aviso" and texto.startswith(("Auto-merge failed", "Auto-promotion")):
                kind = "merge_failed"
            elif tipo == "cierre":
                kind = "closed"
            primero = False
            if kind:
                ev = {"t": m["t"], "kind": kind, "ticket": h["id"], "title": titulo[:80], "text": m["resumen"]}
                if kind == "delivery":
                    ev["prs"] = [p for p in prs] or _prs(re.findall(r"https?://\S+/pull/\d+", texto), {})
                out.append(ev)
    try:
        runs = json.loads((work / "jobs-estado.json").read_text(encoding="utf-8")).get("jobs", {}).get("memo_agent", {}).get("runs", [])
    except (OSError, ValueError):
        runs = []
    for r in runs[:20]:
        if proyecto in ((r.get("recursos") or {}).get("proyectos") or []):
            out.append({"t": r.get("inicio") or "", "kind": "run", "ticket": None, "title": "Agent run", "state": r.get("estado"), "run": r.get("id"),
                        "text": ((r.get("eventos") or [{}])[-1]).get("texto", "")[:160] or str(r.get("estado") or ""), "usd": r.get("usd", 0)})
    out = [e for e in out if _ts(e["t"])]
    out.sort(key=lambda e: -_ts(e["t"]))
    return {"events": out[:tope]}


def _ts(iso) -> float:
    """Marca de tiempo para ordenar (acepta `Z`, `+00:00` o sin zona); 0 si no se entiende."""
    from datetime import datetime, timezone
    try:
        dt = datetime.fromisoformat(str(iso).replace("Z", "+00:00"))
        return (dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)).timestamp()
    except ValueError:
        return 0.0


def solicitud_detalle(d: Path, env: dict, semillas: Path, proyecto: str, tid: str) -> dict:
    from .hilos import Hilos
    hilos = Hilos(Path(env.get("WORKDIR", "/work")) / "hilos")
    ms = hilos.leer(proyecto, tid, 200)
    ms += _respuestas_sin_espejar(d, env, semillas, tid, ms)
    return {"id": tid, "ficha": hilos.ficha(proyecto, tid), "messages": ms}


def _respuestas_sin_espejar(d: Path, env: dict, semillas: Path, tid: str, ms: list[dict]) -> list[dict]:
    """Tu respuesta desde la pantalla ya esta en el almacen de la fuente (el agente la sincroniza al instante), pero el hilo solo la copia cuando el
    agente VUELVE a trabajar el ticket: si esta frenado (tope de tokens por hora, otra corrida), no se veria. Aqui se muestra ya, marcada como pendiente."""
    try:
        from . import fuentes as F
        f = next((f for f in F.cargar(_cfg_fuentes(d, env, semillas)).lista if getattr(f, "almacen", None) is not None and f.almacen.get(tid)), None)
        if f is None:
            return []
        ya = {(m.get("de"), m.get("texto")) for m in ms}
        out = []
        for m in f.almacen.mensajes(tid):
            texto = str(m.get("texto", ""))[:4000]
            if m.get("rol") in ("usuario", "user", "teo") and texto and ("usuario", texto) not in ya:
                cuando = str(m.get("creado") or "")
                out.append({"t": cuando if "+" in cuando or cuando.endswith("Z") else cuando + "+00:00", "de": "usuario", "tipo": "respuesta", "texto": texto,
                            "resumen": "Your answer · received, the agent will continue", "pendiente": True})
        return out
    except Exception:  # noqa: BLE001 - es un adorno de la pantalla: nunca tumba el detalle del hilo
        return []


class SinPermiso(Exception):
    """El rol de la persona no alcanza para ESTE caso de una ruta que en general si puede usar (HTTP 403)."""


def merge_solicitud(d: Path, env: dict, semillas: Path, proyecto: str, tid: str, puede_prod: bool = True) -> dict:
    """Acepta los PR abiertos de una solicitud: saca el borrador, squash merge y borra la rama. Si la solicitud espera tu validacion, la valida tambien
    (despues del merge, para que un merge rechazado no deje el hilo cerrado)."""
    ps = proyectos.cargar_proyectos(semillas, d)
    p = ps.get(proyecto)
    if p is None:
        raise Falta("Project not found.")
    item = next((r for r in solicitudes(d, env, semillas, proyecto)["requests"] if r["id"] == tid), None)
    if item is None:
        raise Falta("Request not found.")
    pendientes = [x for x in item["prs"] if x["state"] not in ("merged", "closed")]
    if not pendientes:
        raise ValueError("There is no open pull request to merge.")
    por_repo = {r.repo.lower(): r for r in p.repos}
    tk = _token_github(d, env, proyecto)
    hechos, borradas = [], 0
    if not puede_prod:                                              # fusionar hacia produccion es promover por otra via: pide el mismo rol
        prods = {r.repo.lower(): r.cadena[-1].nombre for r in p.repos if len(r.cadena) > 1}
        for x in pendientes:
            ref = entrega.partir_url(x["url"])
            if ref and x.get("base") and x["base"] == prods.get(ref[0].lower()):
                raise SinPermiso("This pull request targets production; it needs the same role as promoting (lead).")
    for x in pendientes:
        ref = entrega.partir_url(x["url"])
        rp = por_repo.get(ref[0].lower()) if ref else None
        if rp is None:
            raise ValueError("That pull request does not belong to this project's repositories.")
        try:
            cad = rp.cadena if puede_prod or len(rp.cadena) == 1 else rp.cadena[:-1]
            r = entrega.mergear(x["url"], ref[0], rp.rama_base, tk, rama_prod=rp.rama_prod if puede_prod else "", solo_claude=False, permitidas=tuple(b.nombre for b in cad))
        except repos.ErrorGit as e:
            raise ValueError((f"PR #{hechos[-1]} was merged, but " if hechos else "") + f"PR #{ref[1]} could not be merged. {e}") from None
        _CACHE_PR.pop(x["url"], None)
        hechos.append(ref[1])
        borradas += bool(r["branch_deleted"])
    validado, aviso = False, ""
    if item["awaiting"] == "validacion":
        try:
            responder_solicitud(d, env, semillas, proyecto, tid, {"action": "validate"})
            validado = True
        except (ValueError, Falta) as e:
            aviso = f"Merged, but the validation could not be written: {e}"
    else:
        try:
            job_correr(d, semillas, "memo_agente")                 # el agente anota el merge en el hilo en su siguiente vuelta
        except (ValueError, Falta):
            pass
    log.info("merged PR(s) %s of %s/%s", hechos, proyecto, tid)
    return {"ok": True, "merged": hechos, "branches_deleted": borradas, "validated": validado, "warning": aviso}


_CACHE_AHEAD: dict = {}


def ambientes_proyecto(d: Path, env: dict, semillas: Path, proyecto: str) -> dict:
    """La cadena de ramas de cada repo del proyecto, en orden (la primera recibe el trabajo del agente; cada una se promueve a la siguiente), con su
    auto_merge y cuantos commits le faltan respecto a la anterior. Lee GitHub en vivo (cache de 45 s); sin token, `ahead` queda en null."""
    p = proyectos.cargar_proyectos(semillas, d).get(proyecto)
    if p is None:                                                  # igual que requests y events: un proyecto sin datos es una lista vacia
        return {"environments": []}
    tk = _token_github(d, env, proyecto)
    out = []
    for r in p.repos:
        cad, ramas = r.cadena, []
        for i, b in enumerate(cad):
            ahead = None
            if i:
                clave, ahora = (r.repo, cad[i - 1].nombre, b.nombre), time.time()
                c = _CACHE_AHEAD.get(clave)
                if not c or ahora - c[0] > 45:
                    c = (ahora, entrega.adelantados(r.repo, b.nombre, cad[i - 1].nombre, tk))
                    _CACHE_AHEAD[clave] = c
                ahead = c[1]
            ultima = len(cad) > 1 and i == len(cad) - 1             # produccion: nunca recibe un merge automatico, haya lo que haya en los ajustes
            ramas.append({"name": b.nombre, "auto_merge": b.auto_merge and not ultima, "ahead": ahead, "locked": ultima,
                          "env": b.ambiente or ("dev" if i == 0 and len(cad) > 1 else "prod" if ultima else "" if len(cad) == 1 else "staging"),
                          **_pipelines_de(r, cad, i, tk)})
        out.append({"alias": r.alias, "repo": r.repo, "branches": ramas})
    return {"environments": out}


_CACHE_WF: dict = {}           # (repo, workflow, rama) -> (cuando, run)
_CACHE_REQ: dict = {}          # (repo, workflow, rama) -> (cuando, (ok, motivo))


def _run_workflow(repo: str, wf: str, rama: str, tk: str) -> dict:
    clave, ahora = (repo, wf, rama), time.time()
    c = _CACHE_WF.get(clave)
    if not c or ahora - c[0] > (8 if c[1]["state"] in ("queued", "running") else 45):         # mientras corre se mira cada 8 s: se ve cuando termina
        c = (ahora, entrega.estado_workflow(repo, wf, rama, tk))
        _CACHE_WF[clave] = c
    return c[1]


def _requisito(repo: str, wf: str, rama: str, tk: str) -> tuple[bool, str]:
    clave, ahora = (repo, wf, rama), time.time()
    c = _CACHE_REQ.get(clave)
    if not c or ahora - c[0] > 8:
        ok, motivo, _ = entrega.requisito_ok(repo, wf, rama, tk)
        c = (ahora, (ok, motivo))
        _CACHE_REQ[clave] = c
    return c[1]


def _pipelines_de(r, cad, i: int, tk: str) -> dict:
    """Los workflows de un ambiente con su ultimo resultado y, si alguno es requisito para promover hasta aqui, si se cumple (`gate`). Vacio si el ambiente no tiene pipelines."""
    if not cad[i].pipelines:
        return {}
    lista, gate = [], None
    for pp in cad[i].pipelines:
        origen = cad[i - 1].nombre if (pp.get("al") == "promover" and i) else cad[i].nombre       # un requisito para promover se mide sobre la rama de origen
        run = _run_workflow(r.repo, pp["workflow"], origen, tk) if tk else {"state": "none", "url": ""}
        lista.append({"workflow": pp["workflow"], "al": pp.get("al"), "required": bool(pp.get("requerido")), "branch": origen, "state": run["state"], "url": run["url"]})
        if gate is None and tk and i and pp.get("al") == "promover" and pp.get("requerido"):
            ok, motivo = _requisito(r.repo, pp["workflow"], origen, tk)
            if not ok:
                gate = {"workflow": pp["workflow"], "reason": motivo, "state": run["state"]}
    return {"pipelines": lista, **({"gate": gate} if gate else {})}


def correr_pipeline(d: Path, env: dict, semillas: Path, proyecto: str, cuerpo: dict, puede_prod: bool = True) -> dict:
    """Lanza a mano un workflow que ESTA en la configuracion del proyecto (nunca uno cualquiera): `{repo, workflow}`. El que corre sobre la rama de
    produccion (un despliegue) exige `puede_prod`: es una promocion por otra via."""
    p = proyectos.cargar_proyectos(semillas, d).get(proyecto)
    if p is None:
        raise Falta("Project not found.")
    r = p.repo_por(str(cuerpo.get("repo") or p.alias_principal))
    if r is None:
        raise Falta("Repository not found in this project.")
    wf = str(cuerpo.get("workflow") or "")
    cad = r.cadena
    for i, b in enumerate(cad):
        for pp in b.pipelines:
            if pp["workflow"] == wf:
                ref = pp.get("ref") or (cad[i - 1].nombre if (pp.get("al") == "promover" and i) else b.nombre)
                en_prod = len(cad) > 1 and (ref == cad[-1].nombre or (pp.get("al") == "merge" and i == len(cad) - 1))
                if en_prod and not puede_prod:
                    raise SinPermiso("This pipeline runs on production; it needs the same role as promoting (lead).")
                try:
                    entrega.lanzar_workflow(r.repo, wf, ref, pp.get("inputs"), _token_github(d, env, proyecto))
                except repos.ErrorGit as e:
                    raise ValueError(str(e)) from None
                for c in (_CACHE_WF, _CACHE_REQ):
                    c.pop((r.repo, wf, ref), None)
                log.info("workflow %s started on %s@%s", wf, r.repo, ref)
                return {"ok": True, "workflow": wf, "ref": ref}
    raise ValueError("That workflow is not in the project's configuration.")


def promover_proyecto(d: Path, env: dict, semillas: Path, proyecto: str, cuerpo: dict) -> dict:
    """Promueve una rama a la SIGUIENTE de la cadena (`to`; por defecto la segunda) en un repo del proyecto. Es la autorizacion de esa promocion:
    ocurre por esta llamada o, si la rama de destino tiene auto_merge, tras un merge automatico, nunca por otra via."""
    p = proyectos.cargar_proyectos(semillas, d).get(proyecto)
    if p is None:
        raise Falta("Project not found.")
    r = p.repo_por(str(cuerpo.get("repo") or p.alias_principal))
    if r is None:
        raise Falta("Repository not found in this project.")
    cad = r.cadena
    if len(cad) < 2:
        raise ValueError("This repository has a single branch: add another one to the flow first.")
    destino = str(cuerpo.get("to") or cad[1].nombre)
    i = next((k for k, b in enumerate(cad) if b.nombre == destino and k > 0), None)
    if i is None:
        raise ValueError(f"{destino} is not a branch you can promote to in this flow.")
    tk = _token_github(d, env, proyecto)
    for pp in cad[i].pipelines:                                      # los workflows requeridos para entrar a este ambiente deben haber pasado sobre el ULTIMO commit
        if pp.get("al") == "promover" and pp.get("requerido"):
            ok, motivo, _ = entrega.requisito_ok(r.repo, pp["workflow"], cad[i - 1].nombre, tk)
            if not ok:
                raise ValueError(f"Required pipeline: {motivo}. Run it from the Environments panel, then promote.")
    try:
        res = entrega.promover(r.repo, cad[i - 1].nombre, destino, tk)
    except repos.ErrorGit as e:
        raise ValueError(str(e)) from None
    _CACHE_AHEAD.pop((r.repo, cad[i - 1].nombre, destino), None)
    log.info("promoted %s %s -> %s", r.repo, cad[i - 1].nombre, destino)
    return {"ok": True, **res, "from": cad[i - 1].nombre, "to": destino}


def fijar_autopilot(d: Path, env: dict, semillas: Path, proyecto: str, rid: str, cuerpo: dict) -> dict:
    """Enciende o apaga el modo autonomo de una epica y fija su tope de gasto. Al encenderlo pide una corrida para que empiece en segundos."""
    if proyecto not in proyectos.cargar_proyectos(semillas, d):
        raise Falta("Project not found.")
    epica = next((r for r in solicitudes(d, env, semillas, proyecto)["requests"] if r["id"] == rid), None)
    if epica is None:
        raise Falta("Request not found.")
    if not epica["epic"] or not epica["content_id"]:
        raise ValueError("Autopilot works on an epic (an item with sub-tasks): pick an epic.")
    if not isinstance(cuerpo.get("active"), bool):
        raise ValueError("Say whether autopilot is on or off.")
    previo = autopilot.cargar(d).get(epica["content_id"], {})
    tope = cuerpo.get("cap_usd", previo.get("tope_usd", autopilot.TOPE_DEFECTO))
    autopilot.guardar(d, epica["content_id"], cuerpo["active"], tope, proyecto)
    despierta = False
    if cuerpo["active"]:
        try:
            despierta = bool(job_correr(d, semillas, "memo_agent"))
        except (ValueError, Falta, OSError):
            despierta = False
    log.info("autopilot %s on %s/%s", "on" if cuerpo["active"] else "off", proyecto, rid)
    nuevo = next(r for r in solicitudes(d, env, semillas, proyecto)["requests"] if r["id"] == rid)
    return {"ok": True, "autopilot": nuevo["autopilot"], "woken": despierta}


def _titulo_completo(pid: str, alias_repo: str | None, talla: str, titulo: str) -> str:
    """`[proyecto][repo] #talla titulo`: el formato con el que el agente enruta cada ticket."""
    return f"[{pid}]" + (f"[{alias_repo}]" if alias_repo else "") + (f" #{talla}" if talla else "") + " " + titulo


def _crear_en_github(d: Path, env: dict, semillas: Path, p, gh, titulo: str, texto: str, talla: str, cuerpo: dict) -> dict:
    from . import fuentes as F
    r = p.repo_por(str(cuerpo.get("repo") or p.alias_principal))
    if r is None:
        raise ValueError("Pick a repository of this project.")
    listo = bool(cuerpo.get("state") == "ready")
    estados = gh._lista_estados() if gh._meta else (gh._items() and gh._lista_estados())
    nombre_estado = gh.estados["listo"] if listo else next((e for e in estados if e.lower() == "backlog"), estados[0])
    padre = None
    if cuerpo.get("parent"):
        ep = next((x for x in solicitudes(d, env, semillas, p.id)["requests"] if x["id"] == cuerpo["parent"] and x["epic"]), None)
        if ep is None or not ep["content_id"]:
            raise ValueError("The parent must be an epic of this project.")
        padre = ep["content_id"]
    antes = _refs_despues(cuerpo.get("after"), gh, p, r.repo)
    if antes:
        texto = f"{texto}\n\n{dependencias.linea(antes, r.repo)}".strip()
    full = _titulo_completo(p.id, r.alias if r.alias != p.alias_principal else None, talla, titulo)
    try:
        nueva = gh.crear_ticket(r.repo, full, texto, nombre_estado, padre)
    except F.ErrorFuente as e:
        raise ValueError(str(e)) from None
    except httpx.HTTPError:
        raise ValueError("Could not reach GitHub.") from None
    try:
        despierta = bool(job_correr(d, semillas, "memo_agent")) if listo else (_pedir_sync(d) or False)
    except (ValueError, Falta, OSError):
        despierta = False
    log.info("ticket #%s created in %s (%s)", nueva["number"], p.id, nombre_estado)
    return {"ok": True, "id": nueva["id"], "number": nueva["number"], "url": nueva["url"], "woken": despierta, "after": [dependencias.corta(x) for x in antes]}


def _refs_despues(pedidos, gh, p, repo: str) -> list[str]:
    """`after`: los tickets que van antes, por numero (`12`, `#12`, `owner/repo#12`) o por id. Deben estar en el tablero y ser del proyecto."""
    from . import fuentes as F
    if not pedidos:
        return []
    if not isinstance(pedidos, list) or len(pedidos) > dependencias.MAX_REFS:
        raise ValueError(f"`after` must be a list of up to {dependencias.MAX_REFS} tickets.")
    try:
        items = {dependencias.clave(it.get("url")): gh._tid(it["key"]) for it in gh._items()}
    except (F.ErrorFuente, httpx.HTTPError):
        raise ValueError("Could not read the board to check the order.") from None
    suyos = {r.repo.lower() for r in p.repos}
    out: list[str] = []
    for x in pedidos:
        x = str(x).strip()
        n = x.lstrip("#")
        if n.isdigit():
            cands = [c for c in items if c.endswith(f"#{n}") and c.rsplit("#", 1)[0] in suyos]
            propio = f"{repo.lower()}#{n}"
            ref = propio if propio in cands else cands[0] if len(cands) == 1 else ""
            if len(cands) > 1 and not ref:
                raise ValueError(f"There is a #{n} in several repositories: write it as owner/repo#{n}.")
        else:
            ref = next((c for c, tid in items.items() if x in (tid, c) or x.lower() == c), "")
        if not ref or ref.rsplit("#", 1)[0] not in suyos:
            raise ValueError(f"Ticket {x[:80]} is not on the board of this project.")
        if ref not in out:
            out.append(ref)
    return out


def _sin_ciclo(f, tid: str, texto: str) -> None:
    """Al editar la descripcion: un ticket no puede terminar esperandose a si mismo."""
    ts = f.almacen.tareas()
    yo = dependencias.clave(ts[tid].get("url"))
    grafo = {dependencias.clave(t.get("url")): t.get("depende") or [] for t in ts.values()}
    grafo[yo] = dependencias.refs(texto, ts[tid].get("url"))
    vuelta = dependencias.ciclo(grafo, yo)
    if vuelta:
        raise ValueError("Circular order: " + " → ".join(dependencias.corta(r) for r in vuelta) + ". One of them must go first.")


def _fuente_de(d: Path, env: dict, semillas: Path, tid: str):
    from . import fuentes as F
    lista = F.cargar(_cfg_fuentes(d, env, semillas)).lista
    f = next((f for f in lista if getattr(f, "almacen", None) is not None and f.almacen.get(tid)), None)
    if f is None:
        raise Falta("Request not found.")
    return f


def _puede(f, metodo: str) -> None:
    if not hasattr(f, metodo):
        raise ValueError(f"{f.etiqueta or f.tipo} tickets cannot be created, edited or deleted from here: use GitHub Projects.")


def _escribe(fn, f):
    """Traduce los errores de la fuente a mensajes para la interfaz."""
    from . import fuentes as F
    try:
        return fn()
    except KeyError:
        raise Falta("Request not found.") from None
    except F.ErrorFuente as e:
        raise ValueError(str(e)) from None
    except httpx.HTTPError:
        raise ValueError(f"Could not reach {f.etiqueta or f.tipo}.") from None


def cuerpo_solicitud(d: Path, env: dict, semillas: Path, proyecto: str, tid: str) -> dict:
    """Lo que se edita de un ticket: titulo limpio, descripcion COMPLETA (leida ahora de la fuente) y talla."""
    ps = proyectos.cargar_proyectos(semillas, d)
    if proyecto not in ps:
        raise Falta("Project not found.")
    f = _fuente_de(d, env, semillas, tid)
    _puede(f, "cuerpo_ticket")
    vivo = _escribe(lambda: f.cuerpo_ticket(tid), f)
    sol = proyectos.resolver(vivo["title"], ps)
    return {"id": tid, "title": sol.titulo, "body": vivo["body"], "size": sol.talla if sol.origen_talla == "tarea" else "", "key": _etiqueta(f.almacen.get(tid).get("url") or "")}


def editar_solicitud(d: Path, env: dict, semillas: Path, proyecto: str, tid: str, cuerpo: dict) -> dict:
    """Cambia titulo, descripcion y talla de un ticket; el prefijo `[proyecto][repo]` se recompone aqui (no se puede romper desde la pantalla)."""
    ps = proyectos.cargar_proyectos(semillas, d)
    if proyecto not in ps:
        raise Falta("Project not found.")
    titulo = " ".join(str(cuerpo.get("title") or "").split())
    texto, talla = str(cuerpo.get("text") if cuerpo.get("text") is not None else "").strip(), str(cuerpo.get("size") or "").strip().lower()
    if not 3 <= len(titulo) <= 140:
        raise ValueError("The title must have between 3 and 140 characters.")
    if len(texto) > 6000:
        raise ValueError("The description must be at most 6000 characters.")
    if talla and talla not in ("xs", "s", "m", "l"):
        raise ValueError("The size must be one of: xs, s, m, l.")
    f = _fuente_de(d, env, semillas, tid)
    _puede(f, "editar_ticket")
    actual = _escribe(lambda: f.cuerpo_ticket(tid), f)
    sol = proyectos.resolver(actual["title"], ps)
    if sol.proyecto is None:
        raise ValueError("This ticket has no [project] tag, so it cannot be edited from here.")
    alias = (sol.vista.alias if sol.vista and sol.repo_explicito else None)
    nuevo = _titulo_completo(sol.proyecto.id, alias, talla, titulo)
    _sin_ciclo(f, tid, texto)
    _escribe(lambda: f.editar_ticket(tid, nuevo, texto), f)
    _pedir_sync(d)
    log.info("ticket %s edited", tid)
    return {"ok": True, "title": nuevo}


def _lapidas(d: Path) -> dict:
    try:
        x = json.loads((d / "eliminados.json").read_text(encoding="utf-8"))
        return x if isinstance(x, dict) else {}
    except (OSError, ValueError):
        return {}


def eliminar_solicitud(d: Path, env: dict, semillas: Path, proyecto: str, tid: str, cuerpo: dict) -> dict:
    """Borra el issue de GitHub PARA SIEMPRE. Exige escribir su numero (`#43`) como confirmacion; deja una lapida para que desaparezca de inmediato de la pantalla
    (el agente limpia su almacen y su hilo en la siguiente sincronizacion)."""
    if proyecto not in proyectos.cargar_proyectos(semillas, d):
        raise Falta("Project not found.")
    f = _fuente_de(d, env, semillas, tid)
    _puede(f, "eliminar_ticket")
    clave = _etiqueta(f.almacen.get(tid).get("url") or "")
    dado = str((cuerpo or {}).get("confirm") or "").strip().lstrip("#")
    if not clave or dado != clave.lstrip("#"):
        raise ValueError(f"Type the ticket number ({clave or '#number'}) to confirm. This cannot be undone.")
    _escribe(lambda: f.eliminar_ticket(tid), f)
    lap = {k: v for k, v in _lapidas(d).items() if time.time() - float(v or 0) < 30 * 86400}      # se podan las de hace mas de 30 dias
    lap[tid] = time.time()
    try:
        (d / "eliminados.json").write_text(json.dumps(lap), encoding="utf-8")
    except OSError:
        pass
    _pedir_sync(d)
    log.info("ticket %s deleted", tid)
    return {"ok": True}


def crear_solicitud(d: Path, env: dict, semillas: Path, proyecto: str, cuerpo: dict) -> dict:
    """Crea un thread nuevo del proyecto desde la interfaz: una tarea `[proyecto] #talla titulo` en la primera fuente que sabe crearlas (Google Tasks)
    y pide una corrida para que el agente la tome en segundos."""
    from . import fuentes as F
    p = proyectos.cargar_proyectos(semillas, d).get(proyecto)
    if p is None:
        raise Falta("Project not found.")
    titulo, texto, talla = (str(cuerpo.get(k) or "").strip() for k in ("title", "text", "size"))
    titulo = " ".join(titulo.split())
    if not 3 <= len(titulo) <= 140:
        raise ValueError("The title must have between 3 and 140 characters.")
    lista = F.cargar(_cfg_fuentes(d, env, semillas)).lista
    gh = next((f for f in lista if f.tipo == "github_projects"), None)
    if len(texto) > (6000 if gh else 1500):
        raise ValueError(f"The description must be at most {6000 if gh else 1500} characters.")
    if talla and talla not in ("xs", "s", "m", "l"):
        raise ValueError("The size must be one of: xs, s, m, l.")
    if gh is not None:                                                  # con GitHub Projects el ticket nace como issue del repo, en el tablero
        return _crear_en_github(d, env, semillas, p, gh, titulo, texto, talla, cuerpo)
    if cuerpo.get("after"):
        raise ValueError("The order between tickets needs a GitHub Projects board.")
    dueno = next((f for f in lista if f.tipo == "google_tasks"), None)
    if dueno is None:
        raise ValueError("Connect Google Tasks first: new threads are created there.")
    try:
        nueva = dueno.crear(f"[{proyecto}]" + (f" #{talla}" if talla else "") + " " + titulo, texto)
    except F.ErrorFuente as e:
        raise ValueError(str(e)) from None
    except httpx.HTTPError:
        raise ValueError(f"Could not reach {dueno.etiqueta or dueno.tipo}.") from None
    try:
        despierta = bool(job_correr(d, semillas, "memo_agent"))
    except (ValueError, Falta):
        despierta = False
    log.info("thread created in %s", proyecto)
    return {"ok": True, "id": nueva["id"], "woken": despierta}


def _mapa(d: Path, env: dict, semillas: Path, proyecto: str, accion: str | None, cuerpo: dict | None, quien: str) -> dict:
    """La pestaña Flows: ver el mapa del programa, pedir que se dibuje o se desmenuce un paso, corregirlo o pedir el cambio con un ticket (`mapa_api.py`)."""
    from . import fuentes as F, mapa_api
    p = proyectos.cargar_proyectos(semillas, d).get(proyecto)
    if p is None:
        raise Falta("Project not found.")
    work = Path(env.get("WORKDIR", "/work"))
    if accion is None:
        return mapa_api.vista(d, work, p)
    if accion in ("build", "expand"):
        try:
            titulos = [r["full_title"] for r in solicitudes(d, env, semillas, proyecto)["requests"]][:6]      # el idioma de los nombres sale de tus tickets
        except Exception:  # noqa: BLE001 - es solo una pista
            titulos = []
        return mapa_api.pedir(d, work, p, accion, str(cuerpo.get("step") or ""), titulos)
    if accion == "correct":
        return mapa_api.corregir(d, work, p, cuerpo, quien)
    if accion == "owner":
        return mapa_api.encargar(d, work, p, cuerpo)
    gh = any(f.tipo == "github_projects" for f in F.cargar(_cfg_fuentes(d, env, semillas)).lista)
    return crear_solicitud(d, env, semillas, proyecto, mapa_api.ticket(d, work, p, cuerpo, 6000 if gh else 1500))


def feedback_solicitud(d: Path, env: dict, semillas: Path, proyecto: str, tid: str, cuerpo: dict) -> dict:
    """Feedback (con adjuntos) sobre un ticket en cualquier estado: la propia fuente lo comenta, lo reabre si estaba cerrado y lo devuelve a Ready; el agente itera."""
    from . import adjuntos as AD, fuentes as F
    if proyecto not in proyectos.cargar_proyectos(semillas, d):
        raise Falta("Project not found.")
    texto = (cuerpo or {}).get("text", "")
    if not isinstance(texto, str):
        raise ValueError("The text must be text.")
    try:
        archivos = AD.validar((cuerpo or {}).get("attachments"))
    except AD.ErrorAdjunto as e:
        raise ValueError(str(e)) from None
    lista = F.cargar(_cfg_fuentes(d, env, semillas)).lista
    dueno = next((f for f in lista if getattr(f, "almacen", None) is not None and f.almacen.get(tid)), None)
    if dueno is None or not hasattr(dueno, "feedback"):
        raise Falta("Request not found.")
    try:
        res = dueno.feedback(tid, texto, archivos)
    except KeyError:
        raise Falta("Request not found.") from None
    except F.ErrorFuente as e:
        raise ValueError(str(e)) from None
    except httpx.HTTPError:
        raise ValueError(f"Could not reach {dueno.etiqueta or dueno.tipo}.") from None
    try:
        despierta = bool(job_correr(d, semillas, "memo_agent"))
    except (ValueError, Falta, OSError):
        despierta = False
    log.info("feedback on %s/%s (%d attachment(s))", proyecto, tid, len(archivos))
    return {**res, "woken": despierta}


def responder_solicitud(d: Path, env: dict, semillas: Path, proyecto: str, tid: str, cuerpo: dict) -> dict:
    """Contesta, valida o pide cambios desde la interfaz: lo escribe la propia fuente donde el agente ya lo lee, y se pide una corrida para que lo
    aplique en segundos (si solo hay que sincronizar, no gasta tokens)."""
    from . import fuentes as F
    accion, texto = str(cuerpo.get("action", "")), cuerpo.get("text", "")
    if accion not in ACCIONES:
        raise ValueError("The action must be one of: " + ", ".join(ACCIONES) + ".")
    if not isinstance(texto, str) or len(texto) > 1500:
        raise ValueError("The text must be at most 1500 characters.")
    cfg = _cfg_fuentes(d, env, semillas)
    lista = F.cargar(cfg).lista
    dueno = next((f for f in lista if getattr(f, "almacen", None) is not None and f.almacen.get(tid)), None) or next((f for f in lista if f.tipo == "memo"), None)
    if dueno is None:
        raise Falta("Request not found.")
    try:
        dueno.responder(tid, accion, texto)
    except KeyError:
        raise Falta("Request not found.") from None
    except F.ErrorFuente as e:
        raise ValueError(str(e)) from None
    except httpx.HTTPStatusError as e:
        try:
            detalle = str(e.response.json().get("detail", ""))[:200]
        except ValueError:
            detalle = ""
        raise ValueError(f"{dueno.etiqueta or dueno.tipo} answered {e.response.status_code}" + (f": {detalle}" if detalle else "")) from None
    except httpx.HTTPError:
        raise ValueError(f"Could not reach {dueno.etiqueta or dueno.tipo}.") from None
    try:
        if accion in ("validate", "close", "reopen"):               # validar/cerrar/reabrir solo hay que reconocerlo (sincronizar): no gasta una corrida del agente
            declaracion.pedir_sincronizacion(d)
            despierta = True
        else:                                                       # responder/aprobar/pedir cambios/enviar al agente: el agente tiene que trabajar
            despierta = bool(job_correr(d, semillas, "memo_agent"))
    except (ValueError, Falta, OSError):
        despierta = False
    log.info("reply %s on %s/%s", accion, proyecto, tid)
    return {"ok": True, "woken": despierta}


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

        def _cuerpo(self, opcional: bool = False, maximo: int = MAX_CUERPO) -> dict:
            if opcional and not int(self.headers.get("Content-Length", "0") or 0):
                return {}
            if "application/json" not in self.headers.get("Content-Type", ""):
                raise ValueError("Send the body as JSON.")
            try:
                n = int(self.headers.get("Content-Length", "0"))
            except ValueError:
                n = 0
            if not 0 < n <= maximo:
                raise ValueError(f"The body must be JSON of at most {maximo // 1024} KB.")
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

        def _permite(self, metodo: str, ruta: str) -> bool:
            """¿Quien hace esta peticion podria hacer esta otra? Sin modo equipo, siempre."""
            if not modo_equipo(d, env):
                return True
            eqs = {pid: list(p.equipos) for pid, p in proyectos.cargar_proyectos(semillas, d).items()}
            return permisos.permitido(equipos.cargar_equipos(d), self.quien, metodo, ruta, eqs, self.rol_fijo)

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
            self.rol_fijo = None
            if modo_equipo(d, env) and not (ruta == "/health" or ruta.startswith("/auth/") or (metodo == "GET" and ruta == "/me")):
                rol_fijo = self.rol_fijo = "dev" if self._token_servicio() else None       # el agente: rol `dev` en todo, nunca `lead`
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
            except SinPermiso as e:
                codigo, cuerpo = 403, {"detail": str(e)}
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
            if ruta == "/bugs/config" and metodo == "GET":
                c = config_bugs(d, env)
                return 200, {"repo": c["repo"], "connected": bool(c["token"]), "version": version(env)}
            if ruta == "/bugs/similar" and metodo == "POST":
                return 200, bugs_parecidos(d, env, self._cuerpo())
            if ruta == "/bugs/report" and metodo == "POST":
                return 200, bugs_enviar(d, env, self._cuerpo(maximo=MAX_CUERPO_BUGS), semillas)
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
            m = re.fullmatch(r"/projects/([a-z][a-z0-9_-]{0,40})/requests(?:/([A-Za-z0-9_-]{1,64})(/reply|/merge|/feedback|/delete)?)?", ruta)
            if m:
                if metodo == "GET" and not m.group(2):
                    return 200, solicitudes(d, env, semillas, m.group(1), parse_qs(urlsplit(self.path).query).get("sync", ["0"])[0] == "1")
                if metodo == "POST" and m.group(2) and m.group(3) == "/merge":
                    return 200, merge_solicitud(d, env, semillas, m.group(1), m.group(2), self._permite("POST", f"/projects/{m.group(1)}/promote"))
                if metodo == "POST" and not m.group(2):
                    return 200, crear_solicitud(d, env, semillas, m.group(1), self._cuerpo())
                if metodo == "GET" and m.group(2) and not m.group(3) and parse_qs(urlsplit(self.path).query).get("body", ["0"])[0] == "1":
                    return 200, cuerpo_solicitud(d, env, semillas, m.group(1), m.group(2))
                if metodo == "GET" and not m.group(3):
                    return 200, solicitud_detalle(d, env, semillas, m.group(1), m.group(2))
                if metodo == "PUT" and m.group(2) and not m.group(3):
                    return 200, editar_solicitud(d, env, semillas, m.group(1), m.group(2), self._cuerpo())
                if metodo == "POST" and m.group(3) == "/delete":
                    return 200, eliminar_solicitud(d, env, semillas, m.group(1), m.group(2), self._cuerpo())
                if metodo == "POST" and m.group(3) == "/feedback":
                    return 200, feedback_solicitud(d, env, semillas, m.group(1), m.group(2), self._cuerpo())
                if metodo == "POST" and m.group(3) == "/reply":
                    return 200, responder_solicitud(d, env, semillas, m.group(1), m.group(2), self._cuerpo())
            if ruta == "/environments" and metodo == "GET":
                return 200, lista_ambientes(d, semillas)
            m = re.fullmatch(r"/projects/([a-z][a-z0-9_-]{0,40})/(environments|promote)", ruta)
            if m and m.group(2) == "environments" and metodo == "GET":
                return 200, ambientes_proyecto(d, env, semillas, m.group(1))
            if m and m.group(2) == "promote" and metodo == "POST":
                return 200, promover_proyecto(d, env, semillas, m.group(1), self._cuerpo())
            m = re.fullmatch(r"/projects/([a-z][a-z0-9_-]{0,40})/epics/([A-Za-z0-9_-]{1,64})/autopilot", ruta)
            if m and metodo == "PUT":
                return 200, fijar_autopilot(d, env, semillas, m.group(1), m.group(2), self._cuerpo())
            m = re.fullmatch(r"/projects/([a-z][a-z0-9_-]{0,40})/config/(validate|template|propose)", ruta)
            if m and m.group(2) == "validate" and metodo == "POST":
                return 200, validar_config(d, env, semillas, m.group(1), self._cuerpo())
            if m and m.group(2) == "template" and metodo == "GET":
                return 200, plantilla_config(d, env, semillas, m.group(1))
            if m and m.group(2) == "propose" and metodo == "POST":
                return 200, proponer_config(d, env, semillas, m.group(1), self._cuerpo())
            m = re.fullmatch(r"/projects/([a-z][a-z0-9_-]{0,40})/flow(?:/(build|expand|correct|request|owner))?", ruta)
            if m and not m.group(2) and metodo == "GET":
                return 200, _mapa(d, env, semillas, m.group(1), None, None, "")
            if m and m.group(2) and metodo == "POST":
                return 200, _mapa(d, env, semillas, m.group(1), m.group(2), self._cuerpo(), self.quien or "")
            m = re.fullmatch(r"/projects/([a-z][a-z0-9_-]{0,40})/pipelines/run", ruta)
            if m and metodo == "POST":
                return 200, correr_pipeline(d, env, semillas, m.group(1), self._cuerpo(), self._permite("POST", f"/projects/{m.group(1)}/promote"))
            m = re.fullmatch(r"/projects/([a-z][a-z0-9_-]{0,40})/config(?:-(source))?", ruta)
            if m and not m.group(2) and metodo == "GET":
                q = parse_qs(urlsplit(self.path).query)
                return 200, config_proyecto(d, env, semillas, m.group(1), q.get("sync", ["0"])[0] == "1", q.get("text", ["0"])[0] == "1")
            if m and m.group(2) and metodo == "PUT":
                return 200, fijar_origen_config(d, env, semillas, m.group(1), self._cuerpo())
            m = re.fullmatch(r"/projects/([a-z][a-z0-9_-]{0,40})/events", ruta)
            if m and metodo == "GET":
                return 200, eventos_proyecto(d, env, semillas, m.group(1))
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
                mal = proyectos.choca_con_yaml(semillas, d, m.group(1), c, _workdir(env))
                if mal:                                                  # el YAML manda: esos campos se cambian editando el archivo
                    raise ValueError(f"Defined in the configuration file ({', '.join(mal)}). Edit the file instead (Environments → Edit config).")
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
            if ruta == "/agent/limits":
                if metodo == "GET":
                    return 200, limites_agente(d, env)
                if metodo == "PUT":
                    return 200, fijar_limites(d, env, semillas, self._cuerpo())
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
