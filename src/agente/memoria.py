"""Memoria compartida: Memo es la copia buena; cada equipo la baja a archivos antes de una
corrida y sube los cambios al terminar. Las versiones evitan que un equipo pise al otro."""
from __future__ import annotations

import hashlib
import json
import logging
import time
from pathlib import Path

import httpx

from .api import MemoAPI

log = logging.getLogger("agente.memoria")
MANIFIESTO = ".manifiesto.json"


def _sha(texto: str) -> str:
    return hashlib.sha256(texto.encode("utf-8")).hexdigest()


def bajar(api: MemoAPI, destino: Path) -> int:
    """Reemplaza el contenido local por el de Memo. Devuelve cuantos archivos bajo."""
    destino.mkdir(parents=True, exist_ok=True)
    remotos = api.memoria()
    manifiesto: dict[str, dict] = {}
    for m in remotos:
        p = destino / m["ruta"]
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(m["contenido"], encoding="utf-8")
        manifiesto[m["ruta"]] = {"version": m["version"], "sha": _sha(m["contenido"])}
    # lo que ya no existe en Memo se quita localmente (Memo manda)
    for p in destino.rglob("*"):
        if p.is_file() and p.name != MANIFIESTO and str(p.relative_to(destino)) not in manifiesto:
            p.unlink()
    (destino / MANIFIESTO).write_text(json.dumps(manifiesto), encoding="utf-8")
    return len(remotos)


def subir(api: MemoAPI, origen: Path) -> dict:
    """Sube archivos nuevos o cambiados. Ante un conflicto de version guarda lo local como
    `<nombre>.conflicto-<ts>.md` (nada se pierde). Nunca borra en Memo: eso se hace desde la pantalla."""
    mpath = origen / MANIFIESTO
    manifiesto = json.loads(mpath.read_text(encoding="utf-8")) if mpath.exists() else {}
    rep = {"subidos": [], "conflictos": []}
    for p in sorted(origen.rglob("*")):
        if not p.is_file() or p.name == MANIFIESTO or p.suffix not in (".md", ".txt", ".json"):
            continue
        ruta = str(p.relative_to(origen))
        contenido = p.read_text(encoding="utf-8", errors="replace")
        previo = manifiesto.get(ruta)
        if previo and previo["sha"] == _sha(contenido):
            continue
        try:
            r = api.memoria_guardar(ruta, contenido, previo["version"] if previo else None)
            manifiesto[ruta] = {"version": r["version"], "sha": _sha(contenido)}
            rep["subidos"].append(ruta)
        except httpx.HTTPStatusError as e:
            if e.response.status_code != 409:
                log.warning("no pude subir %s: %s", ruta, e)
                continue
            alt = f"{p.stem}.conflicto-{int(time.time())}{p.suffix}"
            try:
                api.memoria_guardar(alt, contenido, None)
                rep["conflictos"].append(alt)
                log.warning("conflicto en %s: lo local quedo como %s", ruta, alt)
            except httpx.HTTPStatusError as e2:
                log.warning("tampoco pude guardar %s: %s", alt, e2)
    mpath.write_text(json.dumps(manifiesto), encoding="utf-8")
    return rep
