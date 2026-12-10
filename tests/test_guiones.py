import sys
from pathlib import Path

from agente import guiones


def script(tmp_path, texto):
    p = tmp_path / "s.py"
    p.write_text(texto)
    return p


def test_ejecuta_y_pasa_argumentos(tmp_path):
    r = guiones.ejecutar(script(tmp_path, "import sys; print('hola', sys.argv[1])"), ["mundo"], tmp_path / "w", 10)
    assert r == {"estado": "Succeeded", "output": "hola mundo", "error": None}


def test_entorno_limpio_sin_credenciales(tmp_path, monkeypatch):
    for k in ("MEMO_TOKEN", "GITHUB_TOKEN", "CLAUDE_CODE_OAUTH_TOKEN", "AWS_SECRET_ACCESS_KEY"):
        monkeypatch.setenv(k, "valor-secreto-123")
    r = guiones.ejecutar(script(tmp_path, "import os; print(sorted(k for k in os.environ if 'TOKEN' in k or 'SECRET' in k))"), [], tmp_path / "w", 10)
    assert r["output"] == "[]" and "valor-secreto" not in r["output"]


def test_error_y_timeout(tmp_path):
    r = guiones.ejecutar(script(tmp_path, "raise SystemExit('boom')"), [], tmp_path / "w", 10)
    assert r["estado"] == "Failed" and "boom" in r["error"]
    r = guiones.ejecutar(script(tmp_path, "import time; time.sleep(30)"), [], tmp_path / "w", 1)
    assert r["estado"] == "Failed" and "exceeded" in r["error"]
