"""Una corrida: lee las tareas pendientes, las trabaja (dos a la vez, o las que diga `tickets_a_la_vez`) y reporta a la fuente."""
from __future__ import annotations

import functools
import json
import os
import re
import logging
import threading
import time
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from contextlib import contextmanager
from pathlib import Path

import httpx

from . import equipos, eventos, flujo, github, limite_plan, memoria, proyectos, repos, secretos
from .estado import escribir as escribir_conexiones
from .api import MemoAPI, TopeAgotado
from .config import Config, Politica
from .ejecutor import Salida, ejecutar
from .esquemas import ESQUEMA_RESULTADO, ESQUEMA_TRIAJE

log = logging.getLogger("agente.corrida")
MAX_CORTES = 3          # veces que una tarea puede quedar cortada por el presupuesto de la corrida antes de preguntarte (cada una se reintenta sola)
MAX_A_LA_VEZ = 4        # el limite del plan de Claude es uno solo: mas juntos lo agotan antes
RELEER_SEGUNDOS = 60    # con un sitio libre, cada cuanto se mira si entro un ticket nuevo
ADMITE_SEGUNDOS = 1800  # pasado esto la corrida no lee tickets nuevos (una task de confianza tiene 1 h)
MAX_FALLOS = 2          # tras esto se le avisa a Teo en vez de reintentar para siempre


def _tarea_para_prompt(t: dict) -> dict:
    return {"id": t["id"], "titulo": t["titulo"], "notas": t.get("notas", ""), "estado": t["estado"],
            "accion_propuesta": t.get("accion"), **({"owner": t["owner"]} if t.get("owner") else {}),
            "hilo": [{"rol": m["rol"], "texto": m["texto"]} for m in t.get("hilo", [])]}


def prompt_triaje(t: dict) -> str:
    return ("TRIAJE INICIAL (sin herramientas, sin investigar). Con solo lo que ves abajo, contesta el cuestionario "
            "tal como lo sientes a primera vista: probabilidades honestas entre 0 y 1.\n"
            "- noul: probabilidad de que cada afirmación sea cierta. `ya_resuelta`: la tarea ya no requiere trabajo. "
            "`necesita_contexto`: no puedes avanzar sin que Teo te aclare algo. `es_ambigua`: el texto admite varias lecturas. "
            "`requiere_accion_externa`: implica enviar/publicar/compartir/borrar algo hacia afuera. `se_puede_hacer_ahora`: "
            "puedes resolverla con tus herramientas sin más datos.\n"
            "- choice: `categoria` (qué tipo de trabajo es) y `decision` (hacer / preguntar / avanzar_y_preguntar / ya_esta), "
            "con probabilidad para cada opción (suman ~1) y tu confianza.\n"
            "- score: `urgencia` y `complejidad` en niveles 0 a 3, con tu confianza.\n\n"
            f"TAREA:\n{json.dumps(_tarea_para_prompt(t), ensure_ascii=False, indent=2)}")


def prompt_trabajo(t: dict, triaje: dict | None, sol: "proyectos.Solicitud | None" = None) -> str:
    base = f"Trabaja esta tarea y devuelve el resultado.\n\nTAREA:\n{json.dumps(_tarea_para_prompt(t), ensure_ascii=False, indent=2)}\n"
    if sol and sol.proyecto:
        p = sol.proyecto
        base += (f"\nPROYECTO: {p.id} (repo {p.repo}, rama base {p.rama_base}). Talla {sol.talla.upper()}: "
                 "proporciona el esfuerzo a la talla, sin sobre-procesar.\n")
    elif sol and sol.error:
        base += f"\nAVISO: {sol.error}. Pregunta a que proyecto se refiere antes de tocar nada.\n"
    if triaje:
        d = triaje["choice"]["decision"]
        base += f"\nTu triaje inicial inclinaba a '{d['opcion']}' (confianza {d['confianza']:.2f}); es solo una pista, no una orden.\n"
    if t["estado"] == "aprobada":
        base += "\nEsta tarea está APROBADA: ejecuta exactamente la `accion_propuesta` y reporta el resultado (estado `hecha`).\n"
    elif t["estado"] == "rechazada":
        base += "\nEsta tarea fue RECHAZADA: no ejecutes la acción; lee la nota de Teo y propón otra cosa o cierra.\n"
    return base


class _EnTurno:
    """La fuente de tareas vista desde varios hilos: una llamada a la vez. Leer el tablero mientras otro ticket escribe su resultado mezclaria lo viejo con lo
    nuevo (una pregunta recien hecha pareceria ya contestada). Lo largo, que es trabajar, no pasa por aqui."""

    def __init__(self, api):
        self._api, self._cerrojo = api, threading.RLock()

    def __getattr__(self, nombre):
        x = getattr(self._api, nombre)
        if not callable(x):
            return x

        def llamar(*a, **k):
            with self._cerrojo:
                return x(*a, **k)
        return llamar


class _Presupuesto:
    """Lo que queda de los `US$ per run`. Cada ticket aparta lo suyo al empezar, asi dos juntos no pasan el tope."""

    def __init__(self, total: float):
        self.total, self.gastado, self._apartado, self._cerrojo = total, 0.0, {}, threading.Lock()

    def libre(self) -> float:
        with self._cerrojo:
            return self.total - self.gastado - sum(self._apartado.values())

    def apartar(self, tid: str, usd: float) -> None:
        with self._cerrojo:
            self._apartado[tid] = usd

    def ampliar(self, tid: str, hasta: float) -> float:
        """La valoracion subio la talla: crece solo con lo que nadie tiene apartado. Devuelve el tope que le queda."""
        with self._cerrojo:
            suyo = self._apartado.get(tid, 0.0)
            self._apartado[tid] = min(max(hasta, suyo), suyo + max(0.0, self.total - self.gastado - sum(self._apartado.values())))
            return self._apartado[tid]

    def cerrar(self, tid: str, usd: float) -> None:
        with self._cerrojo:
            self._apartado.pop(tid, None)
            self.gastado += usd


def _a_la_vez(corrida: dict) -> int:
    """Cuantos tickets van juntos. Una fuente que no lo dice (Memo) trabaja de uno en uno."""
    try:
        return min(MAX_A_LA_VEZ, max(1, int(corrida.get("tickets_a_la_vez") or 1)))
    except (TypeError, ValueError):
        return 1


def _encaje(cfg: Config, t: dict) -> tuple[bool, float]:
    """(tiene proyecto, lo mas que gasta su talla). Sin proyecto se trabaja de uno en uno: esas tareas comparten carpeta."""
    try:
        sol = proyectos.resolver(t["titulo"], proyectos.cargar_proyectos(cfg.config_dir, cfg.ajustes_dir))
        if sol.proyecto is None and sol.origen_talla == "defecto":          # nadie le puso talla: puede usar lo que quede, como siempre
            return False, float("inf")
        return sol.proyecto is not None, float(proyectos.cargar_tallas(cfg.config_dir)[sol.talla].usd_max)
    except Exception as e:  # noqa: BLE001 - ante la duda, solo
        log.warning("no pude resolver %s: %s", t.get("id"), e)
        return False, float("inf")


class _Cola:
    """Los tickets de una corrida: hasta `a_la_vez` juntos. Los hilos solo trabajan; empezar, llevar la cuenta y decidir si se sigue pasa siempre en el hilo de la
    corrida, asi que los totales y los fallos no necesitan cerrojo."""

    def __init__(self, cfg: Config, api, pol: Politica, sistema: str, cid: str, usd_corrida: float, a_la_vez: int):
        self.cfg, self.pol, self.sistema, self.cid, self.a_la_vez = cfg, pol, sistema, cid, a_la_vez
        self.api = _EnTurno(api) if a_la_vez > 1 else api
        self.presupuesto = _Presupuesto(usd_corrida)
        self.fallos = _leer_fallos(cfg)
        self.tokens = self.cache = 0
        self.usd = 0.0
        self.hechas, self.errores, self.estado, self.plan = [], [], "ok", None
        self.gasto_eq: dict[str, float] = {}
        self.pausados: set[str] = set()
        self.cola: list[dict] = []
        self.vistas: set[str] = set()               # cada ticket corre una sola vez por corrida
        self.activas: dict = {}                     # futuro -> {t, eq, con_proyecto, tope}
        self.parar = False                          # no empieza ninguno mas; los que van, terminan
        self.avisadas: set[str] = set()

    # --- la cola
    def anadir(self, tareas: list[dict]) -> None:
        for t in tareas:
            if t["id"] not in self.vistas:
                self.vistas.add(t["id"])
                self.cola.append(t)

    def releer(self) -> None:
        """Lo que entro al tablero mientras tanto (un ticket nuevo, o uno que esperaba a otro) no espera a que acabe toda la corrida."""
        if self.parar:
            return
        try:
            self.anadir(self.api.pendientes())
        except Exception as e:  # noqa: BLE001 - sin tablero se sigue con lo que ya hay
            log.warning("no pude releer la cola: %s", e)

    def _cortar(self, motivo: str) -> None:
        self.estado, self.parar = "recortada", True
        _marcar_reanudar(self.cfg, motivo)

    def _hay_paso(self) -> bool:
        lim = limite_plan.activo(self.cfg.workdir)       # E4: propio o adoptado del tablero al sincronizar
        if lim:
            _publicar_limite(self.cfg, self.api)
            self.plan = lim["hasta"]
            log.info("limite del plan hasta %s: el resto de la cola espera al reinicio", self.plan)
            self._cortar("limite del plan de Claude")
        elif not _tope_ok(self.api):
            log.info("tope alcanzado a mitad de corrida")
            self._cortar("tope alcanzado a mitad de corrida")
        elif self.presupuesto.gastado >= self.presupuesto.total:
            self._cortar("presupuesto de la corrida agotado: sigue la cola")        # lo que queda en cola continua solo, sin esperar al siguiente horario
        return not self.parar

    def llenar(self, grupo: ThreadPoolExecutor) -> None:
        """Empieza tickets mientras haya sitio."""
        for t in list(self.cola):
            if self.parar or len(self.activas) >= self.a_la_vez or not self._hay_paso():
                return
            con_proyecto, techo = _encaje(self.cfg, t) if self.a_la_vez > 1 else (True, float("inf"))
            if not con_proyecto and any(not a["con_proyecto"] for a in self.activas.values()):
                continue                                 # comparten carpeta: esta espera, las demas siguen
            libre = self.presupuesto.libre()
            if self.activas and libre < min(techo, self.presupuesto.total) - 1e-9:
                self._avisar_presupuesto(t, techo, libre)
                continue                                 # a medias no se empieza: cuando acabe la otra se ve cuanto queda
            eq = _equipo_de(self.cfg, t)                      # C6: fijado al empezar la tarea (R4–R6)
            salto = salto_por_modo(self.cfg, t, eq)           # C7: AGENTE_MODO sombra/personal
            if salto:
                self.cola.remove(t)
                log.info("tarea %s no se trabaja: %s", t.get("id"), salto)
                continue
            apartado_eq = sum(a["tope"] for a in self.activas.values() if a["eq"] == eq)
            est = _estado_equipo(self.cfg, eq, self.gasto_eq.get(eq, 0.0) + apartado_eq)
            if not est["permitido"]:                     # R7: se salta (queda para la siguiente corrida); los demas equipos siguen
                self.cola.remove(t)
                self.estado = "recortada"
                self.pausados.add(est["motivo"])
                log.info("tarea %s pendiente: %s", t.get("id"), est["motivo"])
                continue
            tope = min(libre, techo)
            if est["restante"] is not None:
                tope = min(tope, est["restante"])
            self.cola.remove(t)
            if not _reclamar(self.api, t, self.cid):     # E2: otra instancia lo tiene (reclamo vigente): no se gasta
                continue
            self.presupuesto.apartar(t["id"], tope)
            if self.a_la_vez > 1:
                t = {**t, "ampliar": functools.partial(self.presupuesto.ampliar, t["id"])}
            self.activas[grupo.submit(self._uno, t, tope)] = {"t": t, "eq": eq, "con_proyecto": con_proyecto, "tope": tope}
            if len(self.activas) > 1:
                log.info("%d tickets a la vez", len(self.activas))

    def _avisar_presupuesto(self, t: dict, techo: float, libre: float) -> None:
        if t["id"] not in self.avisadas:
            self.avisadas.add(t["id"])
            eventos.emitir("talla", f"Waits for its turn: it may use up to US${min(techo, self.presupuesto.total):.2f} and this run has US${max(libre, 0):.2f} free. "
                           "Raise “US$ per run” to run them together.", tarea=str(t["titulo"])[:80])

    def _uno(self, t: dict, tope: float) -> dict:
        try:
            with _latiendo(self.api, t["id"]):
                return _trabajar(self.cfg, self.api, self.pol, self.sistema, t, self.cid, tope)
        finally:
            _soltar(self.api, t["id"])

    # --- al terminar uno
    def cerrar(self, futuro) -> None:
        a = self.activas.pop(futuro)
        t, eq = a["t"], a["eq"]
        try:
            r = futuro.result()
        except Exception as e:  # noqa: BLE001 - el otro ticket termina y la corrida se cierra con su gasto
            log.exception("el ticket %s fallo", t["id"])
            self.presupuesto.cerrar(t["id"], 0.0)
            self.estado, self.parar = "error", True
            self.errores.append(str(e)[:200])
            return
        self.presupuesto.cerrar(t["id"], r["usd"])
        self.tokens, self.cache, self.usd = self.tokens + r["tokens"], self.cache + r["cache"], self.usd + r["usd"]
        self.gasto_eq[eq] = self.gasto_eq.get(eq, 0.0) + r["usd"]
        _anotar_coste(self.cfg, t, r, eq)
        if hasattr(self.api, "anotar_gasto"):             # lo que costo cada tarea: el tope de una epica autonoma es la suma de sus hijas
            try:
                self.api.anotar_gasto(t["id"], r["usd"])
            except Exception as e:  # noqa: BLE001 - llevar la cuenta no debe romper la corrida
                log.warning("no pude anotar el gasto de %s: %s", t["id"], e)
        self._anotar_resultado(t, r)

    def _anotar_resultado(self, t: dict, r: dict) -> None:
        cfg, fallos, titulo = self.cfg, self.fallos, t["titulo"][:40]
        if r["error"] and (str(r["error"]).startswith(limite_plan.ETIQUETA) or limite_plan.activo(cfg.workdir)):   # se acabo el cupo del plan: no es culpa de la tarea
            _publicar_limite(cfg, self.api)               # E4: se avisa a la otra instancia; la cola sigue sola tras el reinicio (`reanudar.json`)
            self.errores.append(f"{titulo}: Claude plan limit reached; waiting for the reset")
            self.plan = (limite_plan.activo(cfg.workdir) or {}).get("hasta") or "reset"
            self._cortar("limite del plan de Claude")
            return
        clave_corte = f"{t['id']}#corte"
        if r["error"] and "error_max_budget_usd" in str(r["error"]) and fallos.get(clave_corte, 0) + 1 < MAX_CORTES:
            fallos[clave_corte] = fallos.get(clave_corte, 0) + 1         # se acabo el presupuesto de la corrida a mitad de tarea: NO es un fallo ni una pregunta,
            self.errores.append(f"{titulo}: per-run budget used up; it continues in the next run ({fallos[clave_corte]}/{MAX_CORTES - 1})")
            self.estado = "recortada"                                     # sigue en la siguiente corrida (que se pide sola); solo si se repite varias veces se te pregunta
            _marcar_reanudar(cfg, "presupuesto de la corrida agotado a mitad de tarea")
            return
        fallos.pop(clave_corte, None)
        if r["error"]:
            self.errores.append(f"{titulo}: {r['error']}")
            fallos[t["id"]] = fallos.get(t["id"], 0) + 1
            if fallos[t["id"]] >= MAX_FALLOS:
                _avisar_fallo(self.api, t, self.cid, r["error"])
                fallos.pop(t["id"], None)
        else:
            fallos.pop(t["id"], None)
            self.hechas.append(titulo)

    def vaciar(self) -> None:
        """Trabaja la cola hasta que no quede nada, o haya que parar."""
        t0 = time.monotonic()
        with ThreadPoolExecutor(self.a_la_vez, thread_name_prefix="ticket") as grupo:
            while True:
                self.llenar(grupo)
                if not self.activas:
                    return
                hay_sitio = self.a_la_vez > 1 and len(self.activas) < self.a_la_vez and not self.parar
                listos, _ = wait(self.activas, timeout=RELEER_SEGUNDOS if hay_sitio else None, return_when=FIRST_COMPLETED)
                for f in listos:
                    self.cerrar(f)
                if self.a_la_vez > 1:                    # de uno en uno: la lista de siempre, leida al empezar
                    if time.monotonic() - t0 < ADMITE_SEGUNDOS:
                        self.releer()
                    elif not self.parar and self.cola:   # la task tiene un tiempo maximo: lo que falta sigue en otra corrida, sin cortar un ticket a la mitad
                        self._cortar("la corrida lleva mucho: sigue la cola en otra")


def correr(cfg: Config, api: MemoAPI, pol: Politica, disparador: str) -> dict:
    """Devuelve un resumen. Nunca lanza: un fallo se reporta en la corrida."""
    escribir_conexiones(cfg, pol)        # que la interfaz vea que conexiones hay (solo booleanos)
    lim = limite_plan.activo(cfg.workdir)
    if lim:                              # E4: ni se abre la corrida; se reintenta sola y retoma tras el reinicio
        _publicar_limite(cfg, api)
        log.info("corrida omitida: limite del plan hasta %s", lim["hasta"])
        _marcar_reanudar(cfg, "limite del plan de Claude")
        return {"estado": "omitida", "motivo": f"{limite_plan.ETIQUETA} until {lim['hasta']}"}
    try:
        corrida = api.iniciar_corrida(disparador)
    except TopeAgotado as e:
        log.info("corrida omitida: %s", e)
        _marcar_reanudar(cfg, str(e))
        return {"estado": "omitida", "motivo": str(e)}
    cid = corrida["corrida_id"]
    sistema = (cfg.prompts_dir / "sistema.md").read_text(encoding="utf-8")
    q = _Cola(cfg, api, pol, sistema, cid, float(corrida["usd_corrida"]), _a_la_vez(corrida))
    try:
        tareas = api.pendientes()
        if tareas and getattr(api, "tiene_memoria", True):
            memoria.bajar(api, cfg.memoria_dir)
        q.anadir(tareas)
        q.vaciar()
        if tareas and getattr(api, "tiene_memoria", True):
            rep = memoria.subir(api, cfg.memoria_dir)
            log.info("memoria subida: %s", rep)
    except Exception as e:  # noqa: BLE001 - la corrida se cierra siempre
        log.exception("la corrida fallo")
        q.estado = "error"
        q.errores.append(str(e)[:200])
    finally:
        _guardar_fallos(cfg, q.fallos)
        resumen = f"{len(q.hechas)} tarea(s) trabajadas" + (f"; {len(q.errores)} con error: {'; '.join(q.errores)[:500]}" if q.errores else "") \
            + (f"; en pausa: {', '.join(sorted(q.pausados))}" if q.pausados else "") \
            + (f"; {limite_plan.ETIQUETA} hasta {q.plan}" if q.plan else "")
        try:
            api.cerrar_corrida(cid, estado=q.estado, tokens=q.tokens,
                               tokens_cache_lectura=q.cache, usd=round(q.usd, 4), resumen=resumen)
        except Exception as e:  # noqa: BLE001
            log.error("no pude cerrar la corrida %s: %s", cid, e)
    if q.estado == "ok" and q.hechas and not q.errores:
        _encadenar(cfg, api)
    return {"estado": q.estado, "tareas": q.hechas, "errores": q.errores, "tokens": q.tokens, "usd": round(q.usd, 4),
            "pausados": sorted(q.pausados)}


def _publicar_limite(cfg: Config, api) -> None:
    """E4: si el limite lo vio esta instancia, se avisa a la otra por el tablero compartido (una sola vez)."""
    d = limite_plan.leer(cfg.workdir)
    if not d.get("publicar") or not hasattr(api, "publicar_limite"):
        return
    try:
        api.publicar_limite(d["hasta"], d["id"])
        limite_plan.publicado(cfg.workdir)
    except Exception as e:  # noqa: BLE001 - se reintenta en la siguiente vuelta
        log.warning("no pude publicar el limite del plan: %s", e)


def _reclamar(api, t: dict, cid: str) -> bool:
    """E2: en un tablero compartido, reclama el ticket antes de trabajarlo. Las fuentes sin `iniciar` siempre trabajan."""
    if not hasattr(api, "iniciar"):
        return True
    try:
        r = api.iniciar(t["id"], cid)
    except Exception as e:  # noqa: BLE001 - sin poder reclamar no se trabaja: otra instancia podria tenerlo
        log.warning("no pude reclamar %s: %s", t.get("id"), e)
        return False
    if not r.get("ok", True):
        log.info("tarea %s ya la trabaja %s", t.get("id"), r.get("ya_iniciado_por"))
        return False
    return True


@contextmanager
def _latiendo(api, tarea_id: str):
    """E2: renueva el reclamo cada `LATIDO_SEGUNDOS` mientras se trabaja; si el proceso muere, el reclamo caduca solo."""
    if not hasattr(api, "latido"):
        yield
        return
    from .fuentes.tablero import LATIDO_SEGUNDOS
    alto = threading.Event()

    def latir():
        while not alto.wait(LATIDO_SEGUNDOS):
            try:
                api.latido(tarea_id)
            except Exception as e:  # noqa: BLE001 - un latido perdido no corta el trabajo
                log.warning("latido de %s fallo: %s", tarea_id, e)
    h = threading.Thread(target=latir, daemon=True, name=f"latido-{tarea_id}")
    h.start()
    try:
        yield
    finally:
        alto.set()
        h.join(timeout=5)


def _soltar(api, tarea_id: str) -> None:
    """E2: si no se llego a escribir el resultado (fallo), el reclamo se cierra igual para no esperar a que caduque."""
    if hasattr(api, "soltar"):
        try:
            api.soltar(tarea_id)
        except Exception as e:  # noqa: BLE001
            log.warning("no pude soltar el reclamo de %s: %s", tarea_id, e)


def _equipo_de(cfg: Config, t: dict) -> str:
    """C6 (R3–R6): equipo dueno de la tarea; `personal` si no hay equipos o no se puede resolver."""
    try:
        m = equipos.cargar_equipos(cfg.ajustes_dir)
        if m.vacio:
            return equipos.PERSONAL
        sol = proyectos.resolver(t["titulo"], proyectos.cargar_proyectos(cfg.config_dir, cfg.ajustes_dir))
        return equipos.equipo_dueno(sol.proyecto, m, t.get("etiquetas") or ())
    except Exception as e:  # noqa: BLE001 - imputar nunca tumba la corrida
        log.warning("no pude resolver el equipo de %s: %s", t.get("id"), e)
        return equipos.PERSONAL


def salto_por_modo(cfg: Config, t: dict, eq: str) -> str:
    """C7 (`docs/propuestas/equipos-migracion.md`, fases 1–2). Devuelve el motivo para no trabajar la tarea, o "".
    - `sombra`: el servidor nuevo solo resuelve owner y equipo y lo registra; no trabaja, no comenta, no gasta.
    - `personal`: el agente local de una persona salta los proyectos con equipos (los toma el servidor)."""
    modo = getattr(cfg, "modo", "equipo")
    if modo == "sombra":
        msg = f"shadow mode: owner={t.get('owner') or '-'} team={eq}"
        eventos.emitir("resultado", msg, tarea=str(t.get("titulo", ""))[:80])
        return msg
    if modo == "personal":
        try:
            sol = proyectos.resolver(t["titulo"], proyectos.cargar_proyectos(cfg.config_dir, cfg.ajustes_dir))
        except Exception:  # noqa: BLE001 - sin proyectos legibles no hay nada que saltar
            return ""
        if sol.proyecto is not None and sol.proyecto.equipos:
            return f"personal mode: project {sol.proyecto.id} belongs to a team"
    return ""


def _estado_equipo(cfg: Config, eq: str, gastado_corrida: float) -> dict:
    """C6: tope del equipo (se suma al global). `personal` o sin presupuesto: siempre permitido."""
    from .fuentes.local import hace, leer_costes
    if eq == equipos.PERSONAL:
        return {"permitido": True, "restante": None, "motivo": ""}
    try:
        desde = hace(24)
        return equipos.estado_equipo(eq, equipos.cargar_equipos(cfg.ajustes_dir), leer_costes(cfg.workdir, desde), desde, gastado_corrida)
    except Exception as e:  # noqa: BLE001
        log.warning("no pude consultar el tope de %s: %s", eq, e)
        return {"permitido": True, "restante": None, "motivo": ""}


def _anotar_coste(cfg: Config, t: dict, r: dict, equipo: str | None = None) -> None:
    """C4: historial de coste por tarea (`costes.jsonl`). Mide uso del agente, no rendimiento; nunca tumba la corrida."""
    from .fuentes.local import anotar_coste
    try:
        anotar_coste(cfg.workdir, t["id"], t.get("owner"), r.get("proyecto"), float(r.get("usd") or 0), equipo=equipo)
    except (OSError, ValueError, TypeError) as e:
        log.warning("no pude anotar el coste de %s: %s", t.get("id"), e)


def _encadenar(cfg: Config, api) -> None:
    """Modo autonomo: si una epica sigue teniendo una tarea por soltar, pide otra corrida enseguida (cada tarea parte de lo ya mergeado de la anterior). Con un
    maximo de corridas seguidas por tanda; cualquier parada (pregunta, fallo, tope, entrega sin validar) hace que `autopilot_pendiente` sea falso y se corte."""
    from . import autopilot, declaracion
    ruta = cfg.workdir / "autopilot-cadena.json"
    try:
        hay = bool(getattr(api, "autopilot_pendiente", lambda: False)())
        n = int(json.loads(ruta.read_text(encoding="utf-8")).get("n", 0)) if ruta.is_file() else 0
        if not hay:
            ruta.unlink(missing_ok=True)                    # tanda terminada: la siguiente empieza de cero
            return
        if n >= autopilot.MAX_ENCADENADAS:
            log.warning("autopilot: %d corridas seguidas; se detiene hasta la siguiente corrida manual o programada", n)
            ruta.unlink(missing_ok=True)
            return
        ruta.write_text(json.dumps({"n": n + 1}), encoding="utf-8")
        _marcar_reanudar(cfg, f"autopilot: corrida encadenada {n + 1}")           # el agente no escribe en /ajustes: el bucle lee esta marca y corre
        log.info("autopilot: queda trabajo en una epica, corrida encadenada %d", n + 1)
    except Exception as e:  # noqa: BLE001 - encadenar es opcional: nunca debe romper la corrida
        log.warning("autopilot: no pude encadenar: %s", e)


def _marcar_reanudar(cfg: Config, motivo: str) -> None:
    """Quedo trabajo en cola por un tope (tokens o plan de Claude): cuando se libere, el bucle pide solo una corrida (`programador.reanudar_si_libre`)."""
    try:
        (cfg.workdir / "reanudar.json").write_text(json.dumps({"motivo": motivo[:120]}), encoding="utf-8")
    except OSError as e:
        log.warning("no pude marcar la reanudacion: %s", e)


def _tope_ok(api: MemoAPI) -> bool:
    """El servidor manda en el tope: se vuelve a preguntar entre tarea y tarea."""
    try:
        return bool(api.config().get("permitido", True))
    except Exception as e:  # noqa: BLE001 - si no se puede consultar, no se bloquea el trabajo
        log.warning("no pude consultar el tope: %s", e)
        return True


def _trabajar(cfg: Config, api: MemoAPI, pol: Politica, sistema: str, t: dict, corrida_id: str, usd_max: float) -> dict:
    out = {"tokens": 0, "cache": 0, "usd": 0.0, "error": None}
    cuestionario = None
    ps = proyectos.cargar_proyectos(cfg.config_dir, cfg.ajustes_dir)
    sol = proyectos.resolver(t["titulo"], ps)
    if sol.proyecto is None and sol.error.startswith("proyecto desconocido") and _autoregistrar(cfg, t["titulo"], ps):
        sol = proyectos.resolver(t["titulo"], ps)            # `[fime]` no estaba registrado: se encontro en GitHub
    talla = proyectos.cargar_tallas(cfg.config_dir)[sol.talla]
    out["proyecto"] = sol.proyecto.id if sol.proyecto else None      # C4: para el historial de costes
    explicita = sol.origen_talla != "defecto"        # sin proyecto ni talla se conserva el flujo de siempre
    ev = {"tarea": t["titulo"][:80]}
    if sol.proyecto:
        v = sol.vista or sol.proyecto
        eventos.emitir("proyecto", f"Project {sol.proyecto.id} ({v.repo}{', repo ' + v.alias if len(sol.proyecto.repos) > 1 else ''})", recurso=sol.proyecto.id, **ev)
    elif sol.error:
        eventos.emitir("error", sol.error, **ev)
    eventos.emitir("talla", f"Size {sol.talla.upper()} ({ {'tarea': 'asked in the task', 'proyecto': 'project default', 'minimo': 'raised to the project minimum', 'defecto': 'default'}[sol.origen_talla] })", **ev)
    if explicita:
        usd_max = min(usd_max, talla.usd_max)
    if sol.proyecto:                      # con proyecto: valorar -> preguntar | ejecutar -> validar -> PR borrador (flujo.py)
        return {**out, **flujo.correr(cfg, api, pol, sistema, t, sol, corrida_id, usd_max)}
    if cfg.triaje_previo and not (explicita and not talla.valorar):
        s = ejecutor_triaje(cfg, pol, sistema, t, min(pol.usd_triaje, usd_max))
        out["tokens"], out["cache"], out["usd"] = s.tokens, s.tokens_cache_lectura, s.usd
        if s.datos:
            cuestionario = s.datos
            d = s.datos["choice"]["decision"]
            eventos.emitir("valoracion", f"Assessment leans to '{d['opcion']}' (confidence {d['confianza']:.2f})", **ev)
        else:
            log.warning("triaje sin datos para %s: %s", t["id"], s.error)
    modo = "ejecutar" if t["estado"] == "aprobada" else "preparar"
    s = ejecutor_trabajo(cfg, pol, sistema, t, cuestionario, modo, max(0.05, usd_max - out["usd"]), sol)
    out["tokens"] += s.tokens
    out["cache"] += s.tokens_cache_lectura
    out["usd"] += s.usd
    if not s.datos:
        out["error"] = s.error or "sin resultado"
        eventos.emitir("error", out["error"], **ev)
        return out
    eventos.emitir("resultado", f"{s.datos.get('estado', '?')}: {str(s.datos.get('mensaje', ''))[:200]}", **ev)
    cuerpo = {**s.datos, "corrida_id": corrida_id}
    if cuestionario:
        cuerpo["cuestionario"] = cuestionario
    try:
        api.resultado(t["id"], cuerpo)
    except Exception as e:  # noqa: BLE001
        out["error"] = f"no pude reportar el resultado: {e}"
    return out


def _autoregistrar(cfg: Config, titulo: str, ps: dict) -> bool:
    """`[nombre]` no es un proyecto: busca en GitHub tus repos `nombre` y `nombre-*` y los registra como un proyecto. Se anota en `ps`
    siempre (la tarea sigue ya) y se guarda para las proximas, por el archivo o, si `/ajustes` es de solo lectura, por la API de ajustes."""
    m = proyectos._ETIQUETA.match(titulo)
    pid = m.group(1).lower() if m else ""
    if not proyectos.ID.fullmatch(pid):
        return False
    tk = (secretos.leer(cfg.ajustes_dir).get("github") or {}).get("token") or os.environ.get("GITHUB_TOKEN", "")
    if not tk or secretos.es_ejemplo(tk):
        return False
    try:
        cuerpo = github.descubrir_proyecto(pid, tk)
        if not cuerpo:
            return False
        ps[pid] = proyectos.validar(pid, {**cuerpo, "talla": "xs"})
    except (httpx.HTTPError, ValueError) as e:
        log.warning("no pude descubrir el proyecto %s en GitHub: %s", pid, e)
        return False
    try:
        proyectos.guardar(cfg.config_dir, cfg.ajustes_dir, pid, {**cuerpo, "talla": "xs"})
        guardado = True
    except OSError:                                           # el contenedor del agente monta /ajustes de solo lectura
        try:
            r = httpx.put(f"{os.environ.get('AJUSTES_URL', 'http://ajustes:8000')}/projects/{pid}", json={**cuerpo, "talla": "xs"},
                          headers={"X-Requested-With": "memo-agente"}, timeout=10)
            guardado = r.status_code == 200
        except httpx.HTTPError:
            guardado = False
    eventos.emitir("proyecto", f"Registered project {pid} from GitHub: {', '.join(r['repo'] for r in cuerpo['repos'])}"
                   + ("" if guardado else " (not saved: add it in Projects)"), recurso=pid, tarea=titulo[:80])
    return True


# Se separan para poder sustituirlos en pruebas sin tocar `correr`.
def ejecutor_triaje(cfg, pol, sistema, t, usd_max) -> Salida:
    return ejecutar(cfg, pol, prompt_triaje(t), esquema=ESQUEMA_TRIAJE, sistema=sistema, modo="preparar",
                    con_herramientas=False, cwd=cfg.espacio_dir / "triaje", usd_max=usd_max, timeout=180)


def _token(cfg: Config, p) -> str:
    return secretos.token_proyecto(cfg.ajustes_dir, p.id) or os.environ.get("GITHUB_TOKEN", "")


def preparar_checkout(cfg: Config, t: dict, sol, rama: str | None = None, desde: str | None = None) -> "Path | None":
    """Con proyecto: clon compartido + worktree propio de esta tarea en una rama `claude/...` (el agente nunca toca el clon)."""
    p = sol.vista or sol.proyecto                         # el proyecto reducido al repo elegido (`[proyecto][repo]`)
    repos.asegurar_clon(cfg.repos_dir, p, _token(cfg, p))
    rama = rama or "claude/" + re.sub(r"[^a-z0-9]+", "-", str(t["id"]).lower()).strip("-")[:40]
    carpeta = "repo" if not p.carpeta or p.carpeta == p.id else f"repo-{p.alias}"
    if desde:                                              # iteracion sobre un PR aun abierto: se continua en su rama (hay que traerla)
        with repos.cerrojo_de(cfg.repos_dir, p):
            repos.git(["fetch", "origin", rama], repos.dir_proyecto(cfg.repos_dir, p), _token(cfg, p))
    return repos.crear_worktree(cfg.repos_dir, p, cfg.espacio_dir / t["id"] / carpeta, rama, desde=desde, reutilizar=True)


def ejecutor_trabajo(cfg, pol, sistema, t, triaje, modo, usd_max, sol=None) -> Salida:
    cwd, env = cfg.espacio_dir / t["id"], None
    ev = {"tarea": t["titulo"][:80]}
    if sol and sol.proyecto:
        tk = secretos.token_proyecto(cfg.ajustes_dir, sol.proyecto.id)
        env = {"GITHUB_TOKEN": tk, "GH_TOKEN": tk} if tk else None        # el agente empuja con el token de SU proyecto
        try:
            cwd = preparar_checkout(cfg, t, sol)
        except repos.ErrorGit as e:
            return Salida(error=str(e))
        rama = repos.git(["rev-parse", "--abbrev-ref", "HEAD"], cwd)
        eventos.emitir("rama", f"Worktree on branch {rama}", recurso=rama, **ev)
    eventos.emitir("agente_inicia", f"Agent working in {'the project worktree' if sol and sol.proyecto else 'a scratch folder'}", recurso="agent-1", **ev)
    salida = ejecutar(cfg, pol, prompt_trabajo(t, triaje, sol), esquema=ESQUEMA_RESULTADO, sistema=sistema, modo=modo,
                      con_herramientas=True, cwd=cwd, usd_max=usd_max, timeout=pol.segundos_por_tarea, env_extra=env)
    if sol and sol.proyecto:
        try:
            for f in repos.archivos_cambiados(cwd, sol.proyecto)[:30]:
                eventos.emitir("archivo_modificado", f"Changed {f}", recurso=f, **ev)
        except repos.ErrorGit:
            pass
    return salida


def _avisar_fallo(api: MemoAPI, t: dict, corrida_id: str, error: str) -> None:
    """Tras varios fallos seguidos se lo dice a Teo (la tarea pasa a esperar su respuesta). Un limite del plan de Claude NO es un fallo de la tarea."""
    from .ejecutor import detectar_limite_plan
    if detectar_limite_plan(error):
        return
    if "error_max_budget_usd" in error:
        msg = (f"This task needs more budget than one run allows (it was cut {MAX_CORTES} times). Raise “US$ per run” in Usage → Agent limits and answer here "
               "to retry, or tell me how to split it.")
    else:
        msg = f"No pude procesar esta tarea ({MAX_FALLOS} intentos). Último error: {error[:300]}\nReformúlala o dime cómo seguir."
    try:
        api.resultado(t["id"], {"corrida_id": corrida_id, "estado": "espera_usuario", "avance": False, "mensaje": msg})
    except Exception as e:  # noqa: BLE001
        log.error("no pude avisar el fallo de %s: %s", t["id"], e)


def _leer_fallos(cfg: Config) -> dict:
    try:
        return json.loads(cfg.estado_path.read_text(encoding="utf-8")).get("fallos", {})
    except (OSError, ValueError):
        return {}


def _guardar_fallos(cfg: Config, fallos: dict) -> None:
    estado = {}
    try:
        estado = json.loads(cfg.estado_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        pass
    estado["fallos"] = fallos
    cfg.workdir.mkdir(parents=True, exist_ok=True)
    tmp = cfg.estado_path.with_suffix(".tmp")      # escritura atomica: un corte de luz no deja el JSON a medias
    tmp.write_text(json.dumps(estado), encoding="utf-8")
    os.replace(tmp, cfg.estado_path)
