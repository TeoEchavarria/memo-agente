"""Credenciales que el usuario configura desde la interfaz (Catalog > Connections).

Se guardan en el volumen editable `/ajustes`: `conexiones.json` (modo 0600). El servicio
`ajustes` escribe; el agente solo lee y vuelca los valores a su entorno. Ningun valor se devuelve ni se registra."""
from __future__ import annotations

import json
import os
import re
from pathlib import Path
from urllib.parse import urlsplit

ARCHIVO = "conexiones.json"
IDS = ("memo", "github", "claude", "google", "ghprojects", "azure")

# (conexion, campo) -> variable de entorno del agente
ENTORNO = {
    ("memo", "url"): "MEMO_URL",
    ("memo", "token"): "MEMO_TOKEN",
    ("github", "token"): "GITHUB_TOKEN",
    ("claude", "token"): "CLAUDE_CODE_OAUTH_TOKEN",
    ("google", "client_id"): "GOOGLE_CLIENT_ID",
    ("google", "client_secret"): "GOOGLE_CLIENT_SECRET",
    ("google", "refresh_token"): "GOOGLE_REFRESH_TOKEN",
    ("ghprojects", "token"): "GITHUB_PROJECTS_TOKEN",
    ("azure", "token"): "AZURE_DEVOPS_TOKEN",
}
# Lo que NO debe verse desde `claude -p` ni desde los comandos de validacion (un texto malicioso en una tarea podria pedir `printenv`).
# El agente solo necesita su propia sesion de Claude y el token de GitHub de SU proyecto.
PRIVADAS = tuple(sorted({v for v in ENTORNO.values() if v not in ("GITHUB_TOKEN", "CLAUDE_CODE_OAUTH_TOKEN")}))
# valores de ejemplo de ejemplo.env: cuentan como "no puesto"
_EJEMPLOS = ("tu-api.example.com", "pega-aqui")
_TOKEN = re.compile(r"[\x21-\x7e]{8,4096}")


def directorio(env: dict | None = None) -> Path:
    return Path((os.environ if env is None else env).get("AJUSTES_DIR", "/ajustes"))


def es_ejemplo(valor: str) -> bool:
    return any(e in valor for e in _EJEMPLOS)


def leer(d: Path) -> dict:
    try:
        datos = json.loads((d / ARCHIVO).read_text(encoding="utf-8"))
        return datos if isinstance(datos, dict) else {}
    except (OSError, ValueError):
        return {}


def marca(d: Path) -> float:
    """Cambia cuando se guarda o se borra cualquier credencial."""
    try:
        return (d / ARCHIVO).stat().st_mtime
    except OSError:
        return 0.0


def _escribir(ruta: Path, texto: str) -> None:
    ruta.parent.mkdir(parents=True, exist_ok=True)
    tmp = ruta.with_name(ruta.name + ".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(texto)
    os.replace(tmp, ruta)
    os.chmod(ruta, 0o600)


def _token(v) -> str:
    v = (v or "").strip() if isinstance(v, str) else ""
    if not _TOKEN.fullmatch(v):
        raise ValueError("The token must be 8 to 4096 characters with no spaces.")
    return v


def validar(id_: str, datos: dict, actual: dict | None = None) -> dict:
    """Devuelve lo que se guarda para `id_`. Lanza ValueError con un mensaje legible para la interfaz."""
    if id_ not in IDS:
        raise ValueError("Unknown connection.")
    if not isinstance(datos, dict):
        raise ValueError("Invalid request body.")
    if id_ == "memo":
        url = str(datos.get("url", "")).strip().rstrip("/")
        p = urlsplit(url)
        if p.scheme not in ("http", "https") or not p.hostname or len(url) > 500:
            raise ValueError("The URL must start with http:// or https://.")
        if p.username or p.password or p.query or p.fragment:
            raise ValueError("The URL must not include a user, query string or fragment.")
        out = {"url": url}
        nuevo = datos.get("token")
        if isinstance(nuevo, str) and nuevo.strip():
            out["token"] = _token(nuevo)
        elif (actual or {}).get("token"):
            out["token"] = actual["token"]                     # vacio al editar = conservar
        return out
    if id_ in ("github", "claude", "ghprojects", "azure"):
        return {"token": _token(datos.get("token"))}
    if id_ == "google":                                         # el ID y el secreto del cliente OAuth; el refresh_token lo pone el login
        out = {"client_id": _token(datos.get("client_id")), "client_secret": _token(datos.get("client_secret"))}
        for k in ("refresh_token", "email"):
            if (actual or {}).get(k):
                out[k] = actual[k]                              # editar el cliente no desconecta la cuenta
        return out


def guardar(d: Path, id_: str, datos: dict) -> None:
    todo = leer(d)
    valor = validar(id_, datos, todo.get(id_))
    todo[id_] = valor
    _escribir(d / ARCHIVO, json.dumps(todo))


def guardar_login_google(d: Path, refresh_token: str, email: str = "") -> None:
    """Lo escribe el servidor de ajustes al terminar el login de Google; nunca se devuelve por la API."""
    todo = leer(d)
    g = dict(todo.get("google") or {})
    if not (g.get("client_id") and g.get("client_secret")):
        raise ValueError("Save the Google client ID and secret first.")
    g["refresh_token"] = _token(refresh_token)
    if email:
        g["email"] = email[:200]
    todo["google"] = g
    _escribir(d / ARCHIVO, json.dumps(todo))


def borrar(d: Path, id_: str) -> None:
    if id_ not in IDS:
        raise ValueError("Unknown connection.")
    todo = leer(d)
    if todo.pop(id_, None) is not None:
        _escribir(d / ARCHIVO, json.dumps(todo))


def aplicar(env: dict, d: Path) -> dict:
    """Vuelca lo guardado en `env` (gana sobre .env) y quita los valores de ejemplo. Devuelve `env`."""
    for (cid, campo), var in ENTORNO.items():
        if es_ejemplo(env.get(var, "")):
            env.pop(var, None)
    guardado = leer(d)
    for (cid, campo), var in ENTORNO.items():
        v = (guardado.get(cid) or {}).get(campo)
        if isinstance(v, str) and v:
            env[var] = v
    return env


# ------------------------------------------------------------------ token de GitHub por proyecto
_PID = re.compile(r"[a-z][a-z0-9_-]{0,40}")


def token_proyecto(d: Path, pid: str) -> str:
    """Token propio del proyecto; si no tiene, vacio (el llamador cae al `GITHUB_TOKEN` global)."""
    v = (leer(d).get("proyectos") or {}).get(pid) or {}
    t = v.get("token") if isinstance(v, dict) else ""
    return t if isinstance(t, str) else ""


def guardar_token_proyecto(d: Path, pid: str, token) -> None:
    if not _PID.fullmatch(pid):
        raise ValueError("Unknown project.")
    todo = leer(d)
    todo.setdefault("proyectos", {})[pid] = {"token": _token(token)}
    _escribir(d / ARCHIVO, json.dumps(todo))


def borrar_token_proyecto(d: Path, pid: str) -> None:
    todo = leer(d)
    if (todo.get("proyectos") or {}).pop(pid, None) is not None:
        _escribir(d / ARCHIVO, json.dumps(todo))
