"""Varios agentes sobre una misma solicitud.

Cada subtarea declara los archivos que va a tocar; el planificador (determinista) las reparte en niveles: las que no
chocan corren a la vez, cada una en su worktree y su rama `claude/<tarea>-<id>`; las que chocan van en niveles
siguientes, ya sobre lo integrado y leyendo en el hilo lo que dijeron los agentes anteriores. Despues de cada nivel las
ramas se fusionan en la rama de integracion; si un merge choca, un agente resolutor lo arregla o se aborta."""
from __future__ import annotations

import logging
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from . import eventos, planificador, repos
from .candados import Candados
from .esquemas import ESQUEMA_SUBTAREA

log = logging.getLogger("agente.paralelo")


def _prompt(base: str, s: dict, todas: list[dict], contexto: str, nota_mem: str) -> str:
    otras = "\n".join(f"- {o['id']}: {o['objetivo']} (files: {', '.join(o.get('archivos') or ['?'])})" for o in todas if o["id"] != s["id"])
    return (f"{base}\n\nYOU ARE AGENT '{s['id']}' of {len(todas)} working on this request in parallel.\n"
            f"YOUR OBJECTIVE: {s['objetivo']}\n"
            f"ONLY modify these files or folders: {', '.join(s.get('archivos') or ['(none declared)'])}. If you must touch anything else, "
            "stop and say so in `resumen` with estado `bloqueada`.\n"
            f"OTHER AGENTS:\n{otras or '- none'}\n"
            "Just edit the files: do NOT run git commands, push or open a pull request. The system commits, merges and delivers.\n"
            "If another agent must know something (a renamed function, a changed contract), put it in `mensajes` with `para` = their id or 'todos'.\n"
            + (f"\n{contexto}\n" if contexto else "") + (f"\n{nota_mem}\n" if nota_mem else ""))


def ejecutar(*, cfg, pol, sistema, t: dict, p, plan: dict, integracion: Path, rama: str, agente, hilos, base_prompt: str,
             usd_max: float, segundos: int, max_agentes: int, env: dict | None, mcp, nota_mem: str, candados: Candados | None = None) -> dict:
    """Devuelve {ok, mensaje, usd, tokens, cache, bloqueos[]}. `agente` es la funcion que lanza `claude -p` (se pasa para poder sustituirla)."""
    subs = plan["subtareas"]
    cand = candados or Candados(cfg.candados_dir, ttl=segundos + 60)
    tid = str(t["id"])
    tot = {"usd": 0.0, "tokens": 0, "cache": 0}
    bloqueos: list[str] = []
    col = planificador.colisiones(subs)
    if col:
        hilos.anadir(p.id, tid, "planificador", "These subtasks overlap and run in order: " + ", ".join(f"{a}+{b}" for a, b in col), "aviso")
    ev = {"tarea": t["titulo"][:80]}
    niveles = planificador.niveles(subs, max_agentes)
    pendientes = len(subs)

    for n, nivel in enumerate(niveles, 1):
        ids = ", ".join(s["id"] for s in nivel)
        eventos.emitir("plan", f"Level {n}/{len(niveles)}: {ids}" + (" in parallel" if len(nivel) > 1 else ""), **ev)
        porcion = max(0.05, (usd_max - tot["usd"]) / pendientes)
        trabajos = []
        reclamados: list[str] = []
        creados: list[Path] = []
        try:
            for s in nivel:                          # los worktrees se crean uno a uno: git bloquea su propia administracion
                rs = f"{rama}-{s['id']}"
                wt = cfg.espacio_dir / tid / f"agente-{s['id']}"
                ocupados = cand.reclamar(p.id, s.get("archivos") or [], f"{tid}:{s['id']}")
                if ocupados:
                    bloqueos.append(f"{s['id']}: files locked by another agent ({', '.join(ocupados[:3])})")
                    continue
                reclamados.append(f"{tid}:{s['id']}")
                try:
                    repos.crear_worktree(cfg.repos_dir, p, wt, rs, desde=rama)
                except repos.ErrorGit as e:
                    bloqueos.append(f"{s['id']}: could not create its worktree ({str(e)[:120]})")
                    continue
                creados.append(wt)
                trabajos.append((s, rs, wt))

            def una(job):
                s, rs, wt = job
                eventos.emitir("agente_inicia", f"Agent {s['id']}: {s['objetivo'][:100]}", recurso=f"agent-{s['id']}", **ev)
                prompt = _prompt(base_prompt, s, subs, hilos.contexto(p.id, tid), nota_mem)
                salida = agente(cfg, pol, prompt, esquema=ESQUEMA_SUBTAREA, sistema=sistema, cwd=wt, usd_max=porcion,
                                timeout=segundos, env=env, mcp=mcp)
                fuera = []
                if salida.datos:
                    try:
                        repos.confirmar(wt, f"claude({s['id']}): {s['objetivo'][:80]}")
                        declarados = s.get("archivos") or []
                        fuera = [f for f in repos.archivos_cambiados(wt, p) if declarados and not planificador.chocan([f], declarados)]
                    except repos.ErrorGit as e:
                        log.warning("agente %s: %s", s["id"], e)
                return s, rs, wt, salida, fuera

            with ThreadPoolExecutor(max_workers=max(1, len(trabajos))) as ex:
                resultados = list(ex.map(una, trabajos))

            for s, rs, wt, salida, fuera in resultados:
                cand.liberar(p.id, f"{tid}:{s['id']}")
                pendientes -= 1
                tot["usd"] += salida.usd
                tot["tokens"] += salida.tokens
                tot["cache"] += salida.tokens_cache_lectura
                de = f"agente-{s['id']}"
                if not salida.datos:
                    bloqueos.append(f"{s['id']}: {salida.error or 'no result'}")
                    hilos.anadir(p.id, tid, de, f"Failed: {salida.error}", "aviso")
                    continue
                d = salida.datos
                hilos.anadir(p.id, tid, de, d["resumen"], "hito")
                for m in d.get("mensajes") or []:
                    hilos.anadir(p.id, tid, de, f"to {m['para']}: {m['texto']}", "mensaje")
                if fuera:
                    hilos.anadir(p.id, tid, "planificador", f"{s['id']} changed files outside its claim: {', '.join(fuera[:5])}", "aviso")
                    eventos.emitir("error", f"Agent {s['id']} touched files outside its claim: {', '.join(fuera[:3])}", **ev)
                if d["estado"] == "bloqueada":
                    bloqueos.append(f"{s['id']}: {d['resumen'][:200]}")
                    continue
                for f in repos.archivos_cambiados(wt, p)[:30]:
                    eventos.emitir("archivo_modificado", f"Changed {f}", recurso=f, **ev)
                eventos.emitir("rama", f"Branch {rs} merged into {rama}", recurso=rs, **ev)
                if not repos.fusionar(integracion, rs, f"merge {s['id']}"):
                    if not _resolver(cfg, pol, sistema, agente, integracion, rs, porcion, segundos, env, tot):
                        repos.abortar_fusion(integracion)
                        bloqueos.append(f"{s['id']}: merge conflict that could not be resolved")
                        hilos.anadir(p.id, tid, "planificador", f"Merge conflict with {s['id']}", "aviso")
                repos.quitar_worktree(cfg.repos_dir, p, wt)
            if bloqueos:
                break
        finally:                                 # pase lo que pase (fallo de git, excepcion de un hilo): sin candados ni worktrees colgados
            for dueno in reclamados:
                cand.liberar(p.id, dueno)
            for w in creados:
                if w.exists():
                    repos.quitar_worktree(cfg.repos_dir, p, w)     # la rama del agente queda: su trabajo confirmado no se pierde
    return {"ok": not bloqueos, "bloqueos": bloqueos, "mensaje": "; ".join(bloqueos), **tot}


def _resolver(cfg, pol, sistema, agente, integracion: Path, rama: str, usd: float, segundos: int, env, tot: dict, contexto: str = "") -> bool:
    """Agente resolutor: arregla los conflictos de un merge abierto. True si quedo todo resuelto y confirmado."""
    archivos = repos.conflictos(integracion)
    eventos.emitir("agente_inicia", f"Resolver agent: {len(archivos)} conflicted file(s)", recurso="agent-resolver")
    s = agente(cfg, pol, "A git merge left conflicts in: " + ", ".join(archivos) + ". Edit those files to keep the intent of both sides, "
               "removing every conflict marker. Do not run git commands." + (f"\n{contexto}" if contexto else ""), esquema=ESQUEMA_SUBTAREA, sistema=sistema, cwd=integracion,
               usd_max=usd, timeout=segundos, env=env, mcp=None)
    tot["usd"] += s.usd
    tot["tokens"] += s.tokens
    if not s.datos or s.datos["estado"] != "hecha":
        return False
    try:
        for a in archivos:
            if any(m in (integracion / a).read_text(encoding="utf-8", errors="replace") for m in ("<<<<<<< ", ">>>>>>> ")):
                return False
        repos.cerrar_fusion(integracion, f"merge {rama} (conflicts resolved)")
        return True
    except (OSError, repos.ErrorGit):
        return False
