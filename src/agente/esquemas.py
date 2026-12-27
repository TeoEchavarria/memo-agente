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
        # Resumen estructurado (opcional): lo usa la pantalla y la descripcion del PR; la prosa de `mensaje` queda como detalle.
        "tema": {"type": "string", "maxLength": 60},
        "resumen": {"type": "string", "maxLength": 140},
        "cambios": {"type": "array", "maxItems": 6, "items": {"type": "string", "maxLength": 160}},
        "supuestos": {"type": "array", "maxItems": 5, "items": {"type": "string", "maxLength": 200}},
        "avisos": {"type": "array", "maxItems": 4, "items": {"type": "string", "maxLength": 200}},
        "verificar": {"type": "string", "maxLength": 240},
        "siguientes": {"type": "array", "maxItems": 5, "items": {"type": "string", "maxLength": 200}},
        "accion": {
            "type": "object", "additionalProperties": False, "required": ["tipo", "resumen", "detalle"],
            "properties": {"tipo": {"type": "string"}, "resumen": {"type": "string", "maxLength": 400},
                           "detalle": {"type": "object"}},
        },
    },
}


# --- flujo por proyecto (valorador, subagentes, resolutor, memoria)
ESQUEMA_PLAN = {
    "type": "object", "additionalProperties": False, "required": ["decision", "resumen"],
    "properties": {
        "decision": {"type": "string", "enum": ["preguntar", "simple", "paralelo"]},
        "tema": {"type": "string", "maxLength": 60},
        "resumen": {"type": "string", "minLength": 1, "maxLength": 400},
        "preguntas": {"type": "array", "maxItems": 5, "items": {"type": "string", "maxLength": 400}},
        "riesgo": {"type": "string", "enum": ["bajo", "medio", "alto"]},
        "talla_sugerida": {"type": "string", "enum": ["xs", "s", "m", "l"]},
        "repos": {"type": "array", "maxItems": 8, "items": {"type": "string", "maxLength": 40}},
        "subtareas": {
            "type": "array", "maxItems": 8,
            "items": {"type": "object", "additionalProperties": False, "required": ["id", "objetivo", "archivos"],
                      "properties": {"id": {"type": "string", "pattern": "^[a-z][a-z0-9-]{0,20}$"},
                                     "objetivo": {"type": "string", "maxLength": 600},
                                     "repo": {"type": "string", "maxLength": 40},
                                     "archivos": {"type": "array", "maxItems": 30, "items": {"type": "string", "maxLength": 200}}}},
        },
    },
}

ESQUEMA_SUBTAREA = {
    "type": "object", "additionalProperties": False, "required": ["estado", "resumen"],
    "properties": {
        "estado": {"type": "string", "enum": ["hecha", "bloqueada"]},
        "resumen": {"type": "string", "minLength": 1, "maxLength": 1500},
        "mensajes": {"type": "array", "maxItems": 5,
                     "items": {"type": "object", "additionalProperties": False, "required": ["para", "texto"],
                               "properties": {"para": {"type": "string", "maxLength": 21}, "texto": {"type": "string", "maxLength": 500}}}},
    },
}


# ------------------------------------------------------------------ el mapa del programa (Flows): ver mapa.py
_ANCLA = {"type": "object", "additionalProperties": False, "required": ["repo", "file"],
          "properties": {"repo": {"type": "string", "maxLength": 41}, "file": {"type": "string", "maxLength": 200}, "symbol": {"type": "string", "maxLength": 80}}}
_CAMPOS_PASO = {"id": {"type": "string", "maxLength": 82}, "name": {"type": "string", "maxLength": 48},
                "kind": {"type": "string", "enum": ["start", "step", "decision", "data", "external", "end"]},
                "note": {"type": "string", "maxLength": 220}, "anchors": {"type": "array", "maxItems": 6, "items": _ANCLA}}
_FLECHA = {"type": "object", "additionalProperties": False, "required": ["from", "to"],
           "properties": {"from": {"type": "string"}, "to": {"type": "string"}, "label": {"type": "string", "maxLength": 30}}}


def esquema_mapa(maximo: int) -> dict:
    """Un diagrama completo (el general o el desglose de un paso) de a lo sumo `maximo` pasos."""
    return {"type": "object", "additionalProperties": False, "required": ["steps", "edges"],
            "properties": {"steps": {"type": "array", "minItems": 2, "maxItems": maximo, "items": {
                "type": "object", "additionalProperties": False, "required": ["id", "name", "kind", "note", "anchors"], "properties": _CAMPOS_PASO}},
                "edges": {"type": "array", "maxItems": 24, "items": _FLECHA}}}


ESQUEMA_MAPA_OPS = {
    "type": "object", "additionalProperties": False, "required": ["ops", "summary"],
    "properties": {
        "summary": {"type": "string", "maxLength": 200},
        "ops": {"type": "array", "maxItems": 20, "items": {
            "type": "object", "additionalProperties": False, "required": ["op"],
            "properties": {"op": {"type": "string", "enum": ["step", "remove_step", "edge", "remove_edge"]}, "in": {"type": "string"},
                           "from": {"type": "string"}, "to": {"type": "string"}, "label": {"type": "string", "maxLength": 30}, **_CAMPOS_PASO}}},
    },
}
