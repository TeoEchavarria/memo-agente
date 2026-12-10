import json
import pytest
import stat
import sys
from pathlib import Path

from agente import ejecutor as ej
from agente.config import Config, Politica
from agente.esquemas import ESQUEMA_RESULTADO

POL = Politica(herramientas=("Read", "Write", "WebSearch"),
               servidores_mcp={"gmail": ("search_threads", "create_draft"), "zernio": ("posts_list",)})


def cfg(tmp_path, **kw):
    cd = tmp_path / "config"
    cd.mkdir(exist_ok=True)
    return Config(memo_url="http://x", workdir=tmp_path / "w", config_dir=cd, prompts_dir=tmp_path, **kw)


def test_preparar_solo_expone_lectura_de_mcp(tmp_path):
    c = cfg(tmp_path)
    (c.config_dir / "mcp.json").write_text("{}")
    cmd = ej.construir_comando(c, POL, esquema=ESQUEMA_RESULTADO, usd_max=1.5, modo="preparar", con_herramientas=True, sistema="S")
    permitidas = cmd[cmd.index("--allowedTools") + 1: cmd.index("--mcp-config")]
    assert "mcp__gmail__search_threads" in permitidas and "mcp__gmail__create_draft" in permitidas
    assert "mcp__gmail__send_message" not in permitidas and "mcp__gmail" not in permitidas   # NO el servidor entero
    assert cmd[cmd.index("--permission-mode") + 1] == "dontAsk"        # lo no listado se rechaza, no se pregunta
    assert cmd[cmd.index("--max-budget-usd") + 1] == "1.50"
    assert "--strict-mcp-config" in cmd


def test_ejecutar_abre_los_servidores_aprobados(tmp_path):
    c = cfg(tmp_path)
    (c.config_dir / "mcp.json").write_text("{}")
    cmd = ej.construir_comando(c, POL, esquema=ESQUEMA_RESULTADO, usd_max=1, modo="ejecutar", con_herramientas=True, sistema="S")
    permitidas = cmd[cmd.index("--allowedTools") + 1: cmd.index("--mcp-config")]
    assert "mcp__gmail" in permitidas and "mcp__zernio" in permitidas


def test_sin_mcp_json_no_hay_mcp(tmp_path):
    cmd = ej.construir_comando(cfg(tmp_path), POL, esquema={}, usd_max=1, modo="ejecutar", con_herramientas=True, sistema="S")
    assert "--mcp-config" not in cmd and not any(a.startswith("mcp__") for a in cmd)


def test_la_sesion_siempre_va_aislada(tmp_path):
    """Regresion: sin --strict-mcp-config la sesion cargaba los MCP/hooks del equipo (111 herramientas)
    y una tarea trivial costo $1.22 y 300 mil tokens en vez de $0.02."""
    for tools in (True, False):
        for modo in ("preparar", "ejecutar"):
            cmd = ej.construir_comando(cfg(tmp_path), POL, esquema={}, usd_max=1, modo=modo, con_herramientas=tools, sistema="S")
            assert "--strict-mcp-config" in cmd
            assert cmd[cmd.index("--setting-sources") + 1] == ""


def test_triaje_va_sin_herramientas(tmp_path):
    cmd = ej.construir_comando(cfg(tmp_path), POL, esquema={}, usd_max=.2, modo="preparar", con_herramientas=False, sistema="S")
    assert cmd[cmd.index("--tools") + 1] == "" and "--allowedTools" not in cmd


def test_interpretar_ok_cuenta_tokens_de_cache_creada():
    s = ej.interpretar(json.dumps({"subtype": "success", "total_cost_usd": 0.046, "structured_output": {"estado": "hecha"},
                                   "usage": {"input_tokens": 2, "output_tokens": 55, "cache_creation_input_tokens": 11327, "cache_read_input_tokens": 900}}))
    assert s.error is None and s.datos == {"estado": "hecha"}
    assert s.tokens == 2 + 55 + 11327 and s.tokens_cache_lectura == 900 and s.usd == 0.046


def test_interpretar_usa_modelusage_porque_usage_solo_ve_la_ultima_llamada():
    """Caso real medido: usage decia 8.5k tokens, el consumo acumulado era 308k."""
    s = ej.interpretar(json.dumps({
        "subtype": "success", "structured_output": {"estado": "hecha"}, "total_cost_usd": 1.24,
        "usage": {"input_tokens": 2, "output_tokens": 327, "cache_creation_input_tokens": 8510},
        "modelUsage": {"claude-sonnet-5-5": {"inputTokens": 4, "outputTokens": 650, "cacheCreationInputTokens": 308490, "cacheReadInputTokens": 7665}}}))
    assert s.tokens == 4 + 650 + 308490 and s.tokens_cache_lectura == 7665


def test_interpretar_errores():
    assert "no es JSON" in ej.interpretar("boom").error
    assert "presupuesto" in ej.interpretar(json.dumps({"is_error": True, "subtype": "error_max_budget_usd", "result": "presupuesto agotado"})).error
    assert "estructurada" in ej.interpretar(json.dumps({"subtype": "success", "result": "hola"})).error
    # el gasto de una llamada fallida igual se contabiliza
    assert ej.interpretar(json.dumps({"is_error": True, "total_cost_usd": 0.3, "usage": {"output_tokens": 10}})).usd == 0.3


def test_ejecutar_con_claude_falso(tmp_path):
    """Un 'claude' de mentira que guarda argumentos y stdin, para ver lo que el agente le manda de verdad."""
    falso = tmp_path / "claude_falso.py"
    falso.write_text(f"""#!{sys.executable}
import json, sys
json.dump({{"argv": sys.argv[1:], "stdin": sys.stdin.read()}}, open({str(tmp_path / 'visto.json')!r}, 'w'))
print(json.dumps({{"subtype": "success", "total_cost_usd": 0.01, "structured_output": {{"estado": "hecha", "mensaje": "ok", "avance": False}},
                  "usage": {{"input_tokens": 1, "output_tokens": 1}}}}))
""")
    falso.chmod(falso.stat().st_mode | stat.S_IEXEC)
    c = cfg(tmp_path, claude_bin=str(falso))
    s = ej.ejecutar(c, POL, "PROMPT LARGO con ñ", esquema=ESQUEMA_RESULTADO, sistema="SIS", modo="preparar",
                    con_herramientas=True, cwd=tmp_path / "w" / "t1", usd_max=1, timeout=30)
    assert s.error is None and s.datos["estado"] == "hecha"
    visto = json.loads((tmp_path / "visto.json").read_text())
    assert visto["stdin"] == "PROMPT LARGO con ñ"          # el prompt viaja por stdin, no por argv
    assert "SIS" in visto["argv"] and "-p" in visto["argv"]


def test_ejecutar_sin_binario_y_con_timeout(tmp_path):
    c = cfg(tmp_path, claude_bin="/no/existe/claude")
    s = ej.ejecutar(c, POL, "p", esquema={}, sistema="S", modo="preparar", con_herramientas=False, cwd=tmp_path / "x", usd_max=1, timeout=5)
    assert "no encuentro" in s.error
    lento = tmp_path / "lento.py"
    lento.write_text(f"#!{sys.executable}\nimport time; time.sleep(5)\n")
    lento.chmod(lento.stat().st_mode | stat.S_IEXEC)
    s = ej.ejecutar(cfg(tmp_path, claude_bin=str(lento)), POL, "p", esquema={}, sistema="S", modo="preparar",
                    con_herramientas=False, cwd=tmp_path / "y", usd_max=1, timeout=1)
    assert "excedio" in s.error


def test_al_vencer_el_tiempo_muere_todo_el_grupo(tmp_path):
    """Un hijo del proceso principal no puede sobrevivir al timeout."""
    import os, subprocess, time
    from agente.ejecutor import correr_en_grupo
    pidfile = tmp_path / "hijo.pid"
    with pytest.raises(subprocess.TimeoutExpired):
        correr_en_grupo(["sh", "-c", f"sleep 60 & echo $! > {pidfile}; wait"], timeout=1)
    hijo = int(pidfile.read_text())
    for _ in range(20):
        try:
            os.kill(hijo, 0)
        except ProcessLookupError:
            return
        time.sleep(0.1)
    pytest.fail("el proceso hijo sigue vivo tras el timeout")


def test_bash_solo_con_patrones_de_la_politica(tmp_path):
    """Sin `bash` en la politica no hay Bash; con patrones, Bash entra a --tools y solo esos patrones se permiten."""
    sin = ej.construir_comando(cfg(tmp_path), POL, esquema={}, usd_max=1, modo="preparar", con_herramientas=True, sistema="S")
    assert "Bash" not in sin[sin.index("--tools") + 1].split(",")
    pol = Politica(herramientas=("Read",), servidores_mcp={}, bash=("git status:*", "git push origin claude/*"))
    cmd = ej.construir_comando(cfg(tmp_path), pol, esquema={}, usd_max=1, modo="preparar", con_herramientas=True, sistema="S")
    assert "Bash" in cmd[cmd.index("--tools") + 1].split(",")
    assert "Bash(git push origin claude/*)" in cmd and "Bash(git status:*)" in cmd
    assert "Bash" not in cmd[cmd.index("--allowedTools") + 1:]   # nunca Bash a secas
