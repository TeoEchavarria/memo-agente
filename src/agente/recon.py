"""Sondeo determinista de un repo antes de valorar o trabajar (0 tokens): estructura, README y archivos que coinciden con la peticion.

Se lee de `origin/<rama_base>` con git (no del arbol de trabajo del clon, que puede estar viejo). El resultado es un bloque de texto
corto para el prompt y la lista de archivos candidatos: si hay candidatos, el agente NO debe preguntar donde esta el codigo."""
from __future__ import annotations

import re
from collections import Counter
from pathlib import Path

from . import repos
from .proyectos import Proyecto

LEEME = ("README.md", "README", "README.rst", "CLAUDE.md", "AGENTS.md")
PARADA = set("""the and for with that this from into onto when what where which have has had are was were been will would should could
 una uno unos unas con por para que del los las como esta este esto estan esta cuando donde cual cuales tiene tienen hacer cambiar
 cambialo quiero necesito favor actualmente ahora solo mas menos muy pero porque sobre entre desde hasta tambien otro otra otros otras
 app apps aplicacion repo repositorio proyecto codigo code change please make add fix update""".split())
MAX_PALABRAS = 6
MAX_COINCIDENCIAS = 25


def palabras_clave(titulo: str) -> list[str]:
    """Palabras utiles del titulo (sin tildes, sin stopwords), sin repetir y en orden."""
    t = titulo.lower().translate(str.maketrans("áéíóúüñ", "aeiouun"))
    vistas, out = set(), []
    for w in re.findall(r"[a-z0-9_]{4,}", t):
        if w not in PARADA and w not in vistas:
            vistas.add(w)
            out.append(w)
    return out[:MAX_PALABRAS]


def _git(args: list[str], cwd: Path) -> str:
    try:
        return repos.git(args, cwd, timeout=60)
    except repos.ErrorGit:
        return ""


def sondear(clon: Path, p: Proyecto, titulo: str) -> dict:
    """`clon` ya traido (fetch). Devuelve {texto, candidatos: [archivos], archivos: n}. Nunca lanza."""
    ref = f"origin/{p.rama_base}"
    todos = [x for x in _git(["ls-tree", "-r", "--name-only", ref], clon).splitlines() if x]
    top = Counter(x.split("/")[0] + ("/" if "/" in x else "") for x in todos)
    capa = ", ".join(f"{k} ({n})" for k, n in sorted(top.items(), key=lambda kv: (-kv[1], kv[0]))[:25])
    leeme = ""
    for nombre in LEEME:
        leeme = _git(["show", f"{ref}:{nombre}"], clon)
        if leeme:
            leeme = "\n".join(leeme.splitlines()[:30])[:1500]
            break
    aciertos: Counter = Counter()
    lineas: list[str] = []
    for w in palabras_clave(titulo):
        for l in _git(["grep", "-n", "-i", "-I", "-F", "-e", w, ref], clon).splitlines()[:40]:
            _, _, resto = l.partition(":")                      # quita el prefijo `origin/main:`
            archivo, _, detalle = resto.partition(":")
            aciertos[archivo] += 1
            if len(lineas) < MAX_COINCIDENCIAS:
                lineas.append(f"{archivo}:{detalle[:140]}")
    candidatos = [f for f, _ in aciertos.most_common(12)]
    # los nombres de archivo tambien cuentan (p. ej. `Categorias.kt`)
    for w in palabras_clave(titulo):
        for f in todos:
            if w in f.lower() and f not in candidatos and len(candidatos) < 16:
                candidatos.append(f)
    texto = (f"REPOSITORY SURVEY of {p.repo} (alias {p.alias or p.id}, base branch {p.rama_base}; read automatically, {len(todos)} files):\n"
             f"Top-level layout: {capa or '(empty)'}\n"
             + (f"README (first lines):\n{leeme}\n" if leeme else "")
             + (f"Files related to the request: {', '.join(candidatos)}\n" if candidatos else "No file or line matched the request's keywords.\n")
             + ("Matching lines:\n" + "\n".join(lineas) + "\n" if lineas else ""))
    return {"texto": texto[:5000], "candidatos": candidatos, "archivos": len(todos)}
