"""Una corrida: lee las tareas pendientes, las trabaja una por una y reporta a Memo."""
from __future__ import annotations

import json
import os
import logging

from . import memoria, observabilidad
from .estado import escribir as escribir_conexiones
from .api import MemoAPI, TopeAgotado
from .config import Config, Politica
from .ejecutor import Salida, ejecutar
from .esquemas import ESQUEMA_RESULTADO, ESQUEMA_TRIAJE

log = logging.getLogger("agente.corrida")
MAX_FALLOS = 2          # tras esto se le avisa a Teo en vez de reintentar para siempre


def _tarea_para_prompt(t: dict) -> dict:
    return {"id": t["id"], "titulo": t["titulo"], "notas": t.get("notas", ""), "estado": t["estado"],
            "accion_propuesta": t.get("accion"),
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


def prompt_trabajo(t: dict, triaje: dict | None) -> str:
    base = f"Trabaja esta tarea y devuelve el resultado.\n\nTAREA:\n{json.dumps(_tarea_para_prompt(t), ensure_ascii=False, indent=2)}\n"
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
    try:
        corrida = api.iniciar_corrida(disparador)
    except TopeAgotado as e:
        log.info("corrida omitida: %s", e)
        return {"estado": "omitida", "motivo": str(e)}
    cid, usd_corrida = corrida["corrida_id"], float(corrida["usd_corrida"])
    sistema = (cfg.prompts_dir / "sistema.md").read_text(encoding="utf-8")
    fallos = _leer_fallos(cfg)
    tokens = cache = 0
    usd = 0.0
    hechas, errores, estado = [], [], "ok"
    try:
        tareas = api.pendientes()
        if tareas:
            memoria.bajar(api, cfg.memoria_dir)
        for t in tareas:
            if not _tope_ok(api):
                estado = "recortada"
                log.info("tope alcanzado a mitad de corrida")
                break
            if usd >= usd_corrida:
                estado = "recortada"
                break
            r = _trabajar(cfg, api, pol, sistema, t, cid, min(usd_corrida - usd, usd_corrida))
            tokens, cache, usd = tokens + r["tokens"], cache + r["cache"], usd + r["usd"]
            if r["error"]:
                errores.append(f"{t['titulo'][:40]}: {r['error']}")
                fallos[t["id"]] = fallos.get(t["id"], 0) + 1
                if fallos[t["id"]] >= MAX_FALLOS:
                    _avisar_fallo(api, t, cid, r["error"])
                    fallos.pop(t["id"], None)
            else:
                fallos.pop(t["id"], None)
                hechas.append(t["titulo"][:40])
        if tareas:
            rep = memoria.subir(api, cfg.memoria_dir)
            log.info("memoria subida: %s", rep)
    except Exception as e:  # noqa: BLE001 - la corrida se cierra siempre
        log.exception("la corrida fallo")
        estado = "error"
        errores.append(str(e)[:200])
    finally:
        _guardar_fallos(cfg, fallos)
        resumen = f"{len(hechas)} tarea(s) trabajadas" + (f"; {len(errores)} con error: {'; '.join(errores)[:500]}" if errores else "")
        try:
            api.cerrar_corrida(cid, estado=estado, tokens=tokens,
                               tokens_cache_lectura=cache, usd=round(usd, 4), resumen=resumen)
        except Exception as e:  # noqa: BLE001
            log.error("no pude cerrar la corrida %s: %s", cid, e)
    return {"estado": estado, "tareas": hechas, "errores": errores, "tokens": tokens, "usd": round(usd, 4)}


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
    if cfg.triaje_previo:
        s = ejecutor_triaje(cfg, pol, sistema, t, min(pol.usd_triaje, usd_max))
        observabilidad.registrar(cfg, t, "triaje", s)
        out["tokens"], out["cache"], out["usd"] = s.tokens, s.tokens_cache_lectura, s.usd
        if s.datos:
            cuestionario = s.datos
        else:
            log.warning("triaje sin datos para %s: %s", t["id"], s.error)
    modo = "ejecutar" if t["estado"] == "aprobada" else "preparar"
    s = ejecutor_trabajo(cfg, pol, sistema, t, cuestionario, modo, max(0.05, usd_max - out["usd"]))
    observabilidad.registrar(cfg, t, modo, s)
    out["tokens"] += s.tokens
    out["cache"] += s.tokens_cache_lectura
    out["usd"] += s.usd
    if not s.datos:
        out["error"] = s.error or "sin resultado"
        return out
    cuerpo = {**s.datos, "corrida_id": corrida_id}
    if cuestionario:
        cuerpo["cuestionario"] = cuestionario
    try:
        api.resultado(t["id"], cuerpo)
    except Exception as e:  # noqa: BLE001
        out["error"] = f"no pude reportar el resultado: {e}"
    return out


# Se separan para poder sustituirlos en pruebas sin tocar `correr`.
def ejecutor_triaje(cfg, pol, sistema, t, usd_max) -> Salida:
    return ejecutar(cfg, pol, prompt_triaje(t), esquema=ESQUEMA_TRIAJE, sistema=sistema, modo="preparar",
                    con_herramientas=False, cwd=cfg.espacio_dir / "triaje", usd_max=usd_max, timeout=180)


def ejecutor_trabajo(cfg, pol, sistema, t, triaje, modo, usd_max) -> Salida:
    return ejecutar(cfg, pol, prompt_trabajo(t, triaje), esquema=ESQUEMA_RESULTADO, sistema=sistema, modo=modo,
                    con_herramientas=True, cwd=cfg.espacio_dir / t["id"], usd_max=usd_max,
                    timeout=pol.segundos_por_tarea)


def _avisar_fallo(api: MemoAPI, t: dict, corrida_id: str, error: str) -> None:
    """Tras varios fallos seguidos se lo dice a Teo (la tarea pasa a esperar su respuesta)."""
    try:
        api.resultado(t["id"], {"corrida_id": corrida_id, "estado": "espera_usuario", "avance": False,
                                "mensaje": f"No pude procesar esta tarea ({MAX_FALLOS} intentos). Último error: {error[:300]}\n"
                                           "Reformúlala o dime cómo seguir."})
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
