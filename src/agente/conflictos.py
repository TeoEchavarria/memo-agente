"""Conflictos de merge de un PR ya entregado: se resuelven AHI MISMO, sin que lo pidas.

En cada sincronizacion de una fuente de tablero, `vigilar` mira los PR abiertos de los tickets entregados. Si GitHub dice que uno tiene conflictos
(`mergeable_state == dirty`), el ticket vuelve a la cola como una iteracion sobre LA MISMA rama y el mismo PR, con `conflicto = {pr, base, rama}`.
El flujo (`flujo._fusionar_base`) trae la rama base a la rama del PR, resuelve los archivos en conflicto, valida y empuja.

Solo ramas `claude/*` (las unicas que el agente puede empujar), nunca la rama base. Un tope de intentos evita gastar tokens en un conflicto que no se deja."""
from __future__ import annotations

import json
import logging
from datetime import datetime, timedelta, timezone

from . import entrega, proyectos

log = logging.getLogger("agente.conflictos")
MAX_INTENTOS = 3                      # por ticket; se vuelven a dar cuando el PR queda limpio un buen rato
ENFRIAR = timedelta(minutes=10)       # un PR limpio durante este tiempo se da por resuelto: el siguiente conflicto cuenta de cero


def _hace(iso: str | None) -> timedelta | None:
    try:
        return datetime.now(timezone.utc).replace(tzinfo=None) - datetime.fromisoformat(str(iso))
    except (TypeError, ValueError):
        return None


def conflicto_de(t: dict) -> dict | None:
    """El conflicto pendiente de resolver de un ticket (`{pr, base, rama}`), o None."""
    c = t.get("conflicto")
    return c if isinstance(c, dict) and c.get("pr") else None


def repo_de(url: str) -> str:
    ref = entrega.partir_url(url)
    return ref[0].lower() if ref else ""


def candidatos(f) -> list[tuple[str, dict]]:
    """Los tickets cuya entrega puede tener un PR con conflictos: entregados (`hecha`), con PR, sin cerrar en el tablero y que no estan ya en cola."""
    return [(tid, t) for tid, t in f.almacen.tareas().items()
            if t.get("estado") == "hecha" and (t.get("entrega") or {}).get("prs") and not t.get("cerrado") and not t.get("conflicto") and not t.get("prs_terminal")]


def vigilar(f) -> list[str]:
    """Devuelve los ids que volvieron a la cola por un conflicto. Nunca lanza: vigilar es un extra de la sincronizacion."""
    try:
        return _vigilar(f)
    except Exception as e:  # noqa: BLE001
        log.warning("no pude vigilar los conflictos de %s: %s", getattr(f, "id", "?"), e)
        return []


def _vigilar(f) -> list[str]:
    from . import flujo                                                          # flujo importa este modulo
    cand = candidatos(f)
    if not cand:
        return []
    ps = proyectos.cargar_proyectos(f.cfg.config_dir, f.cfg.ajustes_dir)
    movidos: list[str] = []
    for tid, t in cand:
        sol = proyectos.resolver(t.get("titulo") or "", ps)
        if sol.proyecto is None:
            continue
        tk = flujo._token(f.cfg, sol.proyecto)
        if not tk:
            continue
        infos = [(u, entrega.info_pr(u, tk)) for u in (t["entrega"]["prs"] or [])]
        if infos and all(i["state"] in ("merged", "closed") for _, i in infos):
            f.almacen.marcar([tid], prs_terminal=True)                      # ya no hay nada que vigilar en este ticket
            continue
        mal = next(((u, i) for u, i in infos if i.get("conflicts") and str(i.get("head", "")).startswith("claude/") and i["base"]), None)
        if mal is None:
            if int(t.get("conflicto_intentos") or 0) and (_hace(t.get("conflicto_en")) or timedelta(0)) > ENFRIAR and any(i["state"] in ("open", "draft") for _, i in infos):
                f.almacen.marcar([tid], conflicto_intentos=0, conflicto_agotado=False)       # quedo limpio: el proximo conflicto empieza de cero
            continue
        url, i = mal
        n = int(t.get("conflicto_intentos") or 0)
        if n >= MAX_INTENTOS:
            if not t.get("conflicto_agotado"):                                  # se dice UNA vez; no se sigue gastando
                _avisar(f, t, f"{f.marca}\nThe pull request {url} has merge conflicts with `{i['base']}`. I tried {MAX_INTENTOS} times to resolve them and it keeps conflicting. "
                              "Resolve them in GitHub, or write in the thread what should win and I will try again.")
                f.almacen.marcar([tid], conflicto_agotado=True)
            continue
        _a_la_cola(f, tid, t, url, i, n)
        movidos.append(tid)
    if movidos:
        try:                                                                    # que el bucle pida una corrida en cuanto pueda (respeta los topes)
            (f.cfg.workdir / "reanudar.json").write_text(json.dumps({"motivo": "merge conflict en un PR entregado"}), encoding="utf-8")
        except OSError as e:
            log.warning("no pude marcar la reanudacion por conflictos: %s", e)
    return movidos


def _avisar(f, t: dict, texto: str) -> None:
    try:
        f._comentar(t, texto)
    except Exception as e:  # noqa: BLE001 - un item draft no admite comentarios; el hilo local lo dice igual
        log.warning("no pude comentar el conflicto de %s: %s", t.get("id"), e)


def _a_la_cola(f, tid: str, t: dict, url: str, info: dict, n: int) -> None:
    """El ticket vuelve a la cola para resolver el conflicto en el mismo PR. La tarjeta pasa a Ready (como en el feedback) para que el tablero y el agente coincidan."""
    ref = entrega.partir_url(url)
    texto = f"Merge conflicts: PR #{ref[1] if ref else '?'} no longer merges cleanly into `{info['base']}`. Merging `{info['base']}` into `{info['head']}` and resolving the conflicts on the same branch."
    f.almacen.mensaje(tid, "sistema", texto)
    _avisar(f, t, f"{f.marca}\n**Merge conflicts detected.** {texto}")
    cambios: dict = {"estado": "respondida", "feedback_n": int(t.get("feedback_n") or 0) + 1, "validada": None, "resumen": "Resolving merge conflicts",
                     "conflicto": {"pr": url, "base": info["base"], "rama": info["head"], "sha": info.get("sha", "")},
                     "conflicto_intentos": n + 1, "conflicto_en": flujo_ahora()}
    listo = f.estados["listo"]
    if (t.get("estado_nombre") or "").strip().lower() != listo.lower():
        try:
            f._mover(t, listo)
            cambios.update(estado_tablero=listo.lower(), estado_nombre=listo, estado_desde=flujo_ahora())
        except Exception as e:  # noqa: BLE001 - la cola local manda: el agente lo ve aunque el tablero no se deje mover
            log.warning("no pude pasar %s a %s: %s", tid, listo, e)
    f.almacen.poner(tid, **cambios)


def flujo_ahora() -> str:
    from .fuentes.local import ahora
    return ahora()
