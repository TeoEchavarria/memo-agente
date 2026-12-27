"""El orden entre tickets: una linea `Depends on #12` en la descripcion. Vive en el propio ticket (se ve en GitHub y la leen todas las instancias): no hay otro
archivo que mantener al dia.

El ticket espera hasta que el otro este terminado Y su pull request fusionado, porque parte de ese codigo. Si el otro fallo, pregunto algo o su PR se cerro sin
fusionar, sigue esperando y se dice por que. Un ticket que ya empezo no vuelve a esperar."""
from __future__ import annotations

import json
import logging
import re

from . import entrega, proyectos

log = logging.getLogger("agente.dependencias")
_REF = r"(?:https://github\.com/[\w.-]+/[\w.-]+/issues/\d+|(?:[\w.-]+/[\w.-]+)?#\d+)"
_LINEA = re.compile(rf"^[^\w\n#]{{0,6}}depends\s+on:?[ \t]+({_REF}(?:[ \t]*(?:,|&|and)[ \t]*{_REF})*)", re.I | re.M)
_UNA = re.compile(r"(?:https://github\.com/([\w.-]+/[\w.-]+)/issues/|([\w.-]+/[\w.-]+)?#)(\d+)")
TERMINADO = ("hecha", "ya_esta")
MAX_REFS = 10


def clave(url: str | None) -> str:
    """El nombre unico de un item: `owner/repo#12` (GitHub) o `#12` (Azure DevOps); vacio si no se reconoce."""
    m = re.search(r"github\.com/([^/]+/[^/]+)/(?:issues|pull)/(\d+)", str(url or ""))
    if m:
        return f"{m.group(1).lower()}#{m.group(2)}"
    m = re.search(r"/_?workitems/(?:edit/)?(\d+)", str(url or ""))
    return f"#{m.group(1)}" if m else ""


def corta(ref: str) -> str:
    return "#" + ref.rsplit("#", 1)[-1]


def refs(cuerpo: str | None, url: str | None) -> list[str]:
    """De que tickets depende uno, por su descripcion. `#12` es del mismo repo; para otro repo, `owner/repo#12`."""
    propia = clave(url)
    repo = propia.rsplit("#", 1)[0]
    out: list[str] = []
    for linea in _LINEA.findall(str(cuerpo or "")):
        for a, b, n in _UNA.findall(linea):
            r = f"{(a or b or repo).lower()}#{n}"
            if r != propia and r not in out:
                out.append(r)
    return out[:MAX_REFS]


def linea(refs_: list[str], repo: str) -> str:
    """La linea que se escribe en la descripcion; corta si es del mismo repo."""
    return "Depends on " + ", ".join(corta(r) if r.rsplit("#", 1)[0] == repo.lower() else r for r in refs_)


def ciclo(grafo: dict[str, list[str]], desde: str) -> list[str]:
    """El camino que vuelve a `desde` siguiendo sus dependencias, o vacio."""
    pila, vistos = [(desde, [desde])], set()
    while pila:
        nodo, camino = pila.pop()
        for r in grafo.get(nodo) or []:
            if r == desde:
                return camino + [r]
            if r not in vistos:
                vistos.add(r)
                pila.append((r, camino + [r]))
    return []


def _de_un_pr(f, t: dict, ref: str, ps: dict) -> tuple[str, bool] | None:
    from . import flujo                                                          # flujo importa medio paquete: aqui para no cruzarse
    sol = proyectos.resolver(t.get("titulo") or "", ps)
    tk = flujo._token(f.cfg, sol.proyecto) if sol.proyecto else ""
    for u in t["entrega"]["prs"]:
        st = entrega.info_pr(u, tk).get("state")
        par = entrega.partir_url(u)
        n = f"#{par[1]}" if par else u
        if st == "merged":
            continue
        if st == "closed":
            return f"The pull request {n} of {corta(ref)} was closed without merging.", True
        return (f"{corta(ref)} is done. Merge its pull request {n} to continue." if st else f"Could not read the pull request {n} of {corta(ref)}."), False
    return None


def falta(f, ref: str, visto: dict | None, tareas: dict, ps: dict) -> tuple[str, bool] | None:
    """Por que `ref` aun no deja empezar a los que dependen de el: `(motivo, es un problema que no se arregla solo)`; None = ya se puede."""
    n = corta(ref)
    if not visto:
        return f"{n} is not on this board.", True
    t = tareas.get(visto.get("id")) or {}
    estado = t.get("estado")
    if estado == "espera_usuario":
        fallo = str(t.get("resumen") or "").startswith("No pude procesar")
        return (f"{n} failed. Check it to continue." if fallo else f"{n} is waiting for your answer."), True
    if estado == "necesita_ok":
        return f"{n} is waiting for your approval.", True
    if visto.get("cerrado") and visto.get("razon") == "not_planned":
        return f"{n} was closed as not planned.", True
    if (t.get("entrega") or {}).get("prs"):
        return _de_un_pr(f, t, ref, ps) if estado in TERMINADO else (f"{n} is not finished yet.", False)
    if visto.get("hecho") or visto.get("cerrado") or estado in TERMINADO:             # lo hizo una persona, o termino sin tocar codigo
        return None
    return (f"{n} has not been started." if estado == "fuera" and visto.get("sin_empezar") else f"{n} is not finished yet."), False


def espera_de(f, t: dict, tareas: dict, meta: dict, ps: dict) -> dict | None:
    """`{"por": ["#12"], "motivo", "problema"}` si el ticket no puede empezar aun; None si puede."""
    dep = list(t.get("depende") or [])
    if not dep or int(t.get("intentos") or 0) or t.get("entrega"):                    # ya empezo: no se detiene a mitad
        return None
    vuelta = ciclo({clave(x.get("url")): x.get("depende") or [] for x in tareas.values()}, clave(t.get("url")))
    if vuelta:
        return {"por": [corta(r) for r in dep], "motivo": "Circular order: " + " → ".join(corta(r) for r in vuelta) + ". Edit one of them.", "problema": True}
    faltan = [(r, x) for r in dep if (x := falta(f, r, meta.get(r), tareas, ps))]
    if not faltan:
        return None
    peor = next((x for _, x in faltan if x[1]), faltan[0][1])
    return {"por": [corta(r) for r, _ in faltan], "motivo": peor[0], "problema": peor[1]}


def revisar(f, estados: tuple) -> list[str]:
    """Recalcula la espera de lo que esta en cola. Devuelve los que acaban de quedar libres. Nunca lanza."""
    try:
        tareas = f.almacen.tareas()
        cola = [t for t in tareas.values() if t.get("estado") in estados and (t.get("depende") or t.get("espera"))]
        if not cola:
            return []
        meta, ps = f.almacen.meta().get("dependencias") or {}, proyectos.cargar_proyectos(f.cfg.config_dir, f.cfg.ajustes_dir)
        libres = []
        for t in cola:
            e = espera_de(f, t, tareas, meta, ps)
            if e != t.get("espera"):
                f.almacen.marcar([t["id"]], espera=e)
                if e is None:
                    libres.append(t["id"])
                    log.info("%s ya puede empezar", t["id"])
        return libres
    except Exception as e:  # noqa: BLE001 - el orden es un extra: no tumba la lectura del tablero (lo que no se pudo revisar conserva su espera)
        log.warning("no pude revisar el orden en %s: %s", getattr(f, "id", "?"), e)
        return []


def vigilar(f, estados: tuple) -> list[str]:
    """En la sincronizacion: si un ticket quedo libre (se fusiono el PR que esperaba), pide una corrida."""
    libres = revisar(f, estados)
    if libres:
        try:
            (f.cfg.workdir / "reanudar.json").write_text(json.dumps({"motivo": "se fusiono el ticket del que dependia otro"}), encoding="utf-8")
        except OSError as e:
            log.warning("no pude marcar la reanudacion: %s", e)
    return libres
