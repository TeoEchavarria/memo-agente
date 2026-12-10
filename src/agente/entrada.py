"""Punto de entrada del job de Google Tasks, para el script `/Workspace/memo-agente/system/process_google_tasks.py`.

El script del workspace solo llama a `procesar_google_tasks()`: asi el job esta ligado a un archivo visible y editable,
igual que cualquier otro, y el trigger (horarios de Memo o `schedule`) queda aparte."""
from __future__ import annotations

import json
import os
import sys

MARCA = "##RESULT "


def procesar_google_tasks() -> int:
    from . import corrida, secretos
    from .api import MemoAPI
    from .config import Config, Politica

    secretos.aplicar(os.environ, secretos.directorio())
    cfg = Config.desde_entorno()
    pol = Politica.cargar(cfg)
    api = MemoAPI(cfg.memo_url, cfg.memo_token)
    r = corrida.correr(cfg, api, pol, os.environ.get("AGENTE_DISPARADOR", "manual"))
    print(MARCA + json.dumps({k: r.get(k) for k in ("estado", "tareas", "errores", "usd", "tokens", "motivo")}, ensure_ascii=False))
    return 0 if r.get("estado") in ("ok", "recortada", "omitida") else 1


def leer_resultado(salida: str) -> dict | None:
    """El ultimo `##RESULT {json}` de la salida de un script, o None."""
    for linea in reversed((salida or "").splitlines()):
        if linea.startswith(MARCA):
            try:
                d = json.loads(linea[len(MARCA):])
                return d if isinstance(d, dict) else None
            except ValueError:
                return None
    return None


if __name__ == "__main__":
    sys.exit(procesar_google_tasks())
