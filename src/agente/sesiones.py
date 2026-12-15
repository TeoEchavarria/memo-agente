"""C5 · Sesiones del login de GitHub. Se guarda solo el hash del id de sesion y el login; nunca el token de GitHub.

`/ajustes/sesiones.json` = {sha256(id): {"login": ..., "expira": epoch}}. Caducan a las 8 h.
"""
from __future__ import annotations

import hashlib
import json
import os
import secrets
import threading
import time
from pathlib import Path

ARCHIVO = "sesiones.json"
COOKIE = "memo_sesion"
DURACION = 8 * 3600
_CANDADO = threading.Lock()


def _h(sid: str) -> str:
    return hashlib.sha256(sid.encode()).hexdigest()


def _leer(d: Path) -> dict:
    try:
        datos = json.loads((d / ARCHIVO).read_text(encoding="utf-8"))
        return datos if isinstance(datos, dict) else {}
    except (OSError, ValueError):
        return {}


def _escribir(d: Path, datos: dict) -> None:
    ruta = d / ARCHIVO
    tmp = ruta.with_suffix(".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(datos, f)
    os.replace(tmp, ruta)


def crear(d: Path, login: str, ahora: float | None = None) -> str:
    """Devuelve el id (va solo en la cookie). Limpia las caducadas."""
    ahora = time.time() if ahora is None else ahora
    sid = secrets.token_urlsafe(32)
    with _CANDADO:
        datos = {k: v for k, v in _leer(d).items() if isinstance(v, dict) and v.get("expira", 0) > ahora}
        datos[_h(sid)] = {"login": login.lower(), "expira": ahora + DURACION}
        _escribir(d, datos)
    return sid


def leer(d: Path, sid: str | None, ahora: float | None = None) -> str | None:
    """Login de la sesion, o None si no existe o caduco."""
    if not sid:
        return None
    ahora = time.time() if ahora is None else ahora
    s = _leer(d).get(_h(sid))
    return s["login"] if isinstance(s, dict) and s.get("expira", 0) > ahora and s.get("login") else None


def borrar(d: Path, sid: str | None) -> None:
    if not sid:
        return
    with _CANDADO:
        datos = _leer(d)
        if datos.pop(_h(sid), None) is not None:
            _escribir(d, datos)


def de_cookie(cabecera: str | None) -> str | None:
    for parte in (cabecera or "").split(";"):
        k, _, v = parte.strip().partition("=")
        if k == COOKIE and v:
            return v
    return None
