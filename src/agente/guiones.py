"""Ejecuta un script .py del workspace como una task (`spark_python_task: {python_file, parameters}`).

NO es un sandbox: corre con el Python del contenedor del agente y, por tanto, con lo que ese contenedor puede leer.
Lo que si hace: entorno LIMPIO (sin las variables con credenciales), carpeta de trabajo propia, tiempo maximo y
muerte del grupo de procesos al vencer. Solo lo edita quien ya controla al agente (la propia interfaz local)."""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

from .ejecutor import correr_en_grupo

SALIDA_MAX = 4000
VARIABLES = ("PATH", "LANG", "LC_ALL", "TZ")


def entorno_limpio(extra: dict | None = None) -> dict:
    env = {k: os.environ[k] for k in VARIABLES if k in os.environ}
    env.update({"PYTHONIOENCODING": "utf-8", "PYTHONDONTWRITEBYTECODE": "1", "HOME": "/tmp"})
    env.update(extra or {})
    return env


def ejecutar(script: Path, args: list[str], cwd: Path, timeout: int, extra_env: dict | None = None,
             correr=correr_en_grupo, confianza: bool = False) -> dict:
    """{estado: Succeeded|Failed, output, error}. Nunca lanza.

    `confianza=True` (solo los scripts de `/Workspace/memo-agente/system/`): entorno completo del worker y `import agente`."""
    cwd.mkdir(parents=True, exist_ok=True)
    cmd = [sys.executable, *([] if confianza else ["-I"]), str(script), *args]   # -I: ignora PYTHONPATH y el directorio del script en sys.path
    env = {**os.environ, **(extra_env or {})} if confianza else entorno_limpio(extra_env)
    try:
        p = correr(cmd, capture_output=True, text=True, cwd=str(cwd), timeout=timeout or 600, env=env)
    except subprocess.TimeoutExpired:
        return {"estado": "Failed", "output": "", "error": f"The script exceeded {timeout or 600}s."}
    except OSError as e:
        return {"estado": "Failed", "output": "", "error": f"Could not start the script: {e}"}
    salida = (p.stdout or "").strip()
    if p.returncode != 0:
        return {"estado": "Failed", "output": salida[-SALIDA_MAX:], "error": ((p.stderr or "").strip() or f"Exit code {p.returncode}")[-SALIDA_MAX:]}
    return {"estado": "Succeeded", "output": salida[-SALIDA_MAX:], "error": None}
