"""Una corrida: lee las tareas pendientes, las trabaja una por una y reporta a Memo."""
from __future__ import annotations

import json
import os
import re
import logging
import threading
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
    cid, usd_corrida = corrida["corrida_id"], float(corrida["usd_corrida"])
    sistema = (cfg.prompts_dir / "sistema.md").read_text(encoding="utf-8")
    fallos = _leer_fallos(cfg)
    tokens = cache = 0
    usd = 0.0
    hechas, errores, estado = [], [], "ok"
    gasto_eq: dict[str, float] = {}
    pausados: set[str] = set()
    plan = None
    try:
        tareas = api.pendientes()
        if tareas and getattr(api, "tiene_memoria", True):
            memoria.bajar(api, cfg.memoria_dir)
        for t in tareas:
            lim = limite_plan.activo(cfg.workdir)       # E4: propio o adoptado del tablero al sincronizar
            if lim:
                _publicar_limite(cfg, api)
                estado, plan = "recortada", lim["hasta"]
                log.info("limite del plan hasta %s: el resto de la cola espera al reinicio", plan)
                _marcar_reanudar(cfg, "limite del plan de Claude")
                break
            if not _tope_ok(api):
                estado = "recortada"
                log.info("tope alcanzado a mitad de corrida")
                _marcar_reanudar(cfg, "tope alcanzado a mitad de corrida")
                break
            if usd >= usd_corrida:
                estado = "recortada"
                _marcar_reanudar(cfg, "presupuesto de la corrida agotado: sigue la cola")        # lo que queda en cola continua solo, sin esperar al siguiente horario
                break
            eq = _equipo_de(cfg, t)                      # C6: fijado al empezar la tarea (R4–R6)
            salto = salto_por_modo(cfg, t, eq)           # C7: AGENTE_MODO sombra/personal
            if salto:
                log.info("tarea %s no se trabaja: %s", t.get("id"), salto)
                continue
            est = _estado_equipo(cfg, eq, gasto_eq.get(eq, 0.0))
            if not est["permitido"]:                     # R7: se salta (queda para la siguiente corrida); los demas equipos siguen
                estado = "recortada"
                pausados.add(est["motivo"])
                log.info("tarea %s pendiente: %s", t.get("id"), est["motivo"])
                continue
            tope = min(usd_corrida - usd, usd_corrida)
            if est["restante"] is not None:
                tope = min(tope, est["restante"])
            if not _reclamar(api, t, cid):              # E2: otra instancia lo tiene (reclamo vigente): no se gasta
                continue
            try:
                with _latiendo(api, t["id"]):
                    r = _trabajar(cfg, api, pol, sistema, t, cid, tope)
            finally:
                _soltar(api, t["id"])
            tokens, cache, usd = tokens + r["tokens"], cache + r["cache"], usd + r["usd"]
            gasto_eq[eq] = gasto_eq.get(eq, 0.0) + r["usd"]
            _anotar_coste(cfg, t, r, eq)
            if hasattr(api, "anotar_gasto"):             # lo que costo cada tarea: el tope de una epica autonoma es la suma de sus hijas
                try:
                    api.anotar_gasto(t["id"], r["usd"])
                except Exception as e:  # noqa: BLE001 - llevar la cuenta no debe romper la corrida
                    log.warning("no pude anotar el gasto de %s: %s", t["id"], e)
            if r["error"] and (str(r["error"]).startswith(limite_plan.ETIQUETA) or limite_plan.activo(cfg.workdir)):   # se acabo el cupo del plan: no es culpa de la tarea
                _publicar_limite(cfg, api)               # E4: se avisa a la otra instancia; la cola sigue sola tras el reinicio (`reanudar.json`)
                errores.append(f"{t['titulo'][:40]}: Claude plan limit reached; waiting for the reset")
                estado, plan = "recortada", (limite_plan.activo(cfg.workdir) or {}).get("hasta") or "reset"
                _marcar_reanudar(cfg, "limite del plan de Claude")
                break
            clave_corte = f"{t['id']}#corte"
            if r["error"] and "error_max_budget_usd" in str(r["error"]) and fallos.get(clave_corte, 0) + 1 < MAX_CORTES:
                fallos[clave_corte] = fallos.get(clave_corte, 0) + 1         # se acabo el presupuesto de la corrida a mitad de tarea: NO es un fallo ni una pregunta,
                errores.append(f"{t['titulo'][:40]}: per-run budget used up; it continues in the next run ({fallos[clave_corte]}/{MAX_CORTES - 1})")
                estado = "recortada"                                          # sigue en la siguiente corrida (que se pide sola); solo si se repite varias veces se te pregunta
                _marcar_reanudar(cfg, "presupuesto de la corrida agotado a mitad de tarea")
                continue
            fallos.pop(clave_corte, None)
            if r["error"]:
                errores.append(f"{t['titulo'][:40]}: {r['error']}")
                fallos[t["id"]] = fallos.get(t["id"], 0) + 1
                if fallos[t["id"]] >= MAX_FALLOS:
                    _avisar_fallo(api, t, cid, r["error"])
                    fallos.pop(t["id"], None)
            else:
                fallos.pop(t["id"], None)
                hechas.append(t["titulo"][:40])
        if tareas and getattr(api, "tiene_memoria", True):
            rep = memoria.subir(api, cfg.memoria_dir)
            log.info("memoria subida: %s", rep)
    except Exception as e:  # noqa: BLE001 - la corrida se cierra siempre
        log.exception("la corrida fallo")
        estado = "error"
        errores.append(str(e)[:200])
    finally:
        _guardar_fallos(cfg, fallos)
        resumen = f"{len(hechas)} tarea(s) trabajadas" + (f"; {len(errores)} con error: {'; '.join(errores)[:500]}" if errores else "") \
            + (f"; en pausa: {', '.join(sorted(pausados))}" if pausados else "") \
            + (f"; {limite_plan.ETIQUETA} hasta {plan}" if plan else "")
        try:
            api.cerrar_corrida(cid, estado=estado, tokens=tokens,
                               tokens_cache_lectura=cache, usd=round(usd, 4), resumen=resumen)
        except Exception as e:  # noqa: BLE001
            log.error("no pude cerrar la corrida %s: %s", cid, e)
    if estado == "ok" and hechas and not errores:
        _encadenar(cfg, api)
    return {"estado": estado, "tareas": hechas, "errores": errores, "tokens": tokens, "usd": round(usd, 4),
            "pausados": sorted(pausados)}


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
