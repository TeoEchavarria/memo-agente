"""Modo autonomo por epica: el agente recorre las tareas de una epica una tras otra (entrega -> valida -> mergea a la rama de entrada -> siguiente)
hasta terminar, pararse o llegar al tope de gasto. Apagado por defecto: lo enciendes tu en la epica.

Solo las tareas que YA existen en la epica (lo extra que descubra lo deja como comentario, no crea issues). Funciones puras: el estado de una epica se DERIVA
de sus tareas y del gasto anotado, no se guarda aparte (asi no hay un segundo estado que pueda quedar desincronizado).

Config: `/ajustes/autopilot.json` -> {<id de contenido de la epica>: {"activo": bool, "tope_usd": float, "proyecto": str}}."""
from __future__ import annotations

import json
import re
from pathlib import Path

ARCHIVO = "autopilot.json"
TOPE_DEFECTO = 5.0
TOPE_MAXIMO = 100.0
MAX_ENCADENADAS = 20                      # corridas seguidas como mucho por tanda: ademas de los topes globales y el de la epica
CERRADAS = ("hecha", "ya_esta")
EN_MARCHA = ("nueva", "respondida", "aprobada", "rechazada")     # el agente tiene algo que hacer en ella
ESPERANDO = ("espera_usuario", "necesita_ok")                    # el agente pregunto: la epica se pausa hasta que respondas


def cargar(ajustes_dir: Path) -> dict[str, dict]:
    try:
        datos = json.loads((Path(ajustes_dir) / ARCHIVO).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    out = {}
    for k, v in (datos.items() if isinstance(datos, dict) else []):
        if isinstance(v, dict) and isinstance(k, str) and k:
            try:
                tope = float(v.get("tope_usd", TOPE_DEFECTO))
            except (TypeError, ValueError):
                tope = TOPE_DEFECTO
            out[k] = {"activo": bool(v.get("activo", False)), "tope_usd": min(max(tope, 0.0), TOPE_MAXIMO), "proyecto": str(v.get("proyecto") or "")}
    return out


def guardar(ajustes_dir: Path, epica: str, activo: bool, tope_usd: float, proyecto: str = "") -> dict:
    """Enciende/apaga una epica y fija su tope. Lanza ValueError si el tope no es razonable."""
    try:
        tope = float(tope_usd)
    except (TypeError, ValueError):
        raise ValueError("The cap must be a number of US dollars.") from None
    if not 0 < tope <= TOPE_MAXIMO:
        raise ValueError(f"The cap must be more than 0 and at most {TOPE_MAXIMO:.0f} US dollars.")
    d = Path(ajustes_dir)
    todos = cargar(d)
    todos[epica] = {"activo": bool(activo), "tope_usd": round(tope, 2), "proyecto": proyecto}
    d.mkdir(parents=True, exist_ok=True)
    tmp = d / (ARCHIVO + ".tmp")
    tmp.write_text(json.dumps(todos), encoding="utf-8")
    tmp.replace(d / ARCHIVO)
    return todos[epica]


def numero(url: str | None) -> int:
    """Numero del issue (`.../issues/12` -> 12): el orden en que se recorren las tareas. Sin numero van al final."""
    m = re.search(r"/(?:issues|pull)/(\d+)", str(url or ""))
    return int(m.group(1)) if m else 10 ** 9


def estado_epica(hijas: list[dict], conf: dict | None, max_fallos: int = 2) -> dict:
    """Estado de una epica a partir de sus tareas. Cada hija: {id, estado, awaiting, fallos, gasto, num, fuera}
    (`estado` es el del almacen: nueva, fuera, hecha...; `awaiting` = 'validacion' si espera tu validacion; `fuera` = no la ha tomado el agente).
    Devuelve {active, cap, spent, status, reason, libre, siguiente}:
      status: idle (apagada) | running | paused | capped | done ; `libre` = se puede soltar la siguiente tarea ahora; `siguiente` = su id."""
    conf = conf or {}
    cap = float(conf.get("tope_usd", TOPE_DEFECTO))
    gastado = round(sum(float(h.get("gasto") or 0) for h in hijas), 4)
    base = {"active": bool(conf.get("activo")), "cap": cap, "spent": gastado, "status": "idle", "reason": "", "libre": False, "siguiente": None}
    pendientes = sorted((h for h in hijas if h.get("fuera")), key=lambda h: (bool(h.get("despues")), h.get("num", 10 ** 9), str(h.get("id"))))      # `despues`: depende de otra que falta
    if not base["active"]:
        return base
    if hijas and all(h.get("estado") in CERRADAS for h in hijas):
        return {**base, "status": "done", "reason": "All the tasks are done."}
    if gastado >= cap:
        return {**base, "status": "capped", "reason": f"Reached the cap (US${gastado:.2f} of US${cap:.2f}). Raise it or turn autopilot off."}
    bloqueo = next((h for h in hijas if h.get("estado") in ESPERANDO), None)
    if bloqueo:
        return {**base, "status": "paused", "reason": "A task is waiting for your answer."}
    sin_validar = next((h for h in hijas if h.get("awaiting") == "validacion"), None)
    if sin_validar:
        return {**base, "status": "paused", "reason": "A delivery is waiting for you to validate it (turn on auto-validate to skip this)."}
    if any(int(h.get("fallos") or 0) >= max_fallos for h in hijas):
        return {**base, "status": "paused", "reason": "A task failed more than once: check it before continuing."}
    if any(h.get("estado") in EN_MARCHA for h in hijas):
        return {**base, "status": "running", "reason": "The agent is working on a task."}
    if pendientes:
        return {**base, "status": "running", "reason": "Next task is about to start.", "libre": True, "siguiente": pendientes[0]["id"]}
    return {**base, "status": "done", "reason": "No tasks left to start."}
