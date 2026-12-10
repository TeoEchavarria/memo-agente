import json
from pathlib import Path

from agente import entrada, jobs, runner
from test_runner import montar

CONFIG = Path(__file__).resolve().parents[1] / "config"


def test_leer_resultado():
    assert entrada.leer_resultado('hola\n##RESULT {"estado": "ok", "usd": 1.5}\n') == {"estado": "ok", "usd": 1.5}
    assert entrada.leer_resultado("sin marca") is None and entrada.leer_resultado("##RESULT {roto") is None


def test_memo_agent_esta_ligado_a_un_archivo_que_existe():
    js = {j.clave: j for j in jobs.parse((CONFIG / "jobs" / "memo-agent.yml").read_text())}
    t = js["memo_agent"].tareas[0]
    assert t.tipo == "script" and jobs.es_de_confianza(t) and jobs.es_pipeline_google(t) and jobs.es_de_memo(js["memo_agent"])
    assert (CONFIG / "workspace" / t.cfg["python_file"].removeprefix("/Workspace/")).is_file()
    assert not js["memo_agent"].avisos


def test_script_de_confianza_informa_costo_y_ve_el_entorno(tmp_path, monkeypatch):
    monkeypatch.setenv("MEMO_TOKEN", "valor-de-prueba")
    ruta = "/Workspace/memo-agente/system/process_google_tasks.py"
    yml = f"""resources:
  jobs:
    j:
      name: j
      tasks:
        - task_key: p
          spark_python_task: {{python_file: {ruta}}}
"""
    codigo = ('import os, json\nassert os.environ["MEMO_TOKEN"] == "valor-de-prueba" and os.environ["AGENTE_JOB"] == "j"\n'
              'print("##RESULT " + json.dumps({"estado": "ok", "tareas": ["a", "b"], "usd": 0.25, "tokens": 120}))\n')
    cfg, por, ctx = montar(tmp_path, yml, {ruta: codigo})
    r = runner.correr_job(ctx, por["j"], "programada")
    fila = ctx.estado.job("j")["runs"][0]["tareas"][0]
    assert r["estado"] == "Succeeded" and (fila["usd"], fila["tokens"]) == (0.25, 120) and fila["salida"] == "2 task(s) worked"


def test_script_normal_no_ve_el_entorno(tmp_path, monkeypatch):
    monkeypatch.setenv("MEMO_TOKEN", "valor-de-prueba")
    ruta = "/Workspace/memo-agente/j/a.py"
    yml = f"resources:\n  jobs:\n    j:\n      name: j\n      tasks:\n        - task_key: p\n          spark_python_task: {{python_file: {ruta}}}\n"
    cfg, por, ctx = montar(tmp_path, yml, {ruta: 'import os\nassert "MEMO_TOKEN" not in os.environ\nprint("limpio")\n'})
    assert runner.correr_job(ctx, por["j"], "manual")["estado"] == "Succeeded"
