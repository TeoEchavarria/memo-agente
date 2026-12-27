"""Estado local de las fuentes directas: presupuesto por hora/dia, horarios y el almacen de tareas.

Todo en archivos JSON con escritura atomica: la interfaz (que monta /work de solo lectura) los lee sin tocar nada.
`agente-config.json` vive en /ajustes (lo edita la interfaz); el registro de corridas y las tareas, en /work (lo escribe el agente)."""
from __future__ import annotations

import json
import os
import threading
import time
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .base import TopeAgotado

_cerrojo = threading.RLock()
DEFECTO = {"horarios": ["08:00", "18:00"], "tokens_hora": 400_000, "tokens_dia": 1_500_000, "usd_corrida": 2.0, "tickets_a_la_vez": 2, "activo": True}
MAX_CORRIDAS = 500


def leer_json(ruta: Path, defecto):
    try:
        return json.loads(ruta.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return defecto


def escribir_json(ruta: Path, datos) -> None:
    ruta.parent.mkdir(parents=True, exist_ok=True)
    tmp = ruta.with_name(ruta.name + f".{os.getpid()}-{threading.get_ident()}.tmp")
    tmp.write_text(json.dumps(datos, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, ruta)


def _utc() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def ahora() -> str:
    return _utc().isoformat(timespec="seconds")


_VIVO: dict = {}                      # fuente -> (cuando, lo que se leyo en vivo): memoria del proceso de la interfaz
VIVO_MAX = 900                        # segundos: pasado esto se vuelve a lo guardado


def recordar_vivo(clave: str, datos) -> None:
    """La interfaz monta /work de solo lectura: lo que lee EN VIVO en un Refresh no puede guardarlo. Lo recuerda en memoria para que la lectura
    automatica de los 15 s siguientes no vuelva a lo viejo mientras el agente (ocupado en una corrida) aun no ha sincronizado su almacen."""
    _VIVO[clave] = (time.time(), datos)


def vivo_vigente(clave: str, meta: dict):
    """Lo ultimo leido en vivo, si es mas reciente que la ultima sincronizacion del agente y no es muy viejo; si no, None (manda el almacen)."""
    v = _VIVO.get(clave)
    if not v or time.time() - v[0] > VIVO_MAX:
        return None
    try:                                                   # `ahora()` es UTC sin zona
        sinc = datetime.fromisoformat(str(meta.get("sincronizado"))).replace(tzinfo=timezone.utc).timestamp()
    except (TypeError, ValueError):
        return v[1]
    return None if sinc >= v[0] else v[1]


def _ruta_limite(workdir: Path) -> Path:
    return Path(workdir) / "limite-plan.json"


def marcar_limite_plan(workdir: Path, hasta: str, mensaje: str = "") -> None:
    """El plan de Claude llego a su limite: el agente no corre hasta `hasta` (UTC sin zona). Comparte archivo con `limite_plan.py` (E4: la otra instancia lo adopta del tablero)."""
    from .. import limite_plan as lp
    dt = lp._leer_ts(hasta)
    if dt:
        lp.marcar_limite_plan(workdir, dt)


def limite_plan(workdir: Path) -> dict | None:
    from .. import limite_plan as lp
    return lp.activo(workdir)

COSTES = "costes.jsonl"
DIAS_COSTES = 90


def hace(horas: float) -> str:
    return (_utc() - timedelta(hours=horas)).isoformat(timespec="seconds")


def anotar_coste(workdir: Path, tarea_id: str, owner: str | None, proyecto: str | None, usd: float, fecha: str | None = None,
                 equipo: str | None = None) -> None:
    """C4: una linea por tarea trabajada en `/work/costes.jsonl`; se recorta a 90 dias en cada escritura.
    C6: `equipo` = equipo dueno fijado al EMPEZAR la tarea (R4–R6); no cambia aunque luego se reordene el proyecto."""
    ruta = Path(workdir) / COSTES
    fila = {"tarea_id": str(tarea_id), "owner": owner or None, "proyecto": proyecto or None, "usd": round(float(usd or 0), 4),
            "fecha": fecha or ahora(), "equipo": equipo or None}
    corte = (_utc() - timedelta(days=DIAS_COSTES)).isoformat(timespec="seconds")
    with _cerrojo:
        filas = [f for f in leer_costes(workdir) if f.get("fecha", "") >= corte] + [fila]
        ruta.parent.mkdir(parents=True, exist_ok=True)
        tmp = ruta.with_name(ruta.name + f".{os.getpid()}-{threading.get_ident()}.tmp")
        tmp.write_text("".join(json.dumps(f, ensure_ascii=False) + "\n" for f in filas), encoding="utf-8")
        os.replace(tmp, ruta)


def leer_costes(workdir: Path, desde: str | None = None) -> list[dict]:
    """Filas del historial con `fecha >= desde` (ISO). Lineas dañadas se ignoran."""
    try:
        lineas = (Path(workdir) / COSTES).read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    out = []
    for ln in lineas:
        try:
            f = json.loads(ln)
        except ValueError:
            continue
        if isinstance(f, dict) and (not desde or str(f.get("fecha", "")) >= desde):
            out.append(f)
    return out


class Local:
    """Presupuesto y horarios del agente cuando las tareas no vienen de Memo."""

    def __init__(self, workdir: Path, ajustes_dir: Path):
        self.workdir, self.ajustes_dir = Path(workdir), Path(ajustes_dir)
        self.ruta_corridas = Path(workdir) / "corridas.json"
        self.ruta_config = Path(ajustes_dir) / "agente-config.json"

    def consumo_equipo(self, equipo_id: str, horas: float = 24) -> float:
        """C6: USD imputados a un equipo en las ultimas `horas` (de `costes.jsonl`)."""
        from ..equipos import gasto_equipo
        return gasto_equipo(leer_costes(self.workdir, hace(horas)), equipo_id)

    def equipos(self) -> dict[str, dict]:
        """C6: {id: {usd_hoy, tope, restante, permitido, motivo}}. Se suma al global, no lo sustituye."""
        from ..equipos import cargar_equipos, estado_presupuestos
        desde = hace(24)
        return estado_presupuestos(cargar_equipos(self.ajustes_dir), leer_costes(self.workdir, desde), desde)

    def config(self) -> dict:
        cfg = {**DEFECTO, **{k: v for k, v in leer_json(self.ruta_config, {}).items() if k in DEFECTO}}
        uso = self._consumo()
        motivo = ""
        plan = limite_plan(self.ruta_corridas.parent)
        if not cfg["activo"]:
            motivo = "el agente esta pausado"
        elif plan:
            motivo = "limite del plan de Claude alcanzado"
        elif cfg["tokens_hora"] and uso["ultima_hora"]["tokens"] >= cfg["tokens_hora"]:
            motivo = "tope de tokens por hora alcanzado"
        elif cfg["tokens_dia"] and uso["ultimas_24h"]["tokens"] >= cfg["tokens_dia"]:
            motivo = "tope de tokens por dia alcanzado"
        return {"config": cfg, "ultima_hora": uso["ultima_hora"], "ultimas_24h": uso["ultimas_24h"], "permitido": not motivo, "motivo": motivo,
                "reanuda": (plan["hasta"] + "+00:00" if plan else self._reanuda_en(cfg, motivo)) if motivo and cfg["activo"] else None,
                "plan": {"hasta": plan["hasta"] + "+00:00", "mensaje": plan.get("mensaje", "")} if plan else None,
                "equipos": self.equipos()}

    def _reanuda_en(self, cfg: dict, motivo: str) -> str | None:
        """Cuando el tope vuelve a dar paso SIN tocar nada: el momento en que las corridas mas viejas salen de la ventana (1 h o 24 h) y lo gastado baja del tope."""
        horas, tope = (1, cfg["tokens_hora"]) if "hora" in motivo else (24, cfg["tokens_dia"])
        desde = _utc() - timedelta(hours=horas)
        usadas = sorted((c for c in leer_json(self.ruta_corridas, []) if c.get("inicio", "") >= desde.isoformat(timespec="seconds")), key=lambda c: c.get("inicio", ""))
        resto = sum(int(c.get("tokens", 0)) for c in usadas)
        for c in usadas:
            resto -= int(c.get("tokens", 0))
            if resto < tope:
                try:
                    return (datetime.fromisoformat(c["inicio"]) + timedelta(hours=horas)).isoformat(timespec="seconds") + "+00:00"
                except (KeyError, ValueError):
                    return None
        return None

    def _consumo(self) -> dict:
        corridas = leer_json(self.ruta_corridas, [])
        out = {}
        for nombre, horas in (("ultima_hora", 1), ("ultimas_24h", 24)):
            desde = (_utc() - timedelta(hours=horas)).isoformat(timespec="seconds")
            usadas = [c for c in corridas if c.get("inicio", "") >= desde]
            out[nombre] = {"tokens": sum(int(c.get("tokens", 0)) for c in usadas), "usd": round(sum(float(c.get("usd", 0)) for c in usadas), 4), "corridas": len(usadas)}
        return out

    def pedido(self) -> bool:
        return False        # "Ejecutar ahora" es el Run now del job memo_agent: ya lo atiende el bucle de jobs

    def iniciar_corrida(self, disparador: str) -> dict:
        c = self.config()
        if not c["permitido"]:
            raise TopeAgotado(c["motivo"])
        cid = uuid.uuid4().hex[:12]
        with _cerrojo:
            corridas = leer_json(self.ruta_corridas, [])
            corridas.append({"id": cid, "inicio": ahora(), "disparador": disparador, "estado": "en_curso", "tokens": 0, "usd": 0.0})
            escribir_json(self.ruta_corridas, corridas[-MAX_CORRIDAS:])
        return {"corrida_id": cid, "usd_corrida": float(c["config"]["usd_corrida"]), "tickets_a_la_vez": c["config"]["tickets_a_la_vez"]}

    def cerrar_corrida(self, corrida_id: str, **datos) -> None:
        with _cerrojo:
            corridas = leer_json(self.ruta_corridas, [])
            for c in corridas:
                if c.get("id") == corrida_id:
                    c.update(fin=ahora(), estado=datos.get("estado", "ok"), tokens=int(datos.get("tokens", 0)), usd=float(datos.get("usd", 0)),
                             resumen=str(datos.get("resumen", ""))[:300])
            escribir_json(self.ruta_corridas, corridas)


class Almacen:
    """Tareas y mensajes de UNA fuente: `/work/fuentes/<id>.json` = {"tareas": {id: {...}}, "mensajes": {id: [...]}}."""

    def __init__(self, workdir: Path, fuente_id: str):
        self.ruta = Path(workdir) / "fuentes" / f"{fuente_id}.json"

    def _leer(self) -> dict:
        d = leer_json(self.ruta, {})
        d.setdefault("tareas", {})
        d.setdefault("mensajes", {})
        d.setdefault("meta", {})
        return d

    def tareas(self) -> dict[str, dict]:
        return self._leer()["tareas"]

    def get(self, tid: str) -> dict | None:
        return self.tareas().get(tid)

    def mensajes(self, tid: str) -> list[dict]:
        return self._leer()["mensajes"].get(tid, [])

    def meta(self) -> dict:
        return self._leer()["meta"]

    def modificar(self, fn) -> None:
        """Lee-modifica-escribe bajo cerrojo: `fn(datos)` cambia el dict en su sitio."""
        with _cerrojo:
            d = self._leer()
            fn(d)
            escribir_json(self.ruta, d)

    def poner(self, tid: str, **campos) -> None:
        def f(d):
            d["tareas"].setdefault(tid, {"id": tid, "creado": ahora(), "intentos": 0, "estado": "nueva"}).update(campos, actualizado=ahora())
        self.modificar(f)

    def mensaje(self, tid: str, rol: str, texto: str, **extra) -> None:
        self.modificar(lambda d: d["mensajes"].setdefault(tid, []).append({"rol": rol, "texto": texto, "creado": ahora(), **extra}))

    def marcar(self, ids: list[str], **campos) -> None:
        """Pone campos a varias tareas SIN tocar `actualizado` (que ordena las cerradas recientes)."""
        def f(d):
            for i in ids:
                if i in d["tareas"]:
                    d["tareas"][i].update(campos)
        self.modificar(f)

    def quitar(self, ids: list[str]) -> None:
        def f(d):
            for i in ids:
                d["tareas"].pop(i, None)
                d["mensajes"].pop(i, None)
        self.modificar(f)
