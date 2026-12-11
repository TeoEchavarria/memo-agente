"""Planificador de conflictos (determinista): decide que subtareas pueden correr a la vez.

Cada subtarea declara los archivos que va a tocar. Dos subtareas chocan si comparten un archivo o si una toca un
directorio que contiene al archivo de la otra. Las que no chocan van en el mismo nivel (en paralelo, hasta `max_agentes`);
las que chocan pasan a niveles siguientes, donde el agente ya ve lo hecho y lo hablado antes."""
from __future__ import annotations

import posixpath


def _norm(r: str) -> str:
    return posixpath.normpath(str(r).strip().lstrip("/")) if str(r).strip() else ""


def chocan(a: list[str], b: list[str]) -> bool:
    for x in map(_norm, a):
        for y in map(_norm, b):
            if not x or not y:
                continue
            if x == y or x.startswith(y + "/") or y.startswith(x + "/") or x == "." or y == ".":
                return True
    return False


def niveles(subtareas: list[dict], max_agentes: int) -> list[list[dict]]:
    """Orden estable: cada subtarea va al primer nivel donde no choca con las ya puestas y hay cupo.
    Una subtarea sin archivos declarados se considera que puede tocar todo: va sola."""
    out: list[list[dict]] = []
    for s in subtareas:
        archivos = s.get("archivos") or ["."]
        for nivel in out:
            if len(nivel) < max_agentes and not any(chocan(archivos, o.get("archivos") or ["."]) for o in nivel):
                nivel.append(s)
                break
        else:
            out.append([s])
    return out


def colisiones(subtareas: list[dict]) -> list[tuple[str, str]]:
    """Pares de subtareas que chocan (para el hilo y el timeline)."""
    ps = []
    for i, a in enumerate(subtareas):
        for b in subtareas[i + 1:]:
            if chocan(a.get("archivos") or ["."], b.get("archivos") or ["."]):
                ps.append((str(a.get("id")), str(b.get("id"))))
    return ps
