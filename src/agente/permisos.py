"""C5 · Que ruta del servidor de ajustes pide que accion (`docs/propuestas/equipos-permisos.md`). Puro, sin red.

`PERMISOS` replica la matriz: (metodos, regex de la ruta, ambito, accion). Ambito `P` mira el rol en los equipos del
proyecto (grupo `p` del regex); `G` el rol mas alto en cualquier equipo. **Sin fila que case: denegado.**
"""
from __future__ import annotations

import re

from . import equipos

_P = r"(?P<p>[a-z][a-z0-9_-]{0,40})"
_J = r"[A-Za-z0-9_\-]{1,60}"
_R = r"[A-Za-z0-9_-]{1,64}"
_T = r"[A-Za-z0-9_\-.]{1,100}"

PERMISOS: list[tuple[frozenset, re.Pattern, str, str]] = [(frozenset(m.split()), re.compile(rx), amb, acc) for m, rx, amb, acc in [
    ("PUT DELETE", r"/connections/[a-z]+", "G", "conexiones"),
    ("PUT DELETE", r"/sources/[a-z][a-z0-9]{0,14}", "G", "fuentes"),
    ("GET", r"/google/(login|callback)", "G", "google"),
    ("PUT", rf"/projects/{_P}", "P", "proyecto_editar"),
    ("DELETE", rf"/projects/{_P}", "P", "proyecto_borrar"),
    ("POST", rf"/projects/{_P}/merge", "P", "mergear"),
    ("POST", rf"/projects/{_P}/requests", "P", "ticket"),
    ("PUT", rf"/projects/{_P}/requests/{_R}", "P", "ticket"),
    ("POST", rf"/projects/{_P}/requests/{_R}/feedback", "P", "ticket"),
    ("POST", rf"/projects/{_P}/requests/{_R}/reply", "P", "validar"),      # contestar, aprobar, validar
    ("POST", rf"/projects/{_P}/requests/{_R}/merge", "P", "mergear"),
    ("POST", rf"/projects/{_P}/requests/{_R}/delete", "P", "ticket_borrar"),      # borra el issue para siempre
    ("PUT", rf"/projects/{_P}/epics/{_R}/autopilot", "P", "autopilot"),    # gasta y fusiona sin preguntar
    ("POST", rf"/projects/{_P}/flow/(build|expand|correct|request|owner)", "P", "mapa"),      # Flows: dibujar, desmenuzar, corregir, pedir el cambio o poner encargado
    ("POST", rf"/projects/{_P}/pipelines/run", "P", "pipeline"),           # uno que toca produccion pide ademas `promover` (ajustes.correr_pipeline)
    ("POST", rf"/projects/{_P}/config/validate", "P", "config_validar"),   # solo comprueba el texto, no escribe
    ("POST", rf"/projects/{_P}/config/propose", "P", "proyecto_editar"),
    ("PUT", rf"/projects/{_P}/config-source", "P", "proyecto_editar"),
    ("POST", rf"/projects/{_P}/promote", "P", "promover"),
    ("POST", rf"/tasks/[A-Za-z0-9_\-.:]{{1,120}}/answer", "G", "validar"),
    ("PUT DELETE", rf"/jobs/{_J}", "G", "job_editar"),
    ("PUT", rf"/jobs/{_J}/settings", "G", "job_ajustes"),
    ("POST", rf"/jobs/{_J}/clone", "G", "job_clonar"),
    ("POST", rf"/jobs/{_J}/run|/jobs/{_J}/tasks/{_T}/run", "G", "job_correr"),
    ("POST", rf"/jobs/{_J}/(pause|resume)", "G", "job_pausar"),
    ("PUT DELETE", rf"/jobs/{_J}/tasks/{_T}", "G", "job_tarea"),
    ("PUT DELETE", r"/workspace/file", "G", "workspace"),
    ("PUT DELETE", r"/skills/[^/]{1,80}", "G", "skills"),
    ("PUT DELETE", r"/mcp/[^/]{1,80}", "G", "mcp"),
    ("POST", r"/catalog/objects", "G", "catalogo_crear"),
    ("PATCH", r"/catalog/objects/(catalog|schema|volume|table)/[a-z0-9_.]{1,200}", "G", "catalogo_editar"),
    ("DELETE", r"/catalog/objects/(catalog|schema|volume|table)/[a-z0-9_.]{1,200}", "G", "catalogo_borrar"),
    ("PUT PATCH", r"/catalog/file", "G", "catalogo_editar"),
    ("POST", r"/catalog/mkdir", "G", "catalogo_editar"),
    ("DELETE", r"/catalog/file", "G", "catalogo_borrar"),
    ("POST", r"/query", "G", "consultar"),
    ("POST", r"/bugs/(similar|report)", "G", "reportar"),      # cualquiera con acceso puede reportar un bug
    ("PUT", r"/teams", "G", "equipos"),
    ("PUT", r"/teams/[a-z][a-z0-9_-]{0,40}/budget", "G", "equipos"),
    ("PUT", r"/agent/limits", "G", "limites"),
    ("GET", r"/.*", "G", "leer"),                     # todas las demas GET (las de /google/* casan antes)
]]


def regla(metodo: str, ruta: str) -> tuple[str, str, str | None] | None:
    """(ambito, accion, proyecto) de la primera fila que casa, o None."""
    for metodos, rx, amb, acc in PERMISOS:
        mm = rx.fullmatch(ruta) if metodo in metodos else None
        if mm:
            return amb, acc, (mm.groupdict().get("p") if amb == "P" else None)
    return None


def rol_para(m: equipos.Modelo, login: str, metodo: str, ruta: str, equipos_de_proyecto: dict) -> tuple[str | None, str | None]:
    """(rol efectivo, accion). Proyecto que aun no existe (alta): ambito G, como dice la matriz."""
    r = regla(metodo, ruta)
    if not r:
        return None, None
    amb, acc, pid = r
    if amb == "P" and pid in equipos_de_proyecto:
        return equipos.rol_proyecto(m, login, equipos_de_proyecto[pid]), acc
    return equipos.rol_global(m, login), acc


def permitido(m: equipos.Modelo, login: str | None, metodo: str, ruta: str, equipos_de_proyecto: dict,
              rol_fijo: str | None = None) -> bool:
    """Pura. `rol_fijo` es para el token de servicio del agente (rol `dev` en todo, nunca `lead`)."""
    rol, acc = rol_para(m, login or "", metodo, ruta, equipos_de_proyecto)
    if acc is None:
        return False
    return equipos.puede(rol_fijo if rol_fijo else rol, acc)
