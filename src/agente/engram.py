"""Memoria por proyecto con Engram (https://github.com/Gentleman-Programming/engram: binario Go, SQLite FTS5, servidor MCP).

Cada proyecto con `memoria: true` tiene su base en `<workdir>/engram/<proyecto>/`. Los agentes SOLO leen (buscar y
contexto); escribe un agente de memoria, al cerrar una solicitud con exito, para no contaminar la memoria con ideas a medias.
Si el binario `engram` no esta instalado, el flujo sigue sin memoria (se avisa, no se rompe)."""
from __future__ import annotations

import json
import os
import shutil
from pathlib import Path

LECTURA = ("mem_search", "mem_context", "mem_timeline", "mem_get_observation", "mem_current_project")
ESCRITURA = ("mem_save", "mem_update", "mem_search", "mem_context")
BINARIO = "engram"


def disponible() -> bool:
    return shutil.which(BINARIO) is not None


def _declaracion(datos: Path) -> dict:
    return {"command": BINARIO, "args": ["mcp"], "env": {"ENGRAM_DATA_DIR": str(datos)}}


def mcp_proyecto(engram_dir: Path, proyecto: str, destino: Path, escritura: bool = False) -> tuple[Path, dict] | None:
    """(mcp.json solo con engram, {servidor: herramientas permitidas}) o None si no esta instalado.
    Se escribe con modo 0600 en `destino` (carpeta de la solicitud)."""
    if not disponible():
        return None
    datos = engram_dir / proyecto
    datos.mkdir(parents=True, exist_ok=True)
    destino.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(destino, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(json.dumps({"mcpServers": {"engram": _declaracion(datos)}}))
    return destino, {"engram": ESCRITURA if escritura else LECTURA}


NOTA_LECTURA = ("MEMORY: you have read-only project memory (engram). Before you start, call mem_search / mem_context for "
                "anything related to this request, and use what you find. Do not try to save to it: a memory agent does that at the end.")
