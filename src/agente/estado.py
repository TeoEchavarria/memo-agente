"""Estado de las conexiones del agente, para que la interfaz (contenedor aparte) pueda mostrarlo.

La interfaz no ve el login de Claude ni el token de GitHub: viven en este contenedor. Aqui se escribe
`/work/conexiones.json` con SOLO booleanos y la hora. Nunca se guarda ningun valor."""
from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path

from .config import Config, Politica


def _credenciales_claude(env: dict) -> Path:
    base = Path(env.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")
    return base / ".credentials.json"


def conexiones(cfg: Config, pol: Politica, env: dict | None = None) -> dict:
    env = os.environ if env is None else env
    return {
        "claude_sesion": _credenciales_claude(env).exists() or bool(env.get("CLAUDE_CODE_OAUTH_TOKEN", "").strip()),
        "github_token": bool(env.get("GITHUB_TOKEN", "").strip()),
        "mcp_config": pol.mcp_config(cfg) is not None,
        "mlflow": bool(cfg.mlflow_uri),
        "actualizado": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }


def escribir(cfg: Config, pol: Politica, env: dict | None = None) -> bool:
    """Escritura atomica (un corte de luz no deja el JSON a medias). Nunca lanza."""
    try:
        cfg.workdir.mkdir(parents=True, exist_ok=True)
        destino = cfg.workdir / "conexiones.json"
        tmp = destino.with_suffix(".tmp")
        tmp.write_text(json.dumps(conexiones(cfg, pol, env)), encoding="utf-8")
        os.replace(tmp, destino)
        return True
    except OSError:
        return False
