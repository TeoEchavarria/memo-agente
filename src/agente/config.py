"""Configuracion del agente (variables de entorno + archivos de config/)."""
from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[2]


@dataclass(frozen=True)
class Config:
    memo_url: str
    memo_token: str = ""
    workdir: Path = Path("/work")
    config_dir: Path = RAIZ / "config"
    prompts_dir: Path = RAIZ / "prompts"
    claude_bin: str = "claude"
    modelo: str = ""
    zona: str = "America/Bogota"
    poll_segundos: int = 180
    triaje_previo: bool = True

    @classmethod
    def desde_entorno(cls, env: dict | None = None) -> "Config":
        env = os.environ if env is None else env
        url = env.get("MEMO_URL", "").strip()
        if not url:
            raise ValueError("falta MEMO_URL (la API desplegada de Memo)")
        return cls(
            memo_url=url.rstrip("/"),
            memo_token=env.get("MEMO_TOKEN", "").strip(),
            workdir=Path(env.get("WORKDIR", "/work")),
            config_dir=Path(env.get("CONFIG_DIR", str(RAIZ / "config"))),
            prompts_dir=Path(env.get("PROMPTS_DIR", str(RAIZ / "prompts"))),
            claude_bin=env.get("CLAUDE_BIN", "claude"),
            modelo=env.get("CLAUDE_MODEL", "").strip(),
            zona=env.get("ZONA", "America/Bogota"),
            poll_segundos=max(30, int(env.get("POLL_SEGUNDOS", "180"))),
            triaje_previo=env.get("TRIAJE_PREVIO", "1") not in ("0", "false", "no"),
        )

    @property
    def memoria_dir(self) -> Path:
        return self.workdir / "memoria"

    @property
    def espacio_dir(self) -> Path:
        return self.workdir / "espacio"

    @property
    def estado_path(self) -> Path:
        return self.workdir / "estado.json"


@dataclass(frozen=True)
class Politica:
    """Que puede tocar el agente. Se lee de config/politica.json."""
    herramientas: tuple[str, ...]
    servidores_mcp: dict[str, tuple[str, ...]]      # servidor -> herramientas de SOLO LECTURA
    usd_triaje: float = 0.25
    segundos_por_tarea: int = 900
    bash: tuple[str, ...] = ()                      # patrones de Bash permitidos (p. ej. 'git status:*'); vacio = sin Bash

    @classmethod
    def cargar(cls, cfg: Config) -> "Politica":
        p = cfg.config_dir / "politica.json"
        d = json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}
        return cls(
            herramientas=tuple(d.get("herramientas", ["Read", "Write", "Edit", "Glob", "Grep", "WebSearch", "WebFetch"])),
            servidores_mcp={k: tuple(v.get("lectura", [])) for k, v in d.get("servidores_mcp", {}).items()},
            usd_triaje=float(d.get("usd_triaje", 0.25)),
            segundos_por_tarea=int(d.get("segundos_por_tarea", 900)),
            bash=tuple(d.get("bash", ())),
        )

    def mcp_config(self, cfg: Config) -> Path | None:
        p = cfg.config_dir / "mcp.json"
        return p if p.exists() else None
