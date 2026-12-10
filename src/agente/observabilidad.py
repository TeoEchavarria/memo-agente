"""Registra cada llamada a `claude -p` como una corrida de MLflow (tokens, USD, duracion, estado).

Es OPCIONAL y nunca rompe al agente: sin `MLFLOW_TRACKING_URI`, sin la libreria o con el servidor caido
simplemente no hace nada. Usamos el cliente de tracking de MLflow (Apache-2.0, https://github.com/mlflow/mlflow)
y no su plugin de Claude Code: el agente corre `claude -p` con `--setting-sources ""`, que desactiva plugins y hooks.
"""
from __future__ import annotations

import contextlib
import contextvars
import logging
from typing import Any

from .config import Config
from .ejecutor import Salida

log = logging.getLogger("agente.observabilidad")


_ETIQUETAS: contextvars.ContextVar[dict] = contextvars.ContextVar("etiquetas_job", default={})


@contextlib.contextmanager
def contexto(**etiquetas: str):
    """Todo lo que se registre dentro lleva estas etiquetas (job, job_run, task_key)."""
    token = _ETIQUETAS.set({**_ETIQUETAS.get(), **etiquetas})
    try:
        yield
    finally:
        _ETIQUETAS.reset(token)


def _cliente_mlflow(uri: str, experimento: str) -> Any:
    import mlflow           # import tardio: la libreria es opcional
    mlflow.set_tracking_uri(uri)
    mlflow.set_experiment(experimento)
    return mlflow


def registrar(cfg: Config, tarea: dict, modo: str, s: Salida, *, cliente: Any = None) -> bool:
    """Devuelve True si quedo registrada. `modo`: triaje | preparar | ejecutar."""
    if not cfg.mlflow_uri:
        return False
    try:
        m = cliente if cliente is not None else _cliente_mlflow(cfg.mlflow_uri, cfg.mlflow_experimento)
        with m.start_run(run_name=f"{modo}: {str(tarea.get('titulo', ''))[:50]}"):
            m.set_tags({"job": "memo_agent", **_ETIQUETAS.get()})
            m.set_tags({"tarea_id": str(tarea.get("id", "")), "modo": modo,
                        "estado_tarea": str(tarea.get("estado", "")), "sesion": s.sesion,
                        "resultado": "error" if s.error else "ok"})
            if s.error:
                m.set_tag("error", s.error[:250])
            m.log_metrics({"tokens": s.tokens, "tokens_cache_lectura": s.tokens_cache_lectura, "usd": s.usd,
                           "duracion_s": s.duracion_ms / 1000, "turnos": s.turnos})
        return True
    except ImportError:
        log.warning("MLFLOW_TRACKING_URI esta definida pero falta el cliente: construye con OBS=1")
        return False
    except Exception as e:  # noqa: BLE001 - observar nunca debe tumbar el trabajo
        log.warning("no pude registrar en MLflow: %s", e)
        return False
