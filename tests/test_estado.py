import json

from agente import estado
from agente.config import Config, Politica

POL = Politica(herramientas=("Read",), servidores_mcp={})


def cfg(tmp_path, **kw):
    return Config(memo_url="http://x", workdir=tmp_path / "w", config_dir=tmp_path / "c", **kw)


def test_solo_booleanos_y_nunca_valores(tmp_path):
    env = {"GITHUB_TOKEN": "ghp_SECRETO123", "CLAUDE_CONFIG_DIR": str(tmp_path / "cl")}
    (tmp_path / "cl").mkdir()
    (tmp_path / "cl" / ".credentials.json").write_text('{"token": "OTRO_SECRETO"}')
    c = cfg(tmp_path, mlflow_uri="http://mlflow:5000")
    assert estado.escribir(c, POL, env) is True
    texto = (c.workdir / "conexiones.json").read_text()
    d = json.loads(texto)
    assert d["claude_sesion"] is True and d["github_token"] is True and d["mlflow"] is True and d["mcp_config"] is False
    assert "SECRETO" not in texto and "ghp_" not in texto             # ningun valor se filtra
    assert all(isinstance(v, bool) for k, v in d.items() if k != "actualizado")


def test_sin_credenciales_ni_token_todo_falso(tmp_path):
    c = cfg(tmp_path)
    estado.escribir(c, POL, {"CLAUDE_CONFIG_DIR": str(tmp_path / "no-existe")})
    d = json.loads((c.workdir / "conexiones.json").read_text())
    assert (d["claude_sesion"], d["github_token"], d["mlflow"]) == (False, False, False)


def test_detecta_mcp_json(tmp_path):
    (tmp_path / "c").mkdir()
    (tmp_path / "c" / "mcp.json").write_text("{}")
    c = cfg(tmp_path)
    estado.escribir(c, POL, {})
    assert json.loads((c.workdir / "conexiones.json").read_text())["mcp_config"] is True


def test_escritura_atomica_no_deja_temporales_y_no_lanza(tmp_path):
    c = cfg(tmp_path)
    estado.escribir(c, POL, {})
    assert [p.name for p in c.workdir.iterdir()] == ["conexiones.json"]
    bloqueado = tmp_path / "archivo"
    bloqueado.write_text("x")                                           # workdir apunta a un archivo: debe devolver False, no romper
    assert estado.escribir(cfg(tmp_path).__class__(memo_url="http://x", workdir=bloqueado / "w"), POL, {}) is False
