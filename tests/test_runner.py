import json
from pathlib import Path

from agente import declaracion, jobs, programador, runner
from agente.config import Config, Politica
from agente.ejecutor import Salida

POL = Politica(herramientas=("Read",), servidores_mcp={"gmail": ("search_threads",)})


class Api:
    def __init__(self, horarios=()):
        self.horarios, self.cerradas = list(horarios), []

    def iniciar_corrida(self, d):
        return {"corrida_id": "c1", "usd_corrida": 1.0}

    def cerrar_corrida(self, cid, **k):
        self.cerradas.append(k)

    def config(self):
        return {"config": {"horarios": self.horarios}, "permitido": True}

    def pedido(self):
        return False


def montar(tmp_path, yml, prompts=None):
    cfg = Config(memo_url="http://x", workdir=tmp_path / "w", config_dir=tmp_path / "c", ajustes_dir=tmp_path / "a")
    (cfg.ajustes_dir / "jobs").mkdir(parents=True)
    (cfg.ajustes_dir / "jobs" / "t.yml").write_text(yml)
    for ruta, txt in (prompts or {}).items():
        declaracion.guardar_prompt(cfg.ajustes_dir, ruta, txt)
    todos, _ = declaracion.cargar_jobs(cfg.ajustes_dir, cfg.config_dir)
    por = {j.clave: j for j in todos}
    return cfg, por, runner.Ctx(cfg, Api(), POL, runner.Estado(cfg), por)


def agente(task_key, prompt, deps=(), extra=""):
    d = "".join(f"\n          depends_on: [{{task_key: {x}}}]" for x in deps)
    return f"""        - task_key: {task_key}{d}
          notebook_task: {{notebook_path: {prompt}, base_parameters: {{{extra}}}}}\n"""


def test_encadenado_pasa_la_salida_y_registra_estados(tmp_path, monkeypatch):
    vistos = []

    def falso(cfg, pol, prompt, **k):
        vistos.append(prompt)
        return Salida(datos={"result": "LISTA"}, tokens=10, usd=0.1)
    monkeypatch.setattr(runner, "ejecutar", falso)
    yml = "resources:\n  jobs:\n    j:\n      name: j\n      tasks:\n" + agente("a", "./p/a.md") + agente("b", "./p/b.md", ["a"])
    cfg, por, ctx = montar(tmp_path, yml, {"p/a.md": "colecta", "p/b.md": "usa {{tasks.a.values.output}}"})
    r = runner.correr_job(ctx, por["j"], "manual")
    assert r["estado"] == "Succeeded" and r["tokens"] == 20
    assert vistos == ["colecta", "usa LISTA"]
    run = ctx.estado.job("j")["runs"][0]
    assert [t["estado"] for t in run["tareas"]] == ["Succeeded", "Succeeded"] and run["estado"] == "Succeeded"
    assert json.loads((cfg.workdir / "jobs-estado.json").read_text())["jobs"]["j"]["runs"][0]["id"] == r["id"]


def test_fallo_salta_las_dependientes(tmp_path, monkeypatch):
    monkeypatch.setattr(runner, "ejecutar", lambda *a, **k: Salida(error="boom"))
    yml = "resources:\n  jobs:\n    j:\n      name: j\n      tasks:\n" + agente("a", "./p/a.md") + agente("b", "./p/b.md", ["a"])
    cfg, por, ctx = montar(tmp_path, yml, {"p/a.md": "x", "p/b.md": "y"})
    r = runner.correr_job(ctx, por["j"], "manual")
    estados = {t["key"]: t["estado"] for t in ctx.estado.job("j")["runs"][0]["tareas"]}
    assert r["estado"] == "Failed" and estados == {"a": "Failed", "b": "Upstream failed"}


def test_run_job_encadena_jobs_y_condition_elige_rama(tmp_path, monkeypatch):
    monkeypatch.setattr(runner, "ejecutar", lambda *a, **k: Salida(datos={"result": "5"}))
    yml = """resources:
  jobs:
    padre:
      name: padre
      tasks:
        - task_key: c
          condition_task: {op: GREATER_THAN, left: "3", right: "2"}
        - task_key: si
          depends_on: [{task_key: c, outcome: "true"}]
          run_job_task: {job_id: hijo}
        - task_key: otra
          depends_on: [{task_key: c, outcome: "false"}]
          run_job_task: {job_id: hijo}
    hijo:
      name: hijo
      tasks:
""" + agente("x", "./p/x.md")
    cfg, por, ctx = montar(tmp_path, yml, {"p/x.md": "hola"})
    r = runner.correr_job(ctx, por["padre"], "manual")
    estados = {t["key"]: t["estado"] for t in ctx.estado.job("padre")["runs"][0]["tareas"]}
    assert estados == {"c": "Succeeded", "si": "Succeeded", "otra": "Excluded"} and r["estado"] == "Succeeded"
    assert ctx.estado.job("hijo")["runs"][0]["estado"] == "Succeeded"


def test_tipo_no_soportado_se_salta_y_run_if_all_done_corre_igual(tmp_path, monkeypatch):
    monkeypatch.setattr(runner, "ejecutar", lambda *a, **k: Salida(datos={"result": "ok"}))
    yml = """resources:
  jobs:
    j:
      name: j
      tasks:
        - task_key: sql
          sql_task: {warehouse_id: x}
        - task_key: despues
          run_if: ALL_DONE
          depends_on: [{task_key: sql}]
          notebook_task: {notebook_path: ./p/a.md}
"""
    cfg, por, ctx = montar(tmp_path, yml, {"p/a.md": "x"})
    runner.correr_job(ctx, por["j"], "manual")
    estados = {t["key"]: t["estado"] for t in ctx.estado.job("j")["runs"][0]["tareas"]}
    assert estados == {"sql": "Skipped", "despues": "Succeeded"}


def test_skills_y_solo_los_mcp_pedidos_llegan_al_comando(tmp_path, monkeypatch):
    capt = {}

    def falso(cfg, pol, prompt, **k):
        capt.update(k)
        return Salida(datos={"result": "ok"})
    monkeypatch.setattr(runner, "ejecutar", falso)
    declaracion.guardar_skill(tmp_path / "a", "mi-skill", "---\nname: mi-skill\ndescription: Use it.\n---\nSe breve.\n")
    declaracion.guardar_mcp(tmp_path / "a", "gmail", {"command": "x", "env": {"K": "secreto"}}, ["search_threads"])
    declaracion.guardar_mcp(tmp_path / "a", "drive", {"command": "y"}, [])
    yml = "resources:\n  jobs:\n    j:\n      name: j\n      tasks:\n" + agente("a", "./p/a.md", extra="skills: mi-skill, mcp_servers: gmail")
    cfg, por, ctx = montar(tmp_path, yml, {"p/a.md": "x"})
    runner.correr_job(ctx, por["j"], "manual")
    assert "Se breve." in capt["skills_texto"]
    mcp, lectura = capt["mcp_tarea"]
    assert list(json.loads(Path(mcp).read_text())["mcpServers"]) == ["gmail"]       # drive no se carga
    assert lectura == {"gmail": ("search_threads",)}
    from agente.ejecutor import construir_comando
    cmd = construir_comando(cfg, POL, esquema={}, usd_max=1, modo="preparar", con_herramientas=True, sistema="S",
                            skills_texto=capt["skills_texto"], mcp_tarea=capt["mcp_tarea"])
    assert "mcp__gmail__search_threads" in cmd and not any("drive" in c for c in cmd)


def test_programador_cron_pausa_run_now_una_sola_vez(tmp_path, monkeypatch):
    from datetime import datetime, timedelta
    from zoneinfo import ZoneInfo
    llamadas = []
    monkeypatch.setattr(runner, "correr_job", lambda ctx, j, d, *a, **k: llamadas.append((j.clave, d)) or {"id": "1", "estado": "Succeeded", "usd": 0, "tokens": 0, "reintentar": False})
    yml = """resources:
  jobs:
    cron:
      name: cron
      schedule: {quartz_cron_expression: "0 0 8 * * ?", timezone_id: America/Bogota}
      tasks: [{task_key: a, notebook_task: {notebook_path: ./p/a.md}}]
    pausado:
      name: pausado
      schedule: {quartz_cron_expression: "0 0 8 * * ?", timezone_id: America/Bogota, pause_status: PAUSED}
      tasks: [{task_key: a, notebook_task: {notebook_path: ./p/a.md}}]
"""
    cfg, por, ctx = montar(tmp_path, yml, {"p/a.md": "x"})
    tz = ZoneInfo("America/Bogota")
    t0 = datetime(2026, 5, 6, 7, 0, tzinfo=tz)
    horas = iter([t0, t0 + timedelta(hours=2), t0 + timedelta(hours=3), t0 + timedelta(hours=4)])
    declaracion.pedir_corrida(cfg.ajustes_dir, "pausado")
    programador.bucle_jobs(cfg, Api(), POL, dormir=lambda s: None, ahora_fn=lambda: next(horas), vueltas=4)
    assert llamadas.count(("cron", "programada")) == 1                      # primer arranque no dispara; a las 9 dispara una vez
    assert llamadas.count(("pausado", "manual")) == 1                       # Run now funciona en pausa y no se repite
    assert not any(c == "pausado" and d == "programada" for c, d in llamadas)


def test_script_py_task_suelta_y_desactivada(tmp_path, monkeypatch):
    monkeypatch.setattr(runner, "ejecutar", lambda *a, **k: Salida(datos={"result": "ok"}))
    yml = """resources:
  jobs:
    j:
      name: j
      parameters: [{name: quien, default: mundo}]
      tasks:
        - task_key: py
          spark_python_task: {python_file: /Workspace/memo-agente/j/hola.py, parameters: ["{{job.parameters.quien}}"]}
        - task_key: apagada
          disabled: true
          depends_on: [{task_key: py}]
          notebook_task: {notebook_path: /Workspace/memo-agente/j/a.md}
        - task_key: despues
          depends_on: [{task_key: py}]
          notebook_task: {notebook_path: /Workspace/memo-agente/j/a.md}
"""
    cfg, por, ctx = montar(tmp_path, yml, {"/Workspace/memo-agente/j/a.md": "x", "/Workspace/memo-agente/j/hola.py": "import sys; print('hola ' + sys.argv[1])"})
    r = runner.correr_job(ctx, por["j"], "manual")
    run = ctx.estado.job("j")["runs"][0]
    estados = {t["key"]: t["estado"] for t in run["tareas"]}
    assert estados == {"py": "Succeeded", "apagada": "Skipped", "despues": "Succeeded"} and r["estado"] == "Succeeded"
    assert run["parametros"] == {"quien": "mundo"}
    # parametros distintos y task suelta: solo corre esa, sin mirar dependencias
    runner.correr_job(ctx, por["j"], "manual", {"quien": "Teo"}, solo="despues")
    run2 = ctx.estado.job("j")["runs"][0]
    assert [t["key"] for t in run2["tareas"]] == ["despues"] and run2["parametros"]["quien"] == "Teo"
    runner.correr_job(ctx, por["j"], "manual", {"quien": "Teo"}, solo="py")
    assert ctx.estado.job("j")["runs"][0]["tareas"][0]["estado"] == "Succeeded"
    r = runner.correr_job(ctx, por["j"], "manual", solo="no-existe")
    assert r["estado"] == "Failed"
