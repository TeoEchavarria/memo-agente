from pathlib import Path

from agente import declaracion

CONFIG = Path(__file__).resolve().parents[1] / "config"


def test_las_semillas_del_repo_son_validas(tmp_path):
    todos, rotos = declaracion.cargar_jobs(tmp_path, CONFIG)
    assert not rotos
    assert {j.clave for j in todos} == {"memo_agent", "digest"}
    assert all(not j.errores and not j.avisos for j in todos)           # skills y prompts existen
    assert {s["name"] for s in declaracion.listar_skills(tmp_path, CONFIG)} == {"concise-summary", "repo-recon"}
    assert declaracion.leer_prompt(tmp_path, CONFIG, "/Workspace/memo-agente/digest/collect.md")
