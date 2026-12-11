"""Maquina de estados y notas de una tarea, comunes a las fuentes directas (la de Google Tasks de Memo, sin Mongo)."""
from __future__ import annotations

import re

ESTADOS = ("nueva", "respondida", "espera_usuario", "necesita_ok", "aprobada", "rechazada", "hecha", "ya_esta")
ABIERTOS = ("nueva", "respondida", "espera_usuario", "necesita_ok", "aprobada", "rechazada")
CERRADOS = ("hecha", "ya_esta")
PARA_EL_AGENTE = ("nueva", "respondida", "aprobada", "rechazada")
RESULTADOS = ("hecha", "ya_esta", "espera_usuario", "necesita_ok")      # lo unico que el agente puede reportar
MARCA = "--- Claude ---"
RESPUESTA = "--- Tu respuesta ---"
_RX = re.compile(r"(?:^|\n)--- Claude ---\n?")
MAX_NOTAS = 8000
SI = {"si", "sí", "ok", "dale", "aprobado", "aprobar", "apruebo", "adelante", "yes", "y", "listo"}
NO = {"no", "rechazo", "rechazar", "rechazado", "cancela", "cancelar", "nop"}


def partir_notas(notas: str | None) -> tuple[str, str]:
    """(lo tuyo, lo del agente). Google recorta espacios: la marca puede estar al principio."""
    notas = notas or ""
    m = _RX.search(notas)
    if not m:
        return notas.strip(), ""
    return notas[:m.start()].strip(), notas[m.end():].strip()


def unir_notas(propias: str, agente: str) -> str:
    propias = (propias or "").strip()
    return ((propias + "\n\n" if propias else "") + MARCA + "\n" + (agente or "").strip()).strip()[:MAX_NOTAS]


def resumen_de(mensaje: str) -> str:
    return (mensaje.strip().splitlines() or [""])[0][:300]


def decision_de(texto: str) -> bool | None:
    """True = aprobar, False = rechazar, None = no se entiende (NUNCA aprueba)."""
    palabras = re.findall(r"[\wáéíóúñ]+", (texto or "").lower())
    if not palabras:
        return None
    return True if palabras[0] in SI else False if palabras[0] in NO else None


def respuesta_de(notas: str | None, pregunta: str) -> str:
    """Lo que escribiste en la tarea pendiente: lo de despues de la marca, o las notas menos la pregunta."""
    notas = notas or ""
    if RESPUESTA in notas:
        return notas.split(RESPUESTA, 1)[1].strip()
    return notas.replace(pregunta, "").strip() if pregunta and pregunta in notas else ""
