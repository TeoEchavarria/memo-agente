import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import httpx
import pytest

from agente import ajustes

CONFIG = Path(__file__).resolve().parents[1] / "config"
H = {"X-Requested-With": "memo-agente"}


@pytest.fixture
def srv(tmp_path):
    def arrancar(env=None):
        s = ajustes.servir(0, tmp_path, {**(env or {})}, CONFIG)
        threading.Thread(target=s.serve_forever, daemon=True).start()
        arrancar.cerrar.append(s)
        return httpx.Client(base_url=f"http://127.0.0.1:{s.server_address[1]}", timeout=5), tmp_path
    arrancar.cerrar = []
    yield arrancar
    for s in arrancar.cerrar:
        s.shutdown()


def test_defensas(srv):
    c, _ = srv()
    assert c.get("/connections").status_code == 200
    assert c.get("/connections", headers={"Host": "evil.com"}).status_code == 403            # DNS rebinding
    assert c.put("/connections/github", json={"token": "x" * 20}).status_code == 403          # sin cabecera
    assert c.put("/connections/github", json={"token": "x" * 20}, headers={**H, "Origin": "http://evil.com"}).status_code == 403
    assert c.put("/connections/github", content=b"{}", headers=H).status_code == 400          # no es JSON
    assert c.post("/connections/github", headers=H).status_code == 405
    ro, _ = srv({"UI_SOLO_LECTURA": "1"})
    assert ro.put("/connections/github", json={"token": "x" * 20}, headers=H).status_code == 403
    assert ro.get("/jobs").status_code == 200


def test_conexiones_nunca_devuelven_valores(srv):
    c, d = srv()
    secreto = "ghp_SECRETO1234567890"
    r = c.put("/connections/github", json={"token": secreto}, headers=H)
    assert r.status_code == 200 and r.json()["github"]["token"] == "ui" and secreto not in r.text
    assert secreto not in c.get("/connections").text
    assert oct((d / "conexiones.json").stat().st_mode & 0o777) == "0o600"
    assert c.put("/connections/github", json={"token": "corto"}, headers=H).status_code == 400
    r = c.put("/connections/memo", json={"url": "https://memo.example.org/", "token": "t" * 12}, headers=H)
    assert r.json()["memo"] == {"host": "memo.example.org", "url": "ui", "token": "ui"}
    c.put("/connections/memo", json={"url": "https://otro.example.org"}, headers=H)             # token vacio conserva el anterior
    assert json.loads((d / "conexiones.json").read_text())["memo"]["token"] == "t" * 12
    assert c.put("/connections/memo", json={"url": "ftp://x"}, headers=H).status_code == 400
    assert c.delete("/connections/github", headers=H).json()["github"]["token"] is None


def test_proxy_de_memo_usa_el_token_guardado(srv):
    visto = {}

    class Memo(BaseHTTPRequestHandler):
        def do_GET(self):
            visto["auth"], visto["ruta"] = self.headers.get("Authorization"), self.path
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(b'{"permitido": true}')
        log_message = lambda *a: None
    memo = HTTPServer(("127.0.0.1", 0), Memo)
    threading.Thread(target=memo.serve_forever, daemon=True).start()
    c, _ = srv()
    assert c.get("/memo/config").status_code == 503                                          # sin configurar
    c.put("/connections/memo", json={"url": f"http://127.0.0.1:{memo.server_address[1]}", "token": "tok-123456"}, headers=H)
    r = c.get("/memo/config?x=1")
    assert r.json() == {"permitido": True} and visto == {"auth": "Bearer tok-123456", "ruta": "/api/claude/config?x=1"}
    assert c.get("/memo/../etc").status_code in (400, 404)
    memo.shutdown()


def test_jobs_crear_editar_tareas_pausar_correr_borrar(srv):
    c, d = srv()
    lista = c.get("/jobs").json()
    assert {j["key"] for j in lista["jobs"]} == {"memo_agent", "digest"} and not lista["broken_files"]
    assert c.get("/jobs/digest").json()["yaml"].startswith("# Ejemplo")
    # crear desde plantilla, anadir una tarea con prompt, encadenar con run_job
    r = c.put("/jobs/nuevo", json={"name": "Nuevo job"}, headers=H)
    assert r.status_code == 200 and r.json()["tasks"][0]["key"] == "main"
    tarea = {"depends_on": [{"task_key": "main"}], "notebook_task": {"notebook_path": "./prompts/nuevo/extra.md", "base_parameters": {"skills": "concise-summary"}}}
    r = c.put("/jobs/nuevo/tasks/extra", json={"task": tarea, "prompt": "Say hi"}, headers=H)
    assert r.status_code == 200 and [t["key"] for t in r.json()["tasks"]] == ["main", "extra"]
    assert r.json()["prompts"]["extra"] == "Say hi" and r.json()["tasks"][1]["skills"] == ["concise-summary"]
    assert c.put("/jobs/nuevo/tasks/mala", json={"task": {"depends_on": [{"task_key": "fantasma"}], "notebook_task": {"notebook_path": "x.md"}}}, headers=H).status_code == 400
    enc = {"depends_on": [{"task_key": "extra"}], "run_job_task": {"job_id": "digest"}}
    assert c.put("/jobs/nuevo/tasks/luego", json={"task": enc}, headers=H).json()["tasks"][2]["target_job"] == "digest"
    ciclo = {"run_job_task": {"job_id": "nuevo"}}
    assert c.put("/jobs/digest/tasks/vuelta", json={"task": ciclo}, headers=H).status_code == 400   # bucle entre jobs
    assert c.get("/jobs/digest").json()["tasks"][-1]["key"] == "write"                             # no se escribio
    # pausa necesita schedule; digest ya lo tiene
    assert c.post("/jobs/digest/resume", headers=H).json()["paused"] is False
    assert c.post("/jobs/nuevo/pause", headers=H).status_code == 400
    assert c.post("/jobs/nuevo/run", headers=H).status_code == 202
    assert len(list((d / "pedidos").glob("*.json"))) == 1
    assert c.delete("/jobs/nuevo/tasks/luego", headers=H).status_code == 200
    assert c.delete("/jobs/nuevo", headers=H).status_code == 200
    assert "nuevo" not in {j["key"] for j in c.get("/jobs").json()["jobs"]}
    # YAML roto o con claves duplicadas no se guarda
    assert c.put("/jobs/digest", json={"yaml": "resources: [oops"}, headers=H).status_code == 400
    assert c.put("/jobs/otro", json={"yaml": (CONFIG / "jobs/memo-agent.yml").read_text()}, headers=H).status_code == 400


def test_skills_crud_y_validacion(srv):
    c, _ = srv()
    assert [s["name"] for s in c.get("/skills").json()["skills"]] == ["concise-summary"]
    assert c.get("/skills").json()["skills"][0]["used_by"] == ["weekly-digest"]
    ok = "---\nname: mi-skill\ndescription: Use it.\n---\nBody\n"
    assert c.put("/skills/mi-skill", json={"content": ok}, headers=H).status_code == 200
    assert c.put("/skills/otra", json={"content": ok}, headers=H).status_code == 400            # el nombre no coincide
    assert c.put("/skills/Mala", json={"content": ok}, headers=H).status_code == 400
    assert c.put("/skills/sin-fm", json={"content": "solo texto"}, headers=H).status_code == 400
    assert "Body" in c.get("/skills/mi-skill").json()["content"]
    assert c.delete("/skills/mi-skill", headers=H).status_code == 200
    assert c.get("/skills/mi-skill").status_code == 404


def test_mcp_enmascara_valores(srv):
    c, d = srv()
    srv_ = {"command": "npx", "args": ["-y", "pkg"], "env": {"API_KEY": "valor-secreto"}}
    r = c.put("/mcp/gmail", json={"server": srv_, "read_tools": ["search_threads"]}, headers=H)
    assert r.status_code == 200 and "valor-secreto" not in r.text
    s = c.get("/mcp").json()["servers"][0]
    assert s["env_keys"] == ["API_KEY"] and s["read_tools"] == ["search_threads"] and s["type"] == "stdio"
    assert oct((d / "mcp.json").stat().st_mode & 0o777) == "0o600"
    c.put("/mcp/gmail", json={"server": {**srv_, "env": {"API_KEY": ""}}}, headers=H)            # vacio = conservar
    assert json.loads((d / "mcp.json").read_text())["mcpServers"]["gmail"]["env"]["API_KEY"] == "valor-secreto"
    assert c.put("/mcp/x", json={"server": {"type": "http", "url": "no-es-url"}}, headers=H).status_code == 400
    assert c.put("/mcp/web", json={"server": {"type": "http", "url": "https://x.example/mcp", "headers": {"Authorization": "Bearer z"}}}, headers=H).status_code == 200
    assert c.delete("/mcp/web", headers=H).status_code == 200
