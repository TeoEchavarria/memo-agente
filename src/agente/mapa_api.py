"""Lo que la interfaz ve y pide de la pestaña **Flows** (rutas `/projects/<p>/flow*` de `ajustes.py`). Este servicio solo escribe en /ajustes: las correcciones y los
pedidos; el mapa en si lo escribe el agente (`cartografo.py`)."""
from __future__ import annotations

import time
from datetime import datetime, timezone
from pathlib import Path

from . import cartografo, declaracion, equipos, mapa as M
from .fuentes.local import Local, ahora, escribir_json, leer_json

MAX_LOTES = 60
CORTADO = 20 * 60                    # un dibujo que lleva mas que esto "en curso" se corto (reinicio)
MOTIVOS = {"el agente esta pausado": "The agent is paused.", "limite del plan de Claude alcanzado": "Your Claude plan limit was reached.",
           "tope de tokens por hora alcanzado": "The hourly token limit was reached.", "tope de tokens por dia alcanzado": "The daily token limit was reached."}


def _pedidos(d: Path, work: Path, proyecto: str) -> dict | None:
    """El pedido de dibujo mas reciente que el agente aun no tomo."""
    atendidos = set(leer_json(work / "jobs-estado.json", {}).get("atendidos", []))
    for pid, ped in declaracion.pedidos(d):
        if ped.get("flow") and ped.get("project") == proyecto and pid not in atendidos:
            return {"id": pid, "kind": ped["flow"], "step": ped.get("step", ""), "state": "queued", "start": ped.get("at", ""), "error": ""}
    return None


def _trabajo(d: Path, work: Path, proyecto: str, guardado: dict | None) -> dict | None:
    cola = _pedidos(d, work, proyecto)
    if cola and cola["id"] != (guardado or {}).get("id"):
        return cola
    if guardado and guardado.get("state") == "running":
        try:
            t = datetime.fromisoformat(guardado["start"]).replace(tzinfo=timezone.utc).timestamp()
        except (KeyError, ValueError):
            t = 0
        if time.time() - t > CORTADO:
            return {**guardado, "state": "error", "error": "The agent stopped while drawing. Try again."}
    return guardado


def _bloqueo(d: Path, work: Path) -> dict | None:
    c = Local(work, d).config()
    return None if c["permitido"] else {"reason": MOTIVOS.get(c["motivo"], "The agent cannot run right now."), "until": c["reanuda"]}


def _base(d: Path, work: Path, proyecto: str) -> tuple[dict, dict]:
    """(lo que guardo el agente, el mapa con las correcciones encima)"""
    g = cartografo.leer(work, proyecto)
    return g, cartografo.corregido(g, cartografo.correcciones(d, proyecto))


def _dibujo(g: dict, m: dict) -> dict:
    """El mapa corregido con los cambios de los PR abiertos marcados encima (`change`)."""
    for it in reversed(g["runs"]):
        if it.get("state") in ("open", "local"):
            m = M.aplicar(m, it.get("ops", []), estricto=False, marcar=True)
    return m


def personas(d: Path, p) -> list[dict]:
    """Quien puede encargarse de un paso: los miembros de los equipos del proyecto (sin `viewer`). Sin equipos, nadie."""
    eq = equipos.cargar_equipos(d)
    out: dict[str, str] = {}
    for e in p.equipos:
        for x in equipos.miembros(eq, e):
            if x.rol != "viewer":
                out.setdefault(x.login, eq.personas[x.login].nombre if x.login in eq.personas else x.login)
    return [{"login": l, "name": n} for l, n in out.items()]


def encargados(d: Path, p, m: dict) -> dict[str, str]:
    """{paso: login}. Se guarda junto a las correcciones, asi que redibujar el mapa no lo borra. Un paso interno sin persona propia hereda la de su paso general;
    quien ya no esta en el equipo se ignora."""
    propios, gente = leer_json(cartografo.ruta_correcciones(d, p.id), {}).get("owners", {}), {x["login"] for x in personas(d, p)}
    out = {}
    for padre, g in M.grafos(m):
        for s in g["steps"]:
            quien = propios.get(s["id"])
            quien = quien if quien in gente else propios.get(padre)
            if quien in gente:
                out[s["id"]] = quien
    return out


def encargar(d: Path, work: Path, p, cuerpo: dict) -> dict:
    """Pone o quita (`owner` vacio) la persona encargada de un paso."""
    paso, quien = str(cuerpo.get("step") or ""), str(cuerpo.get("owner") or "").strip().lower()
    g, m = _base(d, work, p.id)
    if M.buscar(_dibujo(g, m), paso) is None:
        raise ValueError("Pick a step of the map.")
    if quien and quien not in {x["login"] for x in personas(d, p)}:
        raise ValueError("Pick someone from this project's team.")
    ruta = cartografo.ruta_correcciones(d, p.id)
    c = leer_json(ruta, {})
    owners = {**c.get("owners", {}), paso: quien}
    escribir_json(ruta, {**c, "owners": {k: v for k, v in owners.items() if v}})
    return {"ok": True}


def pasos_por_persona(d: Path, work: Path, ps) -> dict[str, list[dict]]:
    """Para la pagina Team: de que pasos se encarga cada persona. Solo los generales y los internos con persona distinta a la de su paso general."""
    out: dict[str, list[dict]] = {}
    for p in ps:
        m = _dibujo(*_base(d, work, p.id))
        quien, areas = encargados(d, p, m), {a["id"]: a["name"] for a in m.get("areas", [])}
        for padre, g in M.grafos(m):
            for s in g["steps"]:
                if s["id"] in quien and quien.get(padre) != quien[s["id"]]:
                    area = areas.get((M.buscar(m, padre)[2] if padre else s).get("area"))
                    out.setdefault(quien[s["id"]], []).append({"project": p.id, "step": s["id"], "name": s["name"], **({"area": area} if area else {})})
    return out


def vista(d: Path, work: Path, p) -> dict:
    g, m = _base(d, work, p.id)
    dib = _dibujo(g, m)
    lotes = leer_json(cartografo.ruta_correcciones(d, p.id), {}).get("batches", [])
    runs, ya = [], {pr["url"] for it in g["runs"] for pr in it.get("prs", [])}
    antes = [it for it in (g.get("history") or {}).get("runs", []) if not any(pr["url"] in ya for pr in it["prs"])]        # lo que el agente ya registro tiene mas detalle
    for it in [*g["runs"], *antes]:
        tocados = [i for i in it.get("touched", []) if M.buscar(dib, i)]
        generales = [i for i in tocados if any(s["id"] == i for s in dib["steps"])]
        runs.append({**{k: it.get(k) for k in ("id", "task", "title", "date", "state", "outside", "prs", "summary", "updated", "reason", "by")},
                     "touched": tocados, "next": M.siguientes(dib, generales), "path": M.camino(dib, generales), "changes": M.describir(m, it.get("ops", [])) if it.get("state") in ("open", "local") else []})
    return {"project": p.id, "exists": bool(dib["steps"]), "areas": dib.get("areas", []), "steps": dib["steps"], "edges": dib["edges"], "detail": dib["detail"], "base": m, "runs": runs, "stale": g["stale"],
            "updated": g.get("updated"), "corrections": [{"at": l.get("at"), "by": l.get("by", ""), "changes": l.get("changes", [])} for l in lotes][-10:],
            "repos": {r.alias: {"repo": r.repo, "ref": g["commits"].get(r.alias) or r.rama_base} for r in p.repos},
            "job": _trabajo(d, work, p.id, g.get("job")), "blocked": _bloqueo(d, work), "people": personas(d, p), "owners": encargados(d, p, dib)}


def pedir(d: Path, work: Path, p, tipo: str, paso: str, titulos: list[str]) -> dict:
    """Build map / Break down: deja el pedido para el agente. Uno a la vez por proyecto."""
    b = _bloqueo(d, work)
    if b:
        raise ValueError(b["reason"] + " Try again when it can run.")
    g, m = _base(d, work, p.id)
    t = _trabajo(d, work, p.id, g.get("job"))
    if t and t["state"] in ("queued", "running"):
        raise ValueError("The agent is already drawing this project's map.")
    if tipo == "expand" and not any(s["id"] == paso for s in m["steps"]):
        raise ValueError("Pick a step of the general map.")
    return {"ok": True, "id": declaracion.pedir_mapa(d, tipo, p.id, paso if tipo == "expand" else "", titulos)}


def _ops_de(cuerpo: dict, m: dict) -> list[dict]:
    ops = cuerpo.get("ops")
    if not isinstance(ops, list) or not ops or len(ops) > M.MAX_OPS:
        raise ValueError("Change something in the diagram first.")
    M.validar(M.aplicar(m, ops), M.TOPE_PERSONA, M.TOPE_PERSONA)          # ErrorMapa es ValueError: el mensaje llega a la pantalla
    return ops


def corregir(d: Path, work: Path, p, cuerpo: dict, quien: str) -> dict:
    """«Only the drawing is wrong»: la correccion se guarda aqui y manda sobre lo que dibuje el agente. `{"undo": true}` quita la ultima."""
    ruta = cartografo.ruta_correcciones(d, p.id)
    guardado = leer_json(ruta, {})
    lotes = guardado.get("batches", [])
    if cuerpo.get("undo") is True:
        if not lotes:
            raise ValueError("There is no correction to undo.")
        lotes.pop()
    else:
        _, m = _base(d, work, p.id)
        ops = _ops_de(cuerpo, m)
        if len(lotes) >= MAX_LOTES:
            raise ValueError("Too many corrections: redraw the map and undo the ones that are no longer needed.")
        lotes.append({"at": ahora(), "by": quien, "changes": M.describir(m, ops), "ops": ops})
    escribir_json(ruta, {**guardado, "batches": lotes})
    return {"ok": True, "corrections": len(lotes)}


def ticket(d: Path, work: Path, p, cuerpo: dict, largo: int) -> dict:
    """El cuerpo de `crear_solicitud` para «Something is wrong here» (`step` + `text`) o «The code should work this way» (`ops` + `text`): donde esta el problema en
    el codigo, que cambia y el diagrama. Se recorta para caber en `largo`, empezando por el diagrama."""
    _, m = _base(d, work, p.id)
    texto = str(cuerpo.get("text") or "").strip()
    if len(texto) > 3000:
        raise ValueError("The description must be at most 3000 characters.")
    paso = str(cuerpo.get("step") or "")
    partes, tocados = [], []
    if cuerpo.get("ops"):
        ops = _ops_de(cuerpo, m)
        cambios = M.describir(m, ops)
        if not cambios:
            raise ValueError("Change something in the diagram first.")
        nuevo = M.aplicar(m, ops)
        ids = {str(o.get(k)) for o in ops for k in ("id", "from", "to") if o.get(k)}
        tocados = [s["id"] for _, g in M.grafos(m) for s in g["steps"] if s["id"] in ids]
        titulo = str(cuerpo.get("title") or "").strip() or "Flow: " + (cambios[0] if len(cambios) == 1 else f"{cambios[0]} (+{len(cambios) - 1})")
        partes.append("The program should work this way. Change the CODE so it matches the new diagram; the changes are:\n" + "\n".join(f"- {c}" for c in cambios))
        if texto:
            partes.append(texto)
        diagramas = ["**Before**\n```mermaid\n" + M.a_mermaid(M.recortar(m, tocados), tocados) + "\n```", "**After**\n```mermaid\n" + M.a_mermaid(M.recortar(nuevo, ids), ids) + "\n```"]
    else:
        x = M.buscar(m, paso)
        if x is None:
            raise ValueError("Pick a step of the map.")
        if not texto:
            raise ValueError("Say what is wrong in this step.")
        tocados = [paso]
        titulo = str(cuerpo.get("title") or "").strip() or f"{x[2]['name']}: {' '.join(texto.split())}"
        partes.append(texto)
        partes.append(f"**Where:** the step “{x[2]['name']}” of the program's flow" + (f" (inside “{M.nombre(m, x[0])}”)" if x[0] else "") + (f". {x[2]['note']}" if x[2]["note"] else "."))
        diagramas = ["```mermaid\n" + M.a_mermaid(M.recortar(m, tocados), tocados, con_detalle=bool(x[0])) + "\n```"]
    lugares = []
    for i in tocados:
        for a in M.buscar(m, i)[2].get("anchors", []):
            l = f"- {M.nombre(m, i)}: `{a['file']}`" + (f" · `{a['symbol']}`" if a["symbol"] else "") + (f" ({a['repo']})" if len(p.repos) > 1 else "")
            if l not in lugares:
                lugares.append(l)
    if lugares:
        partes.append("**Code**\n" + "\n".join(lugares[:12]))
    cuerpo_t = "\n\n".join(partes)[:largo]
    caben, libre = [], largo - len(cuerpo_t)
    for dg in reversed(diagramas):                                      # si solo cabe uno, el «despues» es el que importa
        if len(dg) + 2 <= libre:
            caben.insert(0, dg)
            libre -= len(dg) + 2
    cuerpo_t = "\n\n".join([cuerpo_t, *caben])
    repo = next((a["repo"] for i in tocados for a in M.buscar(m, i)[2].get("anchors", []) if a["repo"]), "")
    return {"title": titulo[:137] + "…" if len(titulo) > 138 else titulo, "text": cuerpo_t, "size": str(cuerpo.get("size") or ""),
            "state": "ready" if cuerpo.get("state") == "ready" else "backlog", **({"repo": repo} if p.repo_por(repo) else {})}
