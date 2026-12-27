"""E4: limite del plan (la suscripcion de Claude) compartido entre instancias.

Las dos instancias usan la misma suscripcion: si una llega al limite (5 horas o semanal), la otra fallara igual. Por eso:
- `detectar(texto)` reconoce el aviso de `claude` y saca la hora del reinicio.
- `marcar_limite_plan(workdir, hasta)` lo guarda en `limite-plan.json`; mientras siga vigente el ejecutor no llama a Claude.
- Con un tablero compartido se publica una marca `<!-- memo-agente:plan-limit hasta=<utc> id=<AGENTE_ID> -->` y la otra
  instancia la adopta al sincronizar (`adoptar`). Pasada la hora, ambas retoman solas (la corrida omitida se reintenta)."""
from __future__ import annotations

import json
import logging
import os
import re
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

log = logging.getLogger("agente.limite_plan")
ARCHIVO = "limite-plan.json"
ETIQUETA = "Paused · plan limit"
SIN_HORA_MINUTOS = 60                   # el aviso no dice cuando se reinicia: se vuelve a probar en una hora
MARCA_RE = re.compile(r"<!-- memo-agente:plan-limit hasta=(\S+) id=(\S+) -->")
_AVISO = re.compile(r"(usage|session|weekly|5-hour|plan)[^\n]{0,20}limit|limit (reached|exceeded)|hit your limit", re.I)
_EPOCH = re.compile(r"limit reached\|(\d{9,11})", re.I)
_RESETS = re.compile(r"resets?(?: at)?\s+(\d{1,2})(?::(\d{2}))?\s*(am|pm)?(?:\s*\(([A-Za-z_]+/[A-Za-z_]+|UTC)\))?", re.I)


def _utc() -> datetime:
    """Hora UTC (los tests la sustituyen)."""
    return datetime.now(timezone.utc)


def _ts(d: datetime) -> str:
    return d.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _leer_ts(s: str | None) -> datetime | None:
    try:
        d = datetime.fromisoformat(str(s).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


def detectar(texto: str | None) -> datetime | None:
    """La hora (UTC) del reinicio si `texto` es el aviso de limite del plan; None si es otro error."""
    t = texto or ""
    m = _EPOCH.search(t)
    if m:
        return datetime.fromtimestamp(int(m.group(1)), timezone.utc)
    if not _AVISO.search(t):
        return None
    ahora = _utc()
    r = _RESETS.search(t)
    if r:
        h, mi, ap, zona = int(r.group(1)), int(r.group(2) or 0), (r.group(3) or "").lower(), r.group(4)
        h = h % 12 + (12 if ap == "pm" else 0) if ap else h
        try:
            tz = ZoneInfo(zona) if zona and zona != "UTC" else timezone.utc
        except Exception:  # noqa: BLE001 - zona desconocida: UTC
            tz = timezone.utc
        if h < 24 and mi < 60:
            local = ahora.astimezone(tz)
            cand = local.replace(hour=h, minute=mi, second=0, microsecond=0)
            if cand <= local:
                cand += timedelta(days=1)
            return cand.astimezone(timezone.utc)
    return ahora + timedelta(minutes=SIN_HORA_MINUTOS)


def _ruta(workdir) -> Path:
    return Path(workdir) / ARCHIVO


def leer(workdir) -> dict:
    try:
        d = json.loads(_ruta(workdir).read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def activo(workdir) -> dict | None:
    """El limite vigente `{hasta, id, origen, publicar}` o None (si ya paso la hora, se ignora)."""
    d = leer(workdir)
    hasta = _leer_ts(d.get("hasta"))
    return d if hasta and hasta > _utc() else None


def marcar_limite_plan(workdir, hasta: datetime, agente: str | None = None, origen: str = "local") -> dict:
    """Guarda el limite. Si ya hay uno vigente mas tardio, se conserva ese (dos avisos no se pisan).
    `origen` = `local` (lo vio esta instancia: hay que publicarlo) o `tablero` (adoptado de la otra)."""
    if agente is None:
        from . import equipos
        agente = equipos.agente_id()
    previo = activo(workdir)
    if previo and _leer_ts(previo["hasta"]) >= hasta:
        return previo
    d = {"hasta": _ts(hasta), "id": agente, "origen": origen, "publicar": origen == "local", "marcado": _ts(_utc())}
    ruta = _ruta(workdir)
    try:
        ruta.parent.mkdir(parents=True, exist_ok=True)
        tmp = ruta.with_suffix(f".{os.getpid()}-{threading.get_ident()}.tmp")
        tmp.write_text(json.dumps(d), encoding="utf-8")
        os.replace(tmp, ruta)
        log.warning("plan limit until %s (%s, %s)", d["hasta"], agente, origen)
    except OSError as e:
        log.warning("no pude guardar el limite del plan: %s", e)
    return d


def publicado(workdir) -> None:
    d = leer(workdir)
    if d.get("publicar"):
        d["publicar"] = False
        try:
            _ruta(workdir).write_text(json.dumps(d), encoding="utf-8")
        except OSError as e:
            log.warning("no pude actualizar el limite del plan: %s", e)


def marca(hasta: str, agente: str) -> str:
    return f"<!-- memo-agente:plan-limit hasta={hasta} id={agente} -->"


def de_comentarios(comentarios) -> dict | None:
    """El limite vigente mas tardio publicado en los comentarios `{hasta, id}`; los caducados se ignoran."""
    ahora, mejor = _utc(), None
    for c in comentarios or []:
        for h, aid in MARCA_RE.findall(c.get("texto") or ""):
            d = _leer_ts(h)
            if d and d > ahora and (mejor is None or d > mejor[0]):
                mejor = (d, aid)
    return {"hasta": mejor[0], "id": mejor[1]} if mejor else None


def adoptar(workdir, comentarios) -> dict | None:
    """Aplica en esta instancia el limite que publico la otra (si es mas tardio que el propio)."""
    m = de_comentarios(comentarios)
    if m:
        return marcar_limite_plan(workdir, m["hasta"], m["id"], origen="tablero")
    return None


def estado(workdir) -> dict:
    """Para la interfaz: `{paused, label, until, by}`."""
    d = activo(workdir)
    return {"paused": bool(d), "label": ETIQUETA if d else None, "until": d and d.get("hasta"), "by": d and d.get("id")}
