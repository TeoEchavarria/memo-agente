"""El mapa de un programa: la logica interna del codigo de un proyecto como un diagrama corto (en la interfaz se llama **Flows**). Puro, sin red ni git.

Se llama `mapa` porque `flujo` ya nombra el proceso del agente y las ramas. Un mapa es `{"steps", "edges", "detail"}`:
  step   {id, name, kind, note, anchors: [{repo, file, symbol, line}]}      `anchors` lo ata al codigo
  edge   {from, to, label}
  detail {<id de un paso>: {"steps", "edges"}}                              solo los pasos que alguien pidio desmenuzar
Un programa que no cabe en un dibujo trae ademas `areas` [{id, name, note}] y cada paso general dice la suya en `area`: el tope de pasos pasa a ser por area.
Todo cambio es una lista de operaciones (`ops`), venga del agente o de una persona: lo que no se nombra conserva su id y su sitio.
  {"op": "step", id, in?, area?, name?, kind?, note?, anchors?}   agrega el paso o cambia solo esos campos (`in`: dentro del desglose de ese paso)
  {"op": "remove_step", id} · {"op": "edge", from, to, label?} · {"op": "remove_edge", from, to}
Las claves van en ingles porque son las mismas de la API y de la interfaz. Ver `docs/flows.md`."""
from __future__ import annotations

import copy
import re

TIPOS = ("start", "step", "decision", "data", "external", "end")
IDEAL, IDEAL_DETALLE = 7, 8                 # lo que se le pide al agente
TOPE, TOPE_DETALLE, TOPE_PERSONA = 9, 10, 16       # lo que se acepta (una persona puede pasarse un poco)
TOPE_AREAS = 24                             # con mas, el primer nivel tampoco se lee de un vistazo
MAX_ANCLAS, MAX_OPS = 6, 40
ID = re.compile(r"[a-z0-9][a-z0-9_-]{0,40}(?:\.[a-z0-9][a-z0-9_-]{0,40})?")
_ARCHIVO = re.compile(r"[\w@+.()\[\] -]+(?:/[\w@+.()\[\] -]+)*/?")
_SIMBOLO = re.compile(r"[A-Za-z_$][\w$.:-]{0,80}")
_DOC = re.compile(r"(^|/)(docs?|documentation)/|\.(md|mdx|rst|txt|adoc|png|jpe?g|gif|svg|ico|webp|pdf)$|(^|/)(LICENSE|NOTICE|CHANGELOG|\.gitignore|\.editorconfig)", re.I)
_PRUEBA = re.compile(r"(^|/)(tests?|__tests__|spec|e2e|fixtures)/|(^|/)test_[^/]+$|(^|/)conftest\.py$|_test\.\w+$|\.(test|spec)\.\w+$", re.I)
_BLOQUEO = re.compile(r"(^|/)(package-lock\.json|yarn\.lock|pnpm-lock\.yaml|poetry\.lock|uv\.lock|Cargo\.lock|go\.sum|composer\.lock)$")


class ErrorMapa(ValueError):
    """La operacion o el mapa no son validos; el mensaje es para la pantalla."""


def vacio() -> dict:
    return {"steps": [], "edges": [], "detail": {}}


def slug(s: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", str(s).lower()).strip("-")[:40].strip("-")
    return s or "step"


def _texto(v, n: int) -> str:
    return " ".join(str(v or "").split())[:n]


def limpiar_anclas(crudas) -> list[dict]:
    out = []
    for a in crudas if isinstance(crudas, list) else []:
        if not isinstance(a, dict):
            continue
        f, s = str(a.get("file") or "").strip().removeprefix("./"), str(a.get("symbol") or "").strip().rstrip("()")
        if not _ARCHIVO.fullmatch(f) or ".." in f.split("/") or len(f) > 200:
            continue
        linea = a.get("line")
        x = {"repo": _texto(a.get("repo"), 41), "file": f, "symbol": s if _SIMBOLO.fullmatch(s) else "", "line": linea if isinstance(linea, int) and linea > 0 else 0}
        if x not in out:
            out.append(x)
    return out[:MAX_ANCLAS]


# ------------------------------------------------------------------ recorrer
def grafos(m: dict):
    """(id del paso padre o "", grafo) del mapa general y de cada desglose."""
    yield "", m
    yield from m.get("detail", {}).items()


def buscar(m: dict, pid: str) -> tuple[str, dict, dict] | None:
    """(padre, grafo, paso)"""
    for padre, g in grafos(m):
        for p in g["steps"]:
            if p["id"] == pid:
                return padre, g, p
    return None


def nombre(m: dict, pid: str) -> str:
    x = buscar(m, pid)
    return x[2]["name"] if x else pid


def orden(g: dict) -> list[str]:
    """Los ids en el orden de la cadena (los ciclos no estorban): primero lo que no recibe nada."""
    ids = [p["id"] for p in g["steps"]]
    entra = {e["to"] for e in g["edges"]}
    sale: dict[str, list[str]] = {}
    for e in g["edges"]:
        sale.setdefault(e["from"], []).append(e["to"])
    visto, fin = set(), []

    def ir(i: str) -> None:
        if i in visto:
            return
        visto.add(i)
        for j in sale.get(i, []):
            ir(j)
        fin.append(i)
    for i in [x for x in ids if x not in entra] + ids:
        ir(i)
    pos = {i: n for n, i in enumerate(reversed(fin))}
    return sorted(ids, key=lambda i: pos.get(i, 0))


def siguientes(m: dict, tocados: list[str]) -> list[str]:
    """Los pasos del mapa general que reciben lo que sale de los tocados: donde un cambio se nota despues."""
    ts = set(tocados)
    return [i for i in orden(m) if i not in ts and any(e["to"] == i and e["from"] in ts for e in m["edges"])]


def recortar(m: dict, ids) -> dict:
    """El mapa con solo las areas de esos pasos (los internos cuentan por su paso general). Sin areas, el mapa entero: un ticket no puede llevar cien cajas."""
    if not m.get("areas"):
        return m
    generales = {(x[0] or x[2]["id"]) for x in (buscar(m, i) for i in ids) if x}
    suyas = {p.get("area") for p in m["steps"] if p["id"] in generales}
    pasos = [p for p in m["steps"] if p.get("area") in suyas]
    quedan = {p["id"] for p in pasos}
    return {"areas": [a for a in m["areas"] if a["id"] in suyas], "steps": pasos, "edges": [e for e in m["edges"] if e["from"] in quedan and e["to"] in quedan],
            "detail": {k: g for k, g in m.get("detail", {}).items() if k in quedan}}


def camino(m: dict, ids: list[str]) -> str:
    """`Scraping → Cleaning`: los pasos generales nombrados, en el orden de la cadena."""
    return " → ".join(nombre(m, i) for i in orden(m) if i in set(ids))


# ------------------------------------------------------------------ validar
def validar(m: dict, tope: int = TOPE, tope_detalle: int = TOPE_DETALLE) -> None:
    vistos: set[str] = set()
    areas = [a["id"] for a in m.get("areas", [])]
    if len(areas) > TOPE_AREAS or len(set(areas)) != len(areas):
        raise ErrorMapa(f"Too many areas ({len(areas)}), or two with the same id.")
    for padre, g in grafos(m):
        n = len(g["steps"])
        if areas and not padre:                                      # el tope es por area: es lo que se dibuja junto
            por_area = [p.get("area") for p in g["steps"]]
            if any(a not in areas for a in por_area):
                raise ErrorMapa("Every step must belong to an area of the map.")
            n = max(map(por_area.count, areas))
        if n > (tope_detalle if padre else tope):
            raise ErrorMapa(f"Too many steps ({n}): keep the map simple and break down only the step you need.")
        propios = set()
        for p in g["steps"]:
            if not ID.fullmatch(p["id"]):
                raise ErrorMapa(f"Invalid step id: {p['id'][:40]}")
            if p["id"] in vistos:
                raise ErrorMapa(f"Two steps have the same id: {p['id']}")
            if not p["name"]:
                raise ErrorMapa("Every step needs a name.")
            vistos.add(p["id"])
            propios.add(p["id"])
        for e in g["edges"]:
            if e["from"] not in propios or e["to"] not in propios:
                raise ErrorMapa("An arrow must connect two steps of the same diagram.")
    for padre in m.get("detail", {}):
        if padre not in {p["id"] for p in m["steps"]}:
            raise ErrorMapa("Only a step of the general map can be broken down.")


def limpiar_grafo(crudo: dict, prefijo: str = "") -> dict:
    """Lo que devolvio el modelo, saneado: ids propios y unicos, flechas que existen. Con `prefijo` es el desglose de ese paso. ErrorMapa si no alcanza a ser un mapa."""
    pasos, flechas, alias, usados = [], [], {}, set()
    for x in (crudo or {}).get("steps") or []:
        if not isinstance(x, dict) or not _texto(x.get("name"), 48):
            continue
        propio = str(x.get("id") or "").split(".")[-1]
        base = slug(propio or x["name"])
        i, n = base, 2
        while i in usados:
            i, n = f"{base[:36]}-{n}", n + 1
        usados.add(i)
        fin = f"{prefijo}.{i}" if prefijo else i
        alias[str(x.get("id") or "")] = fin
        pasos.append({"id": fin, "name": _texto(x["name"], 48), "kind": x.get("kind") if x.get("kind") in TIPOS else "step",
                      "note": _texto(x.get("note"), 220), "anchors": limpiar_anclas(x.get("anchors"))})
    for e in (crudo or {}).get("edges") or []:
        if not isinstance(e, dict):
            continue
        a, b = alias.get(str(e.get("from"))), alias.get(str(e.get("to")))
        if a and b and a != b and not any(f["from"] == a and f["to"] == b for f in flechas):
            flechas.append({"from": a, "to": b, "label": _texto(e.get("label"), 30)})
    if len(pasos) < 2:
        raise ErrorMapa("The map came back empty.")
    g = {"steps": pasos, "edges": flechas}
    if len(pasos) > (TOPE_DETALLE if prefijo else TOPE):
        raise ErrorMapa(f"The map came back with {len(pasos)} steps; it must stay simple.")
    return g


# ------------------------------------------------------------------ operaciones
def _op(m: dict, op: dict, marcar: bool) -> None:
    tipo = op.get("op")
    if tipo == "step":
        i = str(op.get("id") or "")
        if not ID.fullmatch(i):
            raise ErrorMapa(f"Invalid step id: {i[:40] or '(empty)'}")
        hallado = buscar(m, i)
        campos = {}
        if "name" in op and _texto(op["name"], 48):
            campos["name"] = _texto(op["name"], 48)
        if op.get("kind") in TIPOS:
            campos["kind"] = op["kind"]
        if "note" in op:
            campos["note"] = _texto(op["note"], 220)
        if "anchors" in op:
            campos["anchors"] = limpiar_anclas(op["anchors"])
        if hallado:
            p = hallado[2]
            cambia = {k: v for k, v in campos.items() if p.get(k) != v}
            if marcar and p.get("change") == "removed":
                p["change"] = "changed"
            if marcar and any(k != "anchors" for k in cambia) and "change" not in p:
                p["change"] = "changed"
                if "name" in cambia:
                    p["was"] = p["name"]
            p.update(cambia)
            return
        padre = str(op.get("in") or "")
        if padre and padre not in m.setdefault("detail", {}):
            raise ErrorMapa(f"The step {padre} is not broken down.")
        if "name" not in campos:
            raise ErrorMapa("A new step needs a name.")
        g, area = m["detail"][padre] if padre else m, str(op.get("area") or "")
        if m.get("areas") and not padre and area not in {a["id"] for a in m["areas"]}:
            raise ErrorMapa("Every step must belong to an area of the map.")
        g["steps"].append({"id": i, **({"area": area} if m.get("areas") and not padre else {}), "name": campos["name"], "kind": campos.get("kind", "step"), "note": campos.get("note", ""), "anchors": campos.get("anchors", []),
                           **({"change": "new"} if marcar else {})})
        return
    if tipo == "remove_step":
        x = buscar(m, str(op.get("id") or ""))
        if x is None:
            raise ErrorMapa("That step is not in the map.")
        padre, g, p = x
        if marcar and p.get("change") != "new":
            p["change"] = "removed"
            for e in g["edges"]:
                if p["id"] in (e["from"], e["to"]):
                    e["change"] = "removed"
            return
        g["steps"].remove(p)
        g["edges"][:] = [e for e in g["edges"] if p["id"] not in (e["from"], e["to"])]
        if not padre:
            m.get("detail", {}).pop(p["id"], None)
        return
    if tipo in ("edge", "remove_edge"):
        a, b = buscar(m, str(op.get("from") or "")), buscar(m, str(op.get("to") or ""))
        if a is None or b is None or a[0] != b[0] or a[2]["id"] == b[2]["id"]:
            raise ErrorMapa("An arrow must connect two steps of the same diagram.")
        g = a[1]
        e = next((e for e in g["edges"] if e["from"] == a[2]["id"] and e["to"] == b[2]["id"]), None)
        if tipo == "remove_edge":
            if e is None:
                raise ErrorMapa("That arrow is not in the map.")
            if marcar and e.get("change") != "new":
                e["change"] = "removed"
            else:
                g["edges"].remove(e)
        elif e is None:
            g["edges"].append({"from": a[2]["id"], "to": b[2]["id"], "label": _texto(op.get("label"), 30), **({"change": "new"} if marcar else {})})
        else:
            if e.get("change") == "removed":
                e.pop("change")
            if "label" in op:
                e["label"] = _texto(op["label"], 30)
        return
    raise ErrorMapa("Unknown change.")


def aplicar(m: dict, ops: list[dict], estricto: bool = True, marcar: bool = False) -> dict:
    """Un mapa NUEVO con los cambios. `estricto`: el primero invalido lanza ErrorMapa; si no, se salta. `marcar`: en vez de aplicarlos sin mas, cada paso o
    flecha lleva `change` (new | changed | removed), y lo que se quita sigue ahi: asi se dibuja un PR que aun no se fusiona."""
    out = copy.deepcopy({"steps": m.get("steps", []), "edges": m.get("edges", []), "detail": m.get("detail", {}), **({"areas": m["areas"]} if m.get("areas") else {})})
    for op in ops if isinstance(ops, list) else []:
        try:
            if not isinstance(op, dict):
                raise ErrorMapa("Unknown change.")
            _op(out, op, marcar)
        except ErrorMapa:
            if estricto:
                raise
    return out


def filtrar_ops(m: dict, ops) -> list[dict]:
    """De lo que propuso el modelo, solo lo que cambia el mapa y lo deja valido, una a una y en orden."""
    buenas, actual = [], aplicar(m, [])
    for op in (ops if isinstance(ops, list) else [])[:MAX_OPS]:
        if not isinstance(op, dict):
            continue
        op = {k: v for k, v in op.items() if v is not None}
        if op.get("op") == "step" and not buscar(actual, str(op.get("id") or "")):
            base = slug(str(op.get("id") or op.get("name") or "").split(".")[-1])
            op["id"] = f"{op['in']}.{base}" if op.get("in") else base
        try:
            nuevo = aplicar(actual, [op])
            validar(nuevo)
        except ErrorMapa:
            continue
        if nuevo != actual:
            buenas.append(op)
            actual = nuevo
    return buenas


def describir(m: dict, ops: list[dict]) -> list[str]:
    """Cada cambio en una linea para una persona: es lo que se confirma en la pantalla y lo que lleva el ticket."""
    out, actual = [], aplicar(m, [])
    for op in ops:
        n = lambda i: f"“{nombre(actual, str(i))}”"  # noqa: E731
        t = op.get("op")
        if t == "step":
            antes = buscar(actual, str(op.get("id") or ""))
            if antes is None:
                out.append(f"Add the step “{_texto(op.get('name'), 48)}”" + (f" inside {n(op['in'])}" if op.get("in") else "")
                           + next((f" in {a['name']}" for a in m.get("areas", []) if a["id"] == op.get("area")), ""))
            else:
                p = antes[2]
                if op.get("name") and _texto(op["name"], 48) != p["name"]:
                    out.append(f"Rename {n(p['id'])} to “{_texto(op['name'], 48)}”")
                if op.get("kind") in TIPOS and op["kind"] != p["kind"]:
                    out.append(f"{n(p['id'])} is a {op['kind']}, not a {p['kind']}")
                if "note" in op and _texto(op["note"], 220) != p["note"]:
                    out.append(f"{n(p['id'])}: {_texto(op['note'], 220)}")
        elif t == "remove_step":
            out.append(f"Remove the step {n(op.get('id'))}")
        elif t == "edge":
            out.append(f"Connect {n(op.get('from'))} → {n(op.get('to'))}" + (f" ({_texto(op.get('label'), 30)})" if op.get("label") else ""))
        elif t == "remove_edge":
            out.append(f"Disconnect {n(op.get('from'))} → {n(op.get('to'))}")
        actual = aplicar(actual, [op], estricto=False)
    return out


# ------------------------------------------------------------------ del codigo a los pasos
def es_codigo(archivo: str) -> bool:
    """¿Puede cambiar la logica? Documentos, imagenes, pruebas y archivos de bloqueo no."""
    return not (_DOC.search(archivo) or _PRUEBA.search(archivo) or _BLOQUEO.search(archivo))


_DEFINE = (r"^(?P<s>[ \t]*)(?:(?:export|default|public|private|protected|internal|static|async|abstract|final|override|suspend|open|data|pub(?:\([^)]*\))?|unsafe|inline)\s+)*"
           r"(?:def|class|function\*?|func(?:\s*\([^)]*\))?|fun|fn|const|let|var|val|interface|type|struct|enum|trait|impl|object|module|record)\s+{0}(?![\w$])")
_METODO = r"^(?P<s>[ \t]*)(?:(?:public|private|protected|static|async|final|override|get|set)\s+)*(?:[\w<>\[\],?]+\s+)?{0}\s*(?:=\s*(?:async\s*)?)?\([^;]*(?:\{{|=>)\s*$"


def rango_simbolo(texto: str, simbolo: str) -> tuple[int, int] | None:
    """(primera, ultima) linea de una funcion o clase, por su sangria: sirve para Python y para lenguajes con llaves sin un analizador por lenguaje. None si no esta."""
    propio = re.split(r"[.:]+", simbolo)[-1] if simbolo else ""
    if not propio:
        return None
    lineas = texto.splitlines()
    for rx in (_DEFINE, _METODO):
        pat = re.compile(rx.format(re.escape(propio)))
        for n, l in enumerate(lineas):
            m = pat.match(l)
            if not m:
                continue
            sang, fin = len(m.group("s").expandtabs(4)), n
            for k in range(n + 1, len(lineas)):
                t = lineas[k]
                if not t.strip():
                    continue
                s = len(t.expandtabs(4)) - len(t.expandtabs(4).lstrip())
                if s < sang or (s == sang and not re.match(r"\s*[)\]}]", t)):
                    break
                fin = k
            return n + 1, fin + 1
    return None


def pasos_tocados(m: dict, cambios: dict[str, dict[str, list]], texto=None) -> tuple[list[str], list[str]]:
    """Que pasos toca un diff, SIN preguntarle al modelo: (ids, archivos de codigo que no pertenecen a ningun paso).

    `cambios`: {alias del repo: {archivo: [(desde, hasta), ...] lineas nuevas}}; `texto(alias, archivo)` da el contenido actual para ubicar el simbolo de cada ancla.
    Un ancla sin simbolo (o cuyo simbolo no se encuentra) vale por el archivo entero; `carpeta/` vale por todo lo que hay dentro. Si un archivo es de varios
    pasos y el cambio no cae en el simbolo de ninguno, cuenta como fuera del mapa: es mejor decirlo que marcar todos."""
    tocados, fuera = set(), []
    anclas = [(padre, p["id"], a) for padre, g in grafos(m) for p in g["steps"] for a in p.get("anchors", [])]
    for alias, archivos in cambios.items():
        for f, rangos in archivos.items():
            suyas = [(pd, i, a) for pd, i, a in anclas if (not a["repo"] or a["repo"] == alias) and (a["file"] == f or (a["file"].endswith("/") and f.startswith(a["file"])))]
            cont, dio = None, []
            for pd, i, a in suyas:
                r = None
                if a["symbol"] and a["file"] == f and texto is not None:
                    cont = texto(alias, f) if cont is None else cont
                    r = rango_simbolo(cont or "", a["symbol"])
                if r is None or not rangos or any(x <= r[1] and y >= r[0] for x, y in rangos):
                    dio.append((pd, i))
            generales = {pd or i for pd, i, _ in suyas}
            if not dio and len(generales) == 1:                     # el archivo es de un solo paso: el cambio es suyo aunque no caiga en la funcion anclada
                dio = [("", next(iter(generales)))]
            for pd, i in dio:
                tocados.update({i, pd} - {""})
            if not dio and es_codigo(f):
                fuera.append(f if len(cambios) == 1 else f"{alias}: {f}")
    todos = [i for _, g in grafos(m) for i in orden(g)]
    return [i for i in todos if i in tocados], sorted(fuera)


# ------------------------------------------------------------------ mermaid (para el ticket)
_FORMA = {"start": ("([", "])"), "end": ("([", "])"), "decision": ("{", "}"), "data": ("[(", ")]"), "external": ("[[", "]]"), "step": ("[", "]")}


def a_mermaid(m: dict, tocados=(), con_detalle: bool = True) -> str:
    seg = lambda i: "n_" + re.sub(r"[^a-z0-9]", "_", i)  # noqa: E731
    txt = lambda s: '"' + re.sub(r'["\[\]{}|<>`]', "'", s) + '"'  # noqa: E731
    out = ["flowchart TD"]

    def pinta(g: dict, sangria: str) -> None:
        for p in g["steps"]:
            hijo = m.get("detail", {}).get(p["id"]) if g is m and con_detalle else None
            if hijo:
                out.append(f"{sangria}subgraph {seg(p['id'])}[{txt(p['name'])}]")
                pinta(hijo, sangria + "  ")
                out.append(f"{sangria}end")
            else:
                a, b = _FORMA[p["kind"]]
                out.append(f"{sangria}{seg(p['id'])}{a}{txt(p['name'])}{b}")
        for e in g["edges"]:
            out.append(f"{sangria}{seg(e['from'])} -->" + (f"|{txt(e['label'])}|" if e.get("label") else "") + f" {seg(e['to'])}")
    pinta(m, "  ")
    marcados = [seg(i) for i in tocados if buscar(m, i)]
    if marcados:
        out.append("  classDef touched stroke:#e2b23d,stroke-width:3px")
        out.append(f"  class {','.join(marcados)} touched")
    return "\n".join(out)
