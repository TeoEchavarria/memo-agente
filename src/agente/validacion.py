"""Validacion DETERMINISTA de lo que hizo un agente, antes de entregarlo: el agente no puede saltarsela.

Comprobaciones: archivos prohibidos, secretos en las lineas agregadas, tamano del diff y los comandos que el dueno del
proyecto declaro (tests, linter). Los comandos vienen de la configuracion del proyecto, nunca del texto de la tarea."""
from __future__ import annotations

import fnmatch
import os
import re
import shlex
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

from . import repos, secretos
from .proyectos import Proyecto

PROHIBIDOS = (".env", ".env.*", "*.pem", "*.key", "*.p12", "*.pfx", "*.jks", "*.keystore", "id_rsa", "id_ed25519",
              ".github/workflows/*", ".git/*", ".memo-agente.yml", ".memo-agente.yaml")   # el agente no edita sus propias reglas (docs/ambientes.md)
SECRETOS = (
    (re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH |DSA |PGP )?PRIVATE KEY"), "private key"),
    (re.compile(r"\bAKIA[0-9A-Z]{16}\b"), "AWS access key"),
    (re.compile(r"\bgh[pousr]_[A-Za-z0-9]{30,}\b|\bgithub_pat_[A-Za-z0-9_]{30,}"), "GitHub token"),
    (re.compile(r"\bsk-ant-[A-Za-z0-9_-]{20,}"), "Anthropic key"),
    (re.compile(r"\bxox[abp]-[A-Za-z0-9-]{10,}"), "Slack token"),
    (re.compile(r"(?i)\b(?:api[_-]?key|secret|token|passw(?:or)?d)\b[\"']?\s*[:=]\s*[\"'][A-Za-z0-9_\-/+=]{16,}[\"']"), "hard-coded credential"),
)
MAX_LINEAS = 1500            # un diff mas grande que esto pide revision humana, no una entrega automatica
SECRETOS_ENTORNO = ("GITHUB_TOKEN", "GH_TOKEN", "CLAUDE_CODE_OAUTH_TOKEN", "MEMO_TOKEN", "ANTHROPIC_API_KEY")


@dataclass
class Resultado:
    comprobaciones: list[dict] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return all(c["ok"] for c in self.comprobaciones)

    def fallos(self) -> list[dict]:
        return [c for c in self.comprobaciones if not c["ok"]]

    def resumen(self) -> str:
        return "; ".join(f"{c['nombre']}: {'ok' if c['ok'] else 'FAILED - ' + c['detalle']}" for c in self.comprobaciones)


def _c(nombre: str, ok: bool, detalle: str = "") -> dict:
    return {"nombre": nombre, "ok": ok, "detalle": detalle[:400]}


def archivos_prohibidos(archivos: list[str], extra: tuple[str, ...] = ()) -> list[str]:
    """Los de siempre MAS los `validaciones.archivos_prohibidos` del `.memo-agente.yml` (se suman, nunca se quitan) y el propio archivo de configuracion."""
    pats = PROHIBIDOS + tuple(extra)
    return [a for a in archivos if any(fnmatch.fnmatch(a, p) or fnmatch.fnmatch(Path(a).name, p) for p in pats)]


def secretos_en(diff: str) -> list[str]:
    """Descripciones de lo que parece un secreto en las lineas AGREGADAS del diff (no devuelve el valor)."""
    hallazgos = []
    for l in diff.splitlines():
        if l.startswith("+") and not l.startswith("+++"):
            for rx, nombre in SECRETOS:
                if rx.search(l):
                    hallazgos.append(nombre)
    return sorted(set(hallazgos))


def _entorno_limpio() -> dict:
    return {k: v for k, v in os.environ.items() if k not in SECRETOS_ENTORNO and k not in secretos.PRIVADAS}


def comprobar(worktree: Path, p: Proyecto, timeout: int = 600) -> Resultado:
    r = Resultado()
    try:
        base = repos.git(["merge-base", "HEAD", f"origin/{p.rama_base}"], worktree)
        archivos = repos.git(["diff", "--name-only", base, "HEAD"], worktree).splitlines()
        diff = repos.git(["diff", base, "HEAD"], worktree)
    except repos.ErrorGit as e:
        return Resultado([_c("diff", False, str(e))])
    r.comprobaciones.append(_c("changes", bool(archivos), "" if archivos else "the agent changed nothing"))
    malos = archivos_prohibidos(archivos, tuple(p.prohibidos_extra) + ((p.config_path,) if p.config_path else ()))
    r.comprobaciones.append(_c("forbidden files", not malos, ", ".join(malos)))
    s = secretos_en(diff)
    r.comprobaciones.append(_c("secrets scan", not s, ", ".join(s)))
    lineas = sum(1 for l in diff.splitlines() if l[:1] in "+-" and l[:3] not in ("+++", "---"))
    tope = p.max_lineas or MAX_LINEAS                                  # `validaciones.max_lineas` del YAML, si lo define
    r.comprobaciones.append(_c("diff size", lineas <= tope, f"{lineas} changed lines (max {tope})"))
    for cmd in p.validar:
        try:
            c = subprocess.run(shlex.split(cmd), cwd=worktree, env=_entorno_limpio(), capture_output=True, text=True, timeout=timeout)
            cola = (c.stdout + c.stderr).strip()[-300:]
            r.comprobaciones.append(_c(cmd, c.returncode == 0, cola))
        except (OSError, ValueError, subprocess.TimeoutExpired) as e:
            r.comprobaciones.append(_c(cmd, False, str(e)))
    return r
