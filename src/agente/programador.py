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
from . import jobs as _jobs_mod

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


# ------------------------------------------------------------------ jobs declarativos
def proximo_horario(horarios: list[str], ahora: datetime) -> datetime | None:
    cand = []
    for h in horarios:
        try:
            hh, mm = h.split(":")
            t = hora(int(hh), int(mm))
        except ValueError:
            continue
        for dia in (0, 1):
            c = datetime.combine((ahora + timedelta(days=dia)).date(), t, tzinfo=ahora.tzinfo)
            if c > ahora:
                cand.append(c)
    return min(cand) if cand else None


def bucle_jobs(cfg: Config, api: MemoAPI, pol: Politica, dormir=time.sleep, ahora_fn=None, vueltas: int | None = None, parar=None) -> None:
    """Vive para siempre: cada `poll_segundos` revisa que job toca (cron de su `schedule`, horarios de Memo o 'Run now')."""
    from . import cartografo, declaracion, runner
    tz = ZoneInfo(cfg.zona)
    ahora_fn = ahora_fn or (lambda: datetime.now(tz))
    estado = runner.Estado(cfg)
    if parar is not None:                                  # el bucle permanente: lo que quedo "Running" de antes ya no corre
        cerrados = estado.cerrar_huerfanos()
        if cerrados:
            log.warning("%d run(s) interrumpidos por un reinicio se marcaron como fallidos", cerrados)
    n = 0
    while vueltas is None or n < vueltas:
        n += 1
        try:
            ahora = ahora_fn()
            todos, rotos = declaracion.cargar_jobs(cfg.ajustes_dir, cfg.config_dir)
            validos = {j.clave: j for j in todos if not j.errores}
            if parar is not None:                                  # el bucle permanente: la pantalla ve lo ultimo de cada fuente sin esperar a que corra el job
                _sincronizar_fuentes(cfg)
            reanudar = reanudar_si_libre(cfg, api)                 # lo que quedo en cola por un tope sigue solo en cuanto se libera
            ctx = runner.Ctx(cfg, api, pol, estado, validos)
            if reanudar and "memo_agent" in validos:
                runner.correr_job(ctx, validos["memo_agent"], "manual")
            horarios = None
            for j in todos:
                reg = estado.job(j.clave)
                reg.update(nombre=j.nombre, pausado=j.pausado, errores=j.errores, avisos=j.avisos, proximo=None)
                if j.clave not in validos:
                    continue
                if _jobs_mod.es_de_memo(j):
                    horarios = api.config()["config"].get("horarios", []) if horarios is None else horarios
                    pr = proximo_horario(horarios, ahora)
                else:
                    pr = _proximo_cron(j, ahora, tz)
                reg["proximo"] = None if (pr is None or j.pausado) else pr.isoformat()
            for pid, ped in declaracion.pedidos(cfg.ajustes_dir):                   # Run now (aunque este en pausa)
                if pid in estado.datos["atendidos"]:
                    continue
                estado.datos["atendidos"].append(pid)
                estado.guardar()
                if ped.get("sync"):                                                # solo poner al dia las fuentes (el Refresh de la interfaz)
                    if parar is not None:
                        _sincronizar_fuentes(cfg)
                    continue
                if ped.get("flow"):                                                # Build map / Break down de la pestaña Flows
                    cartografo.atender(cfg, api, pol, pid, ped)
                    continue
                clave = str(ped.get("job", ""))
                if clave in validos:
                    log.info("Run now: %s%s", clave, f" (task {ped['task']})" if ped.get("task") else "")
                    runner.correr_job(ctx, validos[clave], "manual", ped.get("parameters") or None, solo=ped.get("task") or None)
            for j in validos.values():
                if j.pausado:
                    continue
                _atender(ctx, j, ahora, tz, api, horarios, estado)
            estado.guardar()
        except Exception as e:  # noqa: BLE001 - el bucle no debe morir por un fallo de red
            log.warning("vuelta fallida: %s", e)
        _latido(cfg)
        if parar is None:
            dormir(cfg.poll_segundos)
        else:
            for _ in range(max(1, cfg.poll_segundos // 5)):                        # asi un cambio en la interfaz se nota en segundos
                dormir(5)
                if parar():
                    return
                if _pedido_nuevo(cfg, estado) or (cfg.workdir / "reanudar.json").is_file():       # una respuesta desde la pantalla (o Run now, o una reanudacion) no espera
                    break


def reanudar_si_libre(cfg: Config, api) -> bool:
    """True si una corrida se corto por un tope (tokens por hora/dia o el limite del plan de Claude, o el Autopilot pidio seguir) y ahora el agente ya puede
    trabajar: el bucle lanza entonces UNA corrida que retoma todo lo que quedo en cola. Sin intervencion tuya. La marca vive en /work (el agente no escribe en /ajustes)."""
    marca = cfg.workdir / "reanudar.json"
    try:
        if not marca.is_file() or not api.config().get("permitido", True):
            return False
        motivo = json.loads(marca.read_text(encoding="utf-8")).get("motivo", "")
        marca.unlink(missing_ok=True)
        log.info("tope liberado (%s): se retoma lo que estaba en cola", motivo)
        return True
    except Exception as e:  # noqa: BLE001 - reanudar es un extra: nunca rompe la vuelta
        log.warning("no pude reanudar: %s", e)
        return False


def _sincronizar_fuentes(cfg: Config) -> None:
    """Pone al dia el almacen local de cada fuente directa (Google Tasks, GitHub Projects, Azure DevOps): lo que ves en la pantalla sale de ahi. No corre el
    job ni gasta tokens: solo lee las fuentes y aplica lo que ya hiciste (validar, responder, mover a Ready). Un fallo queda en la tarjeta de esa fuente."""
    from . import fuentes
    try:
        lista = fuentes.cargar(cfg).lista
    except Exception as e:  # noqa: BLE001
        log.warning("no pude cargar las fuentes: %s", e)
        return
    for f in lista:
        if not hasattr(f, "sincronizar"):
            continue
        try:
            f.sincronizar()
            if hasattr(f, "vigilar_conflictos"):                                   # un PR entregado con merge conflict vuelve a la cola para resolverse en su rama
                f.vigilar_conflictos()
            if hasattr(f, "vigilar_dependencias"):                                 # se fusiono lo que otro ticket esperaba (`Depends on #12`): ya puede empezar
                f.vigilar_dependencias()
        except Exception as e:  # noqa: BLE001 - el error ya queda en la fuente; las demas siguen
            log.warning("no pude sincronizar %s: %s", getattr(f, "id", "?"), e)
    _sincronizar_config(cfg)
    _sincronizar_mapas(cfg)


def _sincronizar_mapas(cfg: Config) -> None:
    """Los PR fusionados o cerrados pasan al mapa de cada programa, y se marca lo que cambio por fuera del agente. Sin tokens."""
    from . import cartografo, flujo
    try:
        cartografo.poner_al_dia(cfg, lambda p: flujo._token(cfg, p))
    except Exception as e:  # noqa: BLE001
        log.warning("no pude poner al dia los mapas: %s", e)


def _sincronizar_config(cfg: Config) -> None:
    """Pone al dia lo que manda el `.memo-agente.yml` de cada proyecto (cache en /work/config-repo). Con ETag casi no cuesta; un fallo queda en la cache, no tumba la vuelta."""
    from . import configrepo, flujo, proyectos
    try:
        ps = proyectos.cargar_proyectos(cfg.config_dir, cfg.ajustes_dir, cfg.workdir)
        configrepo.sincronizar(cfg.workdir, ps, lambda p: flujo._token(cfg, p))
    except Exception as e:  # noqa: BLE001
        log.warning("no pude sincronizar la configuracion de los proyectos: %s", e)


def _pedido_nuevo(cfg: Config, estado) -> bool:
    """Hay un pedido de corrida (Run now, respuesta desde la pantalla) que aun no se atendio."""
    from . import declaracion
    try:
        return any(pid not in estado.datos["atendidos"] for pid, _ in declaracion.pedidos(cfg.ajustes_dir))
    except OSError:
        return False


def _proximo_cron(j, ahora: datetime, tz: ZoneInfo):
    from . import jobs as J
    return J.proximo_disparo(j.cron, ZoneInfo(j.zona), ahora) if j.cron else None


def _atender(ctx, j, ahora: datetime, tz: ZoneInfo, api: MemoAPI, horarios, estado) -> None:
    from . import jobs as J, runner
    ultimo = estado.ultimo_disparo(j.clave)
    if _jobs_mod.es_de_memo(j):
        if ultimo is None:
            estado.job(j.clave)["ultimo_disparo"] = ahora.isoformat()               # primer arranque: no dispara por horarios del pasado
            return
        slot = toca_correr(horarios or [], ahora, ultimo)
        if slot:
            log.info("toca el horario %s de %s", slot.strftime("%H:%M"), j.clave)
            r = runner.correr_job(ctx, j, "programada")
            if not r["reintentar"]:
                estado.job(j.clave)["ultimo_disparo"] = ahora.isoformat()
        elif api.pedido():
            log.info("pedido manual (Ejecutar ahora)")
            runner.correr_job(ctx, j, "manual")
        return
    if j.cron is None:
        return                                                                    # sin schedule: solo corre con Run now o desde otro job
    if ultimo is None:
        estado.job(j.clave)["ultimo_disparo"] = ahora.isoformat()
        return
    ult = J.ultimo_disparo(j.cron, ZoneInfo(j.zona), ahora)
    if ult and ult > ultimo:
        log.info("toca el cron de %s", j.clave)
        r = runner.correr_job(ctx, j, "programada")
        if not r["reintentar"]:
            estado.job(j.clave)["ultimo_disparo"] = ahora.isoformat()
