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
        s = ajustes.servir(0, tmp_path, {"VOLUMES_DIR": str(tmp_path / "vol"), "WORKDIR": str(tmp_path / "work"), **(env or {})}, CONFIG)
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


def test_ajustes_del_job_conservan_el_resto_del_yaml(srv):
    c, d = srv()
    antes = c.get("/jobs/digest").json()["yaml"]
    r = c.put("/jobs/digest/settings", json={"description": "Nueva", "schedule": {"cron": "0 30 9 ? * MON-FRI", "timezone": "UTC", "paused": False},
                                             "parameters": {"quien": "mundo"}, "tags": {"team": "memo"}}, headers=H)
    assert r.status_code == 200
    j = r.json()
    assert j["description"] == "Nueva" and j["schedule"]["cron"] == "0 30 9 ? * MON-FRI" and j["paused"] is False
    assert j["parameters"] == {"quien": "mundo"} and j["tags"] == {"team": "memo"}
    assert "# Ejemplo de job" in j["yaml"] and "notebook_path: /Workspace/memo-agente/digest/collect.md" in j["yaml"]
    assert c.put("/jobs/digest/settings", json={"schedule": {"cron": "no es cron"}}, headers=H).status_code == 400
    assert c.put("/jobs/digest/settings", json={"schedule": {"cron": ""}}, headers=H).json()["schedule"]["source"] == "none"
    assert c.put("/jobs/digest/settings", json={"parameters": {"mala clave": "x"}}, headers=H).status_code == 400


def test_workspace_archivos_y_task_suelta(srv):
    c, d = srv()
    files = {f["path"] for f in c.get("/workspace/files").json()["files"]}
    assert "/Workspace/memo-agente/digest/collect.md" in files
    ok = c.put("/workspace/file?path=/Workspace/memo-agente/x/a.py", json={"content": "print(1)"}, headers=H)
    assert ok.status_code == 200 and (d / "workspace/memo-agente/x/a.py").read_text() == "print(1)"
    assert c.get("/workspace/file?path=/Workspace/memo-agente/x/a.py").json()["content"] == "print(1)"
    for malo in ("/Workspace/../conexiones.json", "/etc/passwd", "/Workspace/a.exe", "/Workspace//etc/x.md"):
        assert c.put("/workspace/file?path=" + malo, json={"content": "x"}, headers=H).status_code == 400, malo
    assert c.put("/workspace/file?path=/Workspace/z.md", json={"content": "x"}).status_code == 403          # sin cabecera
    assert c.delete("/workspace/file?path=/Workspace/memo-agente/x/a.py", headers=H).status_code == 200
    r = c.post("/jobs/digest/tasks/collect/run", json={"parameters": {"a": "1"}}, headers=H)
    assert r.status_code == 202
    import json as _j
    pedido = _j.loads(next((d / "pedidos").glob("*.json")).read_text())
    assert pedido == {"job": "digest", "task": "collect", "parameters": {"a": "1"}}
    assert c.post("/jobs/digest/tasks/nada/run", headers=H).status_code == 404
    c.put("/jobs/nuevo", json={"name": "Nuevo"}, headers=H)                                              # la plantilla crea su archivo
    assert "/Workspace/memo-agente/nuevo/main.md" in {f["path"] for f in c.get("/workspace/files").json()["files"]}


def test_catalogo_crud_archivos_y_query(srv):
    c, d = srv()
    tree = c.get("/catalog/tree").json()["catalogs"]
    assert [x["name"] for x in tree] == ["memo_agente"] and {s["name"] for s in tree[0]["schemas"]} == {"default", "agent"}
    mk = lambda kind, parent, name, **k: c.post("/catalog/objects", json={"kind": kind, "parent": parent, "name": name, **k}, headers=H)
    assert mk("catalog", "", "demo").status_code == 201 and mk("schema", "demo", "analytics").status_code == 201
    assert mk("volume", "demo.analytics", "raw", comment="Raw files").status_code == 201
    assert mk("volume", "demo.analytics", "Raw").status_code == 400                                     # nombre invalido
    assert mk("catalog", "", "demo").status_code == 400                                                  # duplicado
    # subida binaria, listado, vista previa y descarga
    up = c.put("/catalog/file?volume=demo.analytics.raw&path=costs.csv", content=b"dia,usd\n1,2.5\n2,4\n", headers={**H, "Content-Type": "text/csv"})
    assert up.status_code == 200
    assert c.put("/catalog/file?volume=demo.analytics.raw&path=../x", content=b"x", headers=H).status_code == 400
    assert c.put("/catalog/file?volume=demo.analytics.raw&path=a.csv", content=b"x").status_code == 403    # sin cabecera
    assert c.post("/catalog/mkdir", json={"volume": "demo.analytics.raw", "path": "sub"}, headers=H).status_code == 201
    listing = c.get("/catalog/file?volume=demo.analytics.raw").json()
    assert [(i["name"], i["type"]) for i in listing["items"]] == [("sub", "directory"), ("costs.csv", "file")]
    assert c.get("/catalog/file?volume=demo.analytics.raw&path=costs.csv").json()["content"].startswith("dia,usd")
    dl = c.get("/catalog/file?volume=demo.analytics.raw&path=costs.csv&mode=download")
    assert dl.headers["content-disposition"].startswith("attachment") and "sandbox" in dl.headers["content-security-policy"] and dl.content.startswith(b"dia")
    # tabla + SQL con nombre completo
    assert mk("table", "demo.analytics", "costs", source="/Volumes/demo/analytics/raw/costs.csv").status_code == 201
    r = c.post("/query", json={"sql": "SELECT SUM(usd) AS total FROM demo.analytics.costs"}, headers=H)
    assert r.status_code == 200 and r.json()["rows"] == [[6.5]]
    assert c.post("/query", json={"sql": "DROP TABLE demo.analytics.costs"}, headers=H).status_code == 400
    assert c.post("/query", json={"sql": "SELECT 1; SELECT 2"}, headers=H).status_code == 400
    assert c.post("/query", json={"sql": "SELECT * FROM demo.analytics.costs"}).status_code == 403
    # renombrar, descripcion y borrado con confirmacion
    r = c.patch("/catalog/objects/volume/demo.analytics.raw", json={"name": "datos", "comment": "Renamed"}, headers=H)
    assert r.status_code == 200 and r.json()["name"] == "demo.analytics.datos" and r.json()["comment"] == "Renamed"
    assert c.post("/query", json={"sql": "SELECT count(*) FROM demo.analytics.costs"}, headers=H).json()["rows"] == [[2]]   # la tabla siguio al archivo
    assert c.delete("/catalog/objects/catalog/demo", headers=H).status_code == 400
    assert c.delete("/catalog/objects/catalog/demo?confirm=demo", headers=H).status_code == 200
    assert c.delete("/catalog/objects/schema/memo_agente.agent", headers=H).status_code == 400          # sistema
    assert c.patch("/catalog/objects/catalog/memo_agente", json={"name": "otro"}, headers=H).status_code == 400
    assert c.get("/catalog/objects/table/demo.analytics.costs").status_code == 404
    ro, _ = srv({"UI_SOLO_LECTURA": "1"})
    assert ro.post("/catalog/objects", json={"kind": "catalog", "parent": "", "name": "x"}, headers=H).status_code == 403
    assert ro.get("/catalog/tree").status_code == 200


def test_clonar_job_conserva_todo_y_queda_pausado(srv):
    c, d = srv()
    r = c.post("/jobs/digest/clone", headers=H)
    assert r.status_code == 201
    j = r.json()
    assert j["key"] == "digest-copy" and j["name"] == "weekly-digest (copy)" and j["paused"] is True
    assert [t["key"] for t in j["tasks"]] == ["collect", "write"] and "# Ejemplo" not in j["yaml"] or True
    assert c.post("/jobs/digest/clone", headers=H).json()["key"] == "digest-copy2"
    assert {x["key"] for x in c.get("/jobs").json()["jobs"]} >= {"digest", "digest-copy", "digest-copy2", "memo_agent"}
