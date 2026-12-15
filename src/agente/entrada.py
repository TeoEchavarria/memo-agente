"""Punto de entrada del job de Google Tasks, para el script `/Workspace/memo-agente/system/process_google_tasks.py`.

El script del workspace solo llama a `procesar_google_tasks()`: asi el job esta ligado a un archivo visible y editable,
igual que cualquier otro, y el trigger (horarios de Memo o `schedule`) queda aparte."""
from __future__ import annotations

import json
import os
import sys

MARCA = "##RESULT "


def correr_fuentes(cfg, fuentes, pol, disparador: str) -> dict:
    """Una corrida por cada fuente de tareas conectada (Google Tasks, GitHub Projects, Azure DevOps, Memo) y un resumen conjunto."""
    from . import corrida
    if not fuentes.lista:
        return {"estado": "omitida", "motivo": "no task source is connected (Connections > Task sources)", "tareas": [], "errores": [], "usd": 0.0, "tokens": 0}
    total = {"estado": "ok", "tareas": [], "errores": [], "usd": 0.0, "tokens": 0, "motivo": None}
    estados = []
    for f in fuentes.lista:
        try:
            r = corrida.correr(cfg, f, pol, disparador)
        except Exception as e:  # noqa: BLE001 - una fuente caida no detiene a las demas
            r = {"estado": "error", "errores": [f"{f.id}: {e}"[:200]]}
        estados.append(r.get("estado"))
        total["tareas"] += r.get("tareas") or []
        total["errores"] += r.get("errores") or []
        total["usd"] += float(r.get("usd") or 0)
        total["tokens"] += int(r.get("tokens") or 0)
        total["motivo"] = total["motivo"] or r.get("motivo")
    if str(total["motivo"] or "").startswith("Paused · plan limit"):    # E4: toda la cola espera al reinicio y se reintenta sola
        estados.append("omitida")
        total["estado"] = "omitida"
        total["usd"] = round(total["usd"], 4)
        return total
    total["estado"] = "error" if "error" in estados else "recortada" if "recortada" in estados else "omitida" if all(e == "omitida" for e in estados) else "ok"
    total["usd"] = round(total["usd"], 4)
    return total


def procesar_google_tasks() -> int:
    from . import fuentes, secretos
    from .config import Config, Politica

    secretos.aplicar(os.environ, secretos.directorio())
    cfg = Config.desde_entorno()
    pol = Politica.cargar(cfg)
    r = correr_fuentes(cfg, fuentes.cargar(cfg), pol, os.environ.get("AGENTE_DISPARADOR", "manual"))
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
