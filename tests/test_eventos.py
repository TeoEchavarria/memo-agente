import json

from agente import eventos, runner
from test_runner import montar

SCRIPT = '''import json, os
ruta = os.environ["AGENTE_EVENTOS"]
with open(ruta, "a") as f:
    f.write(json.dumps({"t": "2026-01-01T00:00:00+00:00", "tipo": "proyecto", "texto": "Project web", "recurso": "web"}) + "\\n")
    f.write(json.dumps({"t": "2026-01-01T00:00:01+00:00", "tipo": "archivo_modificado", "texto": "Changed a.py", "recurso": "a.py"}) + "\\n")
    f.write(json.dumps({"t": "2026-01-01T00:00:02+00:00", "tipo": "inventado", "texto": "x"}) + "\\n")
    f.write("basura sin json\\n")
print("listo")
'''


def test_emitir_sin_variable_no_hace_nada(monkeypatch, tmp_path):
    monkeypatch.delenv(eventos.VARIABLE, raising=False)
    eventos.emitir("proyecto", "x")                       # no lanza ni crea archivos
    assert not list(tmp_path.iterdir())


def test_emitir_leer_y_recursos(monkeypatch, tmp_path):
    ruta = tmp_path / "e.jsonl"
    monkeypatch.setenv(eventos.VARIABLE, str(ruta))
    eventos.emitir("proyecto", "P", recurso="web")
    eventos.emitir("archivo_modificado", "A", recurso="a.py")
    eventos.emitir("archivo_modificado", "A de nuevo", recurso="a.py")
    eventos.emitir("tipo-invalido", "ignorado")
    evs, pos = eventos.leer(ruta)
    assert [e["tipo"] for e in evs] == ["proyecto", "archivo_modificado", "archivo_modificado"] and pos == 3
    assert eventos.leer(ruta, pos) == ([], 3)
    assert eventos.recursos(evs) == {"archivos": ["a.py"], "ramas": [], "prs": [], "ambientes": [], "agentes": [], "proyectos": ["web"]}


def test_script_de_confianza_publica_eventos_en_el_run(tmp_path):
    yml = """resources:
  jobs:
    j:
      name: j
      tasks:
        - task_key: sistema
          spark_python_task: {python_file: /Workspace/memo-agente/system/pasos.py}
"""
    cfg, por, ctx = montar(tmp_path, yml, {"/Workspace/memo-agente/system/pasos.py": SCRIPT})
    r = runner.correr_job(ctx, por["j"], "manual")
    run = ctx.estado.job("j")["runs"][0]
    assert r["estado"] == "Succeeded"
    assert [e["tipo"] for e in run["eventos"]] == ["proyecto", "archivo_modificado"]        # lo desconocido y lo roto se descartan
    assert run["recursos"]["archivos"] == ["a.py"] and run["recursos"]["proyectos"] == ["web"]
    assert not list((cfg.workdir / "eventos").glob("*.jsonl"))                              # el archivo temporal se limpia
