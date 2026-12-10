"""Esquemas JSON que Claude debe devolver (los valida `claude -p --json-schema`).

El cuestionario tiene la forma de las preguntas de un modelo de decision (Si/No con
probabilidad, Choice, Score) para ir acumulando datos comparables; ver `backend/app/routers/claude.py`.
"""
from __future__ import annotations

NOULS = ["ya_resuelta", "necesita_contexto", "es_ambigua", "requiere_accion_externa", "se_puede_hacer_ahora"]
CATEGORIAS = ["investigar", "redactar", "codigo", "correo", "publicar", "organizar", "consulta", "otro"]
DECISIONES = ["hacer", "preguntar", "avanzar_y_preguntar", "ya_esta"]

_P = {"type": "number", "minimum": 0, "maximum": 1}


def _choice(opciones: list[str]) -> dict:
    return {
        "type": "object", "additionalProperties": False,
        "required": ["opcion", "probabilidades", "confianza"],
        "properties": {
            "opcion": {"type": "string", "enum": opciones},
            "probabilidades": {"type": "object", "additionalProperties": False, "required": opciones,
                               "properties": {o: _P for o in opciones}},
            "confianza": _P,
        },
    }


def _score(niveles: int = 4) -> dict:
    return {
        "type": "object", "additionalProperties": False, "required": ["nivel", "confianza"],
        "properties": {"nivel": {"type": "integer", "minimum": 0, "maximum": niveles - 1}, "confianza": _P},
    }


ESQUEMA_TRIAJE = {
    "type": "object", "additionalProperties": False, "required": ["noul", "choice", "score"],
    "properties": {
        "noul": {"type": "object", "additionalProperties": False, "required": NOULS, "properties": {n: _P for n in NOULS}},
        "choice": {"type": "object", "additionalProperties": False, "required": ["categoria", "decision"],
                   "properties": {"categoria": _choice(CATEGORIAS), "decision": _choice(DECISIONES)}},
        "score": {"type": "object", "additionalProperties": False, "required": ["urgencia", "complejidad"],
                  "properties": {"urgencia": _score(), "complejidad": _score()}},
    },
}

ESQUEMA_RESULTADO = {
    "type": "object", "additionalProperties": False, "required": ["estado", "mensaje", "avance"],
    "properties": {
        "estado": {"type": "string", "enum": ["hecha", "ya_esta", "espera_usuario", "necesita_ok"]},
        "mensaje": {"type": "string", "minLength": 1, "maxLength": 5500},
        "avance": {"type": "boolean"},
        "accion": {
            "type": "object", "additionalProperties": False, "required": ["tipo", "resumen", "detalle"],
            "properties": {"tipo": {"type": "string"}, "resumen": {"type": "string", "maxLength": 400},
                           "detalle": {"type": "object"}},
        },
    },
}
