"""Cuando despertar: horarios fijos (con recuperacion si el equipo estaba apagado) y 'Ejecutar ahora'."""
from __future__ import annotations

import json
import logging
import time
from datetime import datetime, time as hora, timedelta
from zoneinfo import ZoneInfo

from .api import MemoAPI
from .config import Config, Politica
from . import corrida

log = logging.getLogger("agente.programador")


def ultimo_horario(horarios: list[str], ahora: datetime) -> datetime | None:
    """El horario mas reciente que ya paso (hoy o ayer); None si no hay horarios validos."""
    candidatos = []
    for h in horarios:
        try:
            hh, mm = h.split(":")
            t = hora(int(hh), int(mm))
        except ValueError:
            continue
        for dia in (0, 1):
            c = datetime.combine((ahora - timedelta(days=dia)).date(), t, tzinfo=ahora.tzinfo)
            if c <= ahora:
                candidatos.append(c)
    return max(candidatos) if candidatos else None


def toca_correr(horarios: list[str], ahora: datetime, ultimo_disparo: datetime | None) -> datetime | None:
    """Devuelve el horario que toca atender, o None. Si el equipo estuvo apagado y se perdio uno,
    corre UNA vez al volver (no una por cada horario perdido)."""
    ult = ultimo_horario(horarios, ahora)
    if ult is None:
        return None
    if ultimo_disparo is not None and ultimo_disparo >= ult:
        return None
    return ult


def _leer(cfg: Config) -> datetime | None:
    try:
        s = json.loads(cfg.estado_path.read_text(encoding="utf-8")).get("ultimo_disparo")
        return datetime.fromisoformat(s) if s else None
    except (OSError, ValueError):
        return None


def _escribir(cfg: Config, cuando: datetime) -> None:
    try:
        est = json.loads(cfg.estado_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        est = {}
    est["ultimo_disparo"] = cuando.isoformat()
    cfg.workdir.mkdir(parents=True, exist_ok=True)
    cfg.estado_path.write_text(json.dumps(est), encoding="utf-8")


def _latido(cfg: Config) -> None:
    """Marca de vida para el healthcheck de Docker."""
    try:
        cfg.workdir.mkdir(parents=True, exist_ok=True)
        (cfg.workdir / "latido").touch()
    except OSError:
        pass


def bucle(cfg: Config, api: MemoAPI, pol: Politica, dormir=time.sleep, ahora_fn=None, vueltas: int | None = None) -> None:
    """Vive para siempre: cada `poll_segundos` mira si toca un horario o hay un pedido manual."""
    tz = ZoneInfo(cfg.zona)
    ahora_fn = ahora_fn or (lambda: datetime.now(tz))
    if _leer(cfg) is None:
        _escribir(cfg, ahora_fn())      # primer arranque: no dispara por horarios del pasado
    n = 0
    while vueltas is None or n < vueltas:
        n += 1
        try:
            ahora = ahora_fn()
            horarios = api.config()["config"].get("horarios", [])
            slot = toca_correr(horarios, ahora, _leer(cfg))
            if slot:
                log.info("toca el horario %s", slot.strftime("%H:%M"))
                r = corrida.correr(cfg, api, pol, "programada")
                if r["estado"] != "omitida":    # si el tope la nego, el horario sigue pendiente y se reintenta
                    _escribir(cfg, ahora)
            elif api.pedido():
                log.info("pedido manual (Ejecutar ahora)")
                corrida.correr(cfg, api, pol, "manual")
        except Exception as e:  # noqa: BLE001 - el bucle no debe morir por un fallo de red
            log.warning("vuelta fallida: %s", e)
        _latido(cfg)
        dormir(cfg.poll_segundos)
