"""D3 · Tickets activos: avance por sub-tickets, responsables e iteracion. Funcion pura (sin red): recibe filas de `FuenteTablero.filas_avance()`."""
from __future__ import annotations

from datetime import date, timedelta

ACTIVOS = ("listo", "en_curso", "pregunta", "revision")      # Ready, In progress, Needs info, In review
SIN_ITERACION = "No iteration"


def _clave_iter(it: dict | None, hoy: date) -> tuple:
    """Orden: la actual primero, luego las siguientes (por inicio), luego las pasadas y las sin fecha, y «No iteration» al final."""
    if not it:
        return (4, "", "")
    try:
        ini = date.fromisoformat(str(it.get("inicio")))
    except ValueError:
        return (3, "", it.get("titulo") or "")
    fin = ini + timedelta(days=int(it.get("dias") or 0))
    grupo = 0 if ini <= hoy < fin else 1 if ini > hoy else 2
    return (grupo, ini.isoformat() if grupo != 2 else (date.max - (ini - date.min)).isoformat(), it.get("titulo") or "")


def activos(filas: list[dict], hoy: date | None = None) -> list[dict]:
    """Agrupa por iteracion los tickets activos y las epicas que tengan alguno.
    Epica = item con sub-tickets (`hijos` del tablero o hijos presentes en `filas`): progress = hechos / total.
    Ticket sin hijos: su estado nativo, sin porcentaje inventado."""
    hoy = hoy or date.today()
    por_ref = {}
    for f in filas:
        por_ref[f["id"]] = f
        if f.get("contenido"):
            por_ref[f["contenido"]] = f
    hijos: dict[str, list[dict]] = {}
    for f in filas:
        p = por_ref.get(f.get("padre")) if f.get("padre") else None
        if p is not None and p is not f:
            hijos.setdefault(p["id"], []).append(f)
    usados, items = set(), []
    for f in filas:
        if f.get("padre") in por_ref:                       # va dentro de su epica
            continue
        hs = hijos.get(f["id"], [])
        total = int(f.get("hijos") or 0) or len(hs)
        activo = f.get("clave") in ACTIVOS or any(h.get("clave") in ACTIVOS for h in hs)
        if not activo or f["id"] in usados:
            continue
        usados.add(f["id"])
        base = {"id": f["id"], "title": f.get("titulo", ""), "url": f.get("url"), "state": f.get("estado_tablero"), "state_key": f.get("clave"),
                "autopilot": f.get("estado"), "owner": f.get("owner")}
        if total:
            hechos = int(f.get("hijos_hechos") or 0) if f.get("hijos") else sum(1 for h in hs if h.get("clave") == "hecho")
            owners = sorted({h["owner"] for h in hs if h.get("owner")})
            items.append({**base, "kind": "epic", "done": hechos, "total": total, "progress": round(hechos / total, 4), "owners": owners,
                          "spent": int(f.get("spent") or 0) + sum(int(h.get("spent") or 0) for h in hs),
                          "iteracion": f.get("iteracion") or next((h["iteracion"] for h in hs if h.get("iteracion")), None),
                          "children": [{"id": h["id"], "title": h.get("titulo", ""), "state": h.get("estado_tablero"), "state_key": h.get("clave"),
                                        "owner": h.get("owner"), "url": h.get("url")} for h in hs]})
        else:
            items.append({**base, "kind": "ticket", "owners": [f["owner"]] if f.get("owner") else [], "iteracion": f.get("iteracion")})
    grupos: dict[tuple, dict] = {}
    for it in items:
        k = _clave_iter(it["iteracion"], hoy)
        g = grupos.setdefault(k, {"iteration": (it["iteracion"] or {}).get("titulo") or SIN_ITERACION, "start": (it["iteracion"] or {}).get("inicio"),
                                  "days": (it["iteracion"] or {}).get("dias"), "current": k[0] == 0, "items": []})
        g["items"].append({k2: v for k2, v in it.items() if k2 != "iteracion"})
    return [grupos[k] for k in sorted(grupos)]
