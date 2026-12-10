from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from agente import jobs

BOGOTA = ZoneInfo("America/Bogota")

BUNDLE = """
bundle:
  name: demo
variables:
  destino:
    default: digest
resources:
  jobs:
    memo_agent:
      name: memo-agent
      description: Works the list.
      schedule: {quartz_cron_expression: "0 0 8,18 * * ?", timezone_id: America/Bogota, pause_status: UNPAUSED}
      max_concurrent_runs: 1
      email_notifications: {on_failure: [a@b.c]}
      tasks:
        - task_key: process
          python_wheel_task: {package_name: memo-agente, entry_point: process_google_tasks}
        - task_key: next
          depends_on: [{task_key: process}]
          run_job_task: {job_id: "${resources.jobs.digest.id}"}
        - task_key: spark
          spark_python_task: {python_file: x.py}
    digest:
      name: digest
      tasks:
        - task_key: collect
          notebook_task: {notebook_path: ./prompts/collect.md, base_parameters: {skills: "a, b", mcp_servers: gmail}}
        - task_key: write
          depends_on: [{task_key: collect}]
          notebook_task: {notebook_path: ./prompts/write.md}
"""


def cargar():
    js = jobs.parse(BUNDLE, "x.yml")
    jobs.validar_todos(js, {"a"}, {"gmail"})
    return {j.clave: j for j in js}


def test_bundle_de_databricks_se_carga_completo():
    j = cargar()
    assert set(j) == {"memo_agent", "digest"}
    m = j["memo_agent"]
    assert m.nombre == "memo-agent" and m.zona == "America/Bogota" and not m.pausado and not m.errores
    assert [t.tipo for t in m.tareas] == ["wheel", "run_job", "unsupported"]
    assert m.tarea("next").cfg["job_id"] == "digest"                      # ${resources.jobs.digest.id}
    assert m.tarea("next").depende == [("process", None)]
    assert any("spark_python_task" in a for a in m.avisos)                 # no soportado: se avisa, no se pierde


def test_skills_y_mcp_por_base_parameters_y_avisos_de_inexistentes():
    d = cargar()["digest"]
    p = jobs.parametros_tarea(d.tarea("collect"))
    assert jobs.lista(p["skills"]) == ["a", "b"] and jobs.lista(p["mcp_servers"]) == ["gmail"]
    assert any("skill 'b'" in a for a in d.avisos)


def test_ciclos_dependencias_y_run_job():
    ciclo = BUNDLE.replace("- task_key: collect\n", "- task_key: collect\n          depends_on: [{task_key: write}]\n")
    j = {x.clave: x for x in jobs.parse(ciclo)}
    assert any("circular" in e for e in j["digest"].errores)
    falta = BUNDLE.replace("depends_on: [{task_key: process}]", "depends_on: [{task_key: nada}]")
    assert any("'nada'" in e for e in jobs.parse(falta)[0].errores)
    entre = BUNDLE.replace("- task_key: write\n", "- task_key: back\n          run_job_task: {job_id: memo_agent}\n        - task_key: write\n")
    js = jobs.parse(entre)
    jobs.validar_todos(js, set(), set())
    assert any("loop" in e for e in {x.clave: x for x in js}["digest"].errores)


def test_orden_topologico_y_niveles():
    d = cargar()["digest"]
    assert [t.key for t in jobs.orden(d)] == ["collect", "write"]
    assert jobs.niveles(d) == {"collect": 0, "write": 1}


def test_forma_de_la_api_de_jobs_tambien_vale():
    js = jobs.parse("name: Mi job\ntasks:\n  - task_key: a\n    notebook_task: {notebook_path: p.md}\n")
    assert js[0].clave == "Mi_job" and js[0].tareas[0].tipo == "agent"


def test_targets_se_fusionan():
    t = "resources:\n  jobs:\n    j:\n      name: base\n      tasks: []\ntargets:\n  dev:\n    default: true\n    resources:\n      jobs:\n        j:\n          name: dev-name\n"
    assert jobs.parse(t)[0].nombre == "dev-name"


def test_cron_quartz():
    c = jobs.parse_cron("0 0 8,18 * * ?")
    ahora = datetime(2026, 5, 6, 12, 0, tzinfo=BOGOTA)
    assert jobs.ultimo_disparo(c, BOGOTA, ahora) == datetime(2026, 5, 6, 8, 0, tzinfo=BOGOTA)
    assert jobs.proximo_disparo(c, BOGOTA, ahora) == datetime(2026, 5, 6, 18, 0, tzinfo=BOGOTA)
    lv = jobs.parse_cron("0 30 9 ? * MON-WED")                          # lunes a miercoles
    assert jobs.proximo_disparo(lv, BOGOTA, datetime(2026, 5, 7, 0, 0, tzinfo=BOGOTA)).weekday() == 0   # jueves -> lunes
    assert jobs.parse_cron("0 0/15 * * * ?").minutos == frozenset({0, 15, 30, 45})
    for malo in ("* * *", "0 0 8 * * *", "0 0 8 L * ?", "0 61 8 * * ?"):
        with pytest.raises(ValueError):
            jobs.parse_cron(malo)


def test_edicion_conserva_comentarios_y_campos_desconocidos():
    txt = "# mi bundle\nresources:\n  jobs:\n    j:\n      name: n\n      email_notifications: {on_failure: [a@b.c]}  # aviso\n      schedule: {quartz_cron_expression: '0 0 8 * * ?', timezone_id: UTC}\n      tasks:\n        - task_key: a\n          notebook_task: {notebook_path: a.md}\n"
    out = jobs.poner_tarea(txt, "j", {"task_key": "b", "depends_on": [{"task_key": "a"}], "notebook_task": {"notebook_path": "b.md"}})
    assert "# mi bundle" in out and "# aviso" in out and "email_notifications" in out
    j = jobs.parse(out)[0]
    assert [t.key for t in j.tareas] == ["a", "b"] and j.tarea("b").depende == [("a", None)]
    out = jobs.quitar_tarea(out, "j", "a")
    assert [t.key for t in jobs.parse(out)[0].tareas] == ["b"] and jobs.parse(out)[0].tarea("b").depende == []
    assert jobs.parse(jobs.poner_pausa(out, "j", True))[0].pausado is True
