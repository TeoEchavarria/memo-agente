"""Llama a `claude -p` con la politica de herramientas y lee su salida JSON."""
from __future__ import annotations

import json
import os
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from . import limite_plan, secretos
from .limite_plan import marcar_limite_plan
from .config import Config, Politica


@dataclass
class Salida:
    datos: dict | None = None
    tokens: int = 0                 # entrada + salida + cache creada (lo que cuenta para el tope)
    tokens_cache_lectura: int = 0
    usd: float = 0.0
    error: str | None = None
    duracion_ms: int = 0            # solo informativo
    turnos: int = 0
    sesion: str = ""


SOLO_LECTURA = {"engram"}       # estos servidores nunca se abren completos: la escritura es solo del agente de memoria


def herramientas_permitidas(pol: Politica, mcp: Path | None, modo: str, servidores: dict | None = None) -> list[str]:
    """Lista BLANCA de herramientas. En `preparar` los servidores MCP solo exponen sus herramientas de
    lectura (y borradores); en `ejecutar` (accion ya aprobada por ti) se abre el servidor completo."""
    permitidas = list(pol.herramientas) + [f"Bash({b})" for b in pol.bash]
    if mcp is None:
        return permitidas
    servidores = pol.servidores_mcp if servidores is None else servidores
    for srv, ts in servidores.items():
        if modo == "ejecutar" and srv not in SOLO_LECTURA:
            permitidas.append(f"mcp__{srv}")
        else:
            permitidas += [f"mcp__{srv}__{t}" for t in ts]
    return permitidas


def construir_comando(cfg: Config, pol: Politica, *, esquema: dict, usd_max: float, modo: str,
                      con_herramientas: bool, sistema: str, skills_texto: str = "",
                      mcp_tarea: tuple[Path | None, dict] | None = None) -> list[str]:
    """`mcp_tarea` = (mcp.json solo con los servidores de esa task, {servidor: herramientas de lectura}) para las
    tareas de un job; sin el, se usa el mcp.json completo (el comportamiento de la corrida de Google Tasks)."""
    cmd = [cfg.claude_bin, "-p", "--output-format", "json", "--no-session-persistence",
           "--json-schema", json.dumps(esquema), "--max-budget-usd", f"{usd_max:.2f}",
           "--permission-mode", "dontAsk", "--setting-sources", "", "--strict-mcp-config",   # sesion aislada: sin MCP/hooks/plugins del equipo
           "--append-system-prompt", sistema + skills_texto]
    if cfg.modelo:
        cmd += ["--model", cfg.modelo]
    if not con_herramientas:
        return cmd + ["--tools", ""]
    mcp, servidores = (mcp_tarea if mcp_tarea is not None else (pol.mcp_config(cfg), None))
    cmd += ["--tools", ",".join(pol.herramientas + (("Bash",) if pol.bash else ())), "--allowedTools", *herramientas_permitidas(pol, mcp, modo, servidores)]
    if mcp:
        cmd += ["--mcp-config", str(mcp)]
    cmd += ["--add-dir", str(cfg.memoria_dir)]
    return cmd


def interpretar(stdout: str) -> Salida:
    try:
        d = json.loads(stdout)
    except (json.JSONDecodeError, TypeError):
        return Salida(error=f"salida no es JSON: {stdout[:200]!r}")
    # `usage` solo describe la ULTIMA llamada a la API; `modelUsage` acumula todas las vueltas.
    mu = list((d.get("modelUsage") or {}).values())
    if mu:
        tokens = sum(int(m.get("inputTokens", 0)) + int(m.get("outputTokens", 0)) + int(m.get("cacheCreationInputTokens", 0)) for m in mu)
        cache = sum(int(m.get("cacheReadInputTokens", 0)) for m in mu)
    else:
        u = d.get("usage") or {}
        tokens = int(u.get("input_tokens", 0)) + int(u.get("output_tokens", 0)) + int(u.get("cache_creation_input_tokens", 0))
        cache = int(u.get("cache_read_input_tokens", 0))
    s = Salida(tokens=tokens, tokens_cache_lectura=cache, usd=float(d.get("total_cost_usd", 0) or 0),
               duracion_ms=int(d.get("duration_ms", 0) or 0), turnos=int(d.get("num_turns", 0) or 0),
               sesion=str(d.get("session_id", "") or ""))
    if d.get("is_error") or d.get("subtype") not in (None, "success"):
        s.error = f"claude termino con {d.get('subtype') or 'error'}: {str(d.get('result', ''))[:300]}"
    elif not isinstance(d.get("structured_output"), dict):
        s.error = "claude no devolvio la salida estructurada"
    else:
        s.datos = d["structured_output"]
    return s


def correr_en_grupo(cmd, *, input=None, capture_output=True, text=True, cwd=None, timeout=None, env=None):
    """Como subprocess.run, pero al vencer el tiempo mata TODO el grupo de procesos.

    `claude` lanza servidores MCP y herramientas hijas; con subprocess.run solo muere el proceso
    principal y los hijos quedan huerfanos consumiendo memoria en el PC auxiliar (lo vimos en otros
    demonios de este tipo)."""
    import signal
    p = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                         text=text, cwd=cwd, env=env, start_new_session=True)
    try:
        out, err = p.communicate(input=input, timeout=timeout)
    except subprocess.TimeoutExpired:
        try:
            os.killpg(p.pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            p.kill()
        p.communicate()
        raise
    return subprocess.CompletedProcess(cmd, p.returncode, out, err)


def ejecutar(cfg: Config, pol: Politica, prompt: str, *, esquema: dict, sistema: str, modo: str,
             con_herramientas: bool, cwd: Path, usd_max: float, timeout: int,
             correr: Callable[..., subprocess.CompletedProcess] = correr_en_grupo,
             skills_texto: str = "", mcp_tarea: tuple[Path | None, dict] | None = None,
             env_extra: dict | None = None) -> Salida:
    lim = limite_plan.activo(cfg.workdir)
    if lim:                                       # E4: con el limite del plan vigente no se llama a Claude hasta el reinicio
        return Salida(error=f"{limite_plan.ETIQUETA} until {lim['hasta']}")
    cwd.mkdir(parents=True, exist_ok=True)
    cmd = construir_comando(cfg, pol, esquema=esquema, usd_max=usd_max, modo=modo, con_herramientas=con_herramientas,
                            sistema=sistema, skills_texto=skills_texto, mcp_tarea=mcp_tarea)
    env = {**{k: v for k, v in os.environ.items() if k not in secretos.PRIVADAS}, "CLAUDE_CODE_DISABLE_AUTOUPDATE": "1", **(env_extra or {})}
    try:
        p = correr(cmd, input=prompt, capture_output=True, text=True, cwd=cwd, timeout=timeout, env=env)
    except subprocess.TimeoutExpired:
        return Salida(error=f"claude excedio {timeout}s")
    except FileNotFoundError:
        return Salida(error=f"no encuentro el ejecutable {cfg.claude_bin!r}")
    s = interpretar(p.stdout)
    if s.error and p.returncode != 0 and not p.stdout.strip():
        s.error = f"claude fallo (codigo {p.returncode}): {p.stderr.strip()[:300]}"
    if s.error and not s.datos:
        hasta = limite_plan.detectar(f"{s.error}\n{p.stderr or ''}")
        if hasta:
            marcar_limite_plan(cfg.workdir, hasta)
            s.error = f"{limite_plan.ETIQUETA} until {limite_plan._ts(hasta)}"
    return s
