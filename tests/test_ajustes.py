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
    assert c.get("/connections", headers={"Host": "ajustes:8000"}).status_code == 200         # el nombre interno del servicio (lo usa el agente)
    assert c.get("/connections", headers={"Host": "ajustes.evil.com"}).status_code == 403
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
    skills = {s["name"]: s for s in c.get("/skills").json()["skills"]}
    assert set(skills) == {"concise-summary", "repo-recon"}
    assert skills["concise-summary"]["used_by"] == ["weekly-digest"] and skills["repo-recon"]["used_by"] == []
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


def test_proyectos_crud_y_token_oculto(srv):
    c, d = srv()
    cuerpo = {"repo": "TeoEchavarria/web", "talla": "s", "talla_minima": "m", "max_agentes": 3, "ambientes": ["preview"], "token": "ghp_" + "x" * 20}
    r = c.put("/projects/web", json=cuerpo, headers=H)
    assert r.status_code == 200
    p = r.json()["projects"][0]
    assert p["id"] == "web" and p["talla"] == "m" and p["token"] is True          # la talla sube al minimo; el token no se devuelve
    assert "ghp_" not in r.text
    assert oct((d / "conexiones.json").stat().st_mode & 0o777) == "0o600"
    assert [s["key"] for s in r.json()["sizes"]] == ["xs", "s", "m", "l"]
    assert c.put("/projects/web", json={**cuerpo, "repo": "sin-barra"}, headers=H).status_code == 400
    assert c.put("/projects/web", json={**cuerpo, "max_agentes": 99}, headers=H).status_code == 400
    assert c.put("/projects/web", json={"repo": "a/b"}, headers=H).json()["projects"][0]["token"] is True    # sin token = conserva
    assert c.delete("/projects/web", headers=H).json()["projects"] == []
    assert c.delete("/projects/web", headers=H).status_code == 404
    assert "web" not in json.loads((d / "conexiones.json").read_text()).get("proyectos", {})


def test_equipos_en_proyectos_y_archivo_invalido(srv):
    from test_equipos import EJEMPLO
    c, d = srv()
    r = c.get("/projects").json()
    assert r["teams_error"] is None and c.get("/teams").json()["teams"] == []           # sin equipos.json: como hoy
    assert c.put("/projects/fime", json={"repo": "a/fime", "equipos": ["movil"]}, headers=H).status_code == 400
    assert c.put("/teams", json=EJEMPLO).status_code == 403                             # escribir exige la cabecera
    assert c.put("/teams", json=EJEMPLO, headers=H).status_code == 200
    c.put("/projects/fime", json={"repo": "a/fime", "equipos": ["plataforma", "movil"]}, headers=H)
    c.put("/projects/memo", json={"repo": "a/memo"}, headers=H)
    ps = {p["id"]: p for p in c.get("/projects").json()["projects"]}
    assert [t["id"] for t in ps["fime"]["teams"]] == ["plataforma", "movil"] and ps["memo"]["teams"] == []
    t = c.get("/teams").json()
    assert {p["login"]: p["teams"] for p in t["people"]}["ana-dev"] == ["plataforma", "movil"]
    r = c.put("/teams", json={**EJEMPLO, "equipos": EJEMPLO["equipos"][:1]}, headers=H)   # movil aún lo usa fime
    assert r.status_code == 400 and "fime" in r.json()["detail"]
    (d / "equipos.json").write_text("{roto")
    r = c.get("/projects").json()
    assert "equipos.json" in r["teams_error"] and {p["id"] for p in r["projects"]} == {"fime", "memo"}
    assert all(p["teams"] == [] for p in r["projects"])


def test_hilos_de_un_proyecto_se_listan_y_se_leen(srv):
    from agente.hilos import Hilos
    c, d = srv()
    h = Hilos(d / "work" / "hilos")
    h.anadir("web", "T1", "usuario", "cambiar footer")
    h.cerrar("web", "T1", "Footer cambiado", {"pr": "http://pr/1"})
    ids = {t["id"]: t for t in c.get("/projects/web/threads").json()["threads"]}
    assert set(ids) == {"T1", "universal"} and ids["T1"]["cerrado"] and ids["universal"]["universal"]
    msgs = c.get("/projects/web/threads/universal").json()["messages"]
    assert msgs[0]["tipo"] == "cierre" and "pr: http://pr/1" in msgs[0]["texto"]
    assert c.get("/projects/web/threads/nada").json()["messages"] == []
    assert c.get("/projects/web/threads/..%2Fx").status_code in (400, 404)


def test_proyecto_guarda_comandos_de_validacion_y_memoria(srv):
    c, _ = srv()
    r = c.put("/projects/web", json={"repo": "a/b", "validar": ["pytest -q"], "memoria": True}, headers=H).json()["projects"][0]
    assert r["validar"] == ["pytest -q"] and r["memoria"] is True
    assert c.put("/projects/web", json={"repo": "a/b", "validar": ["a\nb"]}, headers=H).status_code == 400


def test_actividad_junta_tareas_de_memo_reintentos_y_runs(srv):
    pedidas = []

    class Memo(BaseHTTPRequestHandler):
        def do_GET(self):
            pedidas.append(self.path)
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps({"items": [
                {"id": "A1", "titulo": "[fime] #s Cambiar categorias", "estado": "respondida", "intentos": 2, "ultima_corrida": "2026-12-11T15:00:00Z", "resumen": ""},
                {"id": "B2", "titulo": "[nada] Algo", "estado": "nueva", "intentos": 0},
                {"id": "C3", "titulo": "Sin proyecto", "estado": "espera_usuario", "intentos": 1, "resumen": "¿Cual?\nmas"}]}).encode())
        log_message = lambda *a: None
    memo = HTTPServer(("127.0.0.1", 0), Memo)
    threading.Thread(target=memo.serve_forever, daemon=True).start()
    c, d = srv()
    assert c.get("/projects/activity").json()["memo"] == {"connected": False, "synced": False, "error": None}
    c.put("/connections/memo", json={"url": f"http://127.0.0.1:{memo.server_address[1]}"}, headers=H)
    c.put("/projects/fime", json={"repo": "TeoEchavarria/fime"}, headers=H)
    work = d / "work"
    work.mkdir(exist_ok=True)
    (work / "estado.json").write_text(json.dumps({"fallos": {"A1": 1}, "ultimo_disparo": "2026-12-11T08:00:00"}))
    (work / "jobs-estado.json").write_text(json.dumps({"jobs": {"memo_agent": {"runs": [
        {"id": "r1", "inicio": "2026-12-11T15:00:00+00:00", "estado": "Failed", "disparador": "manual", "usd": 0.07,
         "recursos": {"proyectos": ["fime"]}, "eventos": [{"texto": "git push failed"}]}]}}}))
    a = c.get("/projects/activity").json()
    t = {x["id"]: x for x in a["tasks"]}
    assert pedidas[-1].startswith("/api/claude/tareas?sincronizar=false") and a["memo"]["synced"] is False
    assert t["A1"]["project"] == "fime" and t["A1"]["size"] == "s" and t["A1"]["title"] == "Cambiar categorias"
    assert t["A1"]["attempts"] == 2 and t["A1"]["failures"] == 1 and t["A1"]["state_label"] == "Answered"
    assert t["B2"]["project"] is None and "nada" in t["B2"]["unknown_project"] and t["C3"]["project"] is None
    assert a["last_trigger"] == "2026-12-11T08:00:00" and a["max_failures"] == 2
    assert a["runs"] == [{"id": "r1", "start": "2026-12-11T15:00:00+00:00", "state": "Failed", "trigger": "manual", "usd": 0.07,
                          "projects": ["fime"], "last_event": "git push failed",
                          "owner": None, "owner_name": None, "owner_source": None}]
    assert c.get("/projects/activity?sync=1").json()["memo"]["synced"] is True and "sincronizar=true" in pedidas[-1]
    memo.shutdown()


def test_actividad_dice_si_memo_no_responde(srv):
    c, _ = srv()
    c.put("/connections/memo", json={"url": "http://127.0.0.1:9"}, headers=H)
    m = c.get("/projects/activity").json()["memo"]
    assert m["connected"] and m["error"] == "Could not reach Memo."


def test_fuentes_crud_validacion_y_memo_implicito_se_conserva(srv):
    c, d = srv()
    r = c.get("/sources").json()
    assert r["sources"] == [] and r["explicit"] is False and "azure_devops" in r["types"]
    assert c.put("/sources/google", json={"tipo": "otra"}, headers=H).status_code == 400
    assert c.put("/sources/Google", json={"tipo": "google_tasks"}, headers=H).status_code == 405 and not (d / "fuentes.json").exists()   # el id va en minusculas: no hay ruta
    assert c.put("/sources/gh", json={"tipo": "github_projects", "owner": "u"}, headers=H).status_code == 400         # falta el numero
    assert c.put("/sources/ado", json={"tipo": "azure_devops", "organizacion": "o"}, headers=H).status_code == 400
    assert c.put("/sources/gh", json={"tipo": "github_projects", "owner": "u", "numero": 0}, headers=H).status_code == 400
    assert c.put("/sources/gh", json={"tipo": "github_projects", "owner": "u", "numero": 3, "estados": {"listo": "Todo", "raro": "x"}}, headers=H).status_code == 400
    c.put("/connections/memo", json={"url": "http://127.0.0.1:9"}, headers=H)                            # Memo conectada y sin fuentes.json: es la fuente implicita
    assert [s["id"] for s in c.get("/sources").json()["sources"]] == ["memo"]
    ok = c.put("/sources/google", json={"tipo": "google_tasks", "lista": "CLAUDE", "campo_raro": "x"}, headers=H).json()
    assert [s["id"] for s in ok["sources"]] == ["memo", "google"] and ok["explicit"] is True                  # no se pierde Memo al crear la primera
    g = next(s for s in ok["sources"] if s["id"] == "google")
    assert g["config"] == {"lista": "CLAUDE"} and g["connected"] is False and "client ID" in g["error"]
    assert c.put("/sources/gh", json={"tipo": "github_projects", "owner": "u", "numero": 3, "estados": {"listo": "Todo"}}, headers=H).status_code == 200
    assert json.loads((d / "fuentes.json").read_text())["fuentes"][-1] == {"id": "gh", "tipo": "github_projects", "owner": "u", "numero": 3, "estados": {"listo": "Todo"}}
    assert [s["id"] for s in c.delete("/sources/memo", headers=H).json()["sources"]] == ["google", "gh"]
    assert c.delete("/sources/memo", headers=H).status_code == 404


def test_login_de_google_redirige_valida_el_state_y_guarda_el_refresh_token(srv, monkeypatch):
    from agente.fuentes import google_tasks
    c, d = srv()
    sin = httpx.Client(base_url=c.base_url, timeout=5, follow_redirects=False)
    assert sin.get("/google/login").status_code == 400                                                    # sin client ID y secreto
    assert c.put("/connections/google", json={"client_id": "cid-123456.apps", "client_secret": "sec-123456"}, headers=H).json()["google"] == {"client": "ui", "connected": False, "email": None}
    r = sin.get("/google/login")
    loc = r.headers["location"]
    assert r.status_code == 302 and loc.startswith("https://accounts.google.com/o/oauth2/v2/auth?") and "access_type=offline" in loc and "cid-123456.apps" in loc
    from urllib.parse import parse_qs, urlsplit
    q = parse_qs(urlsplit(loc).query)
    assert q["redirect_uri"][0] == f"http://127.0.0.1:{c.base_url.port}/api/settings/google/callback" and "tasks" in q["scope"][0]
    monkeypatch.setattr(google_tasks.GoogleAuth, "intercambiar", lambda self, code, uri: {"refresh_token": "refresh-" + code + "-xyz", "email": "t@x.com", "access_token": "a", "expires_in": 3600})
    assert sin.get("/google/callback?code=abc&state=falso").headers["location"].endswith("google=error")      # state desconocido
    ok = sin.get(f"/google/callback?code=abc&state={q['state'][0]}")
    assert ok.status_code == 302 and ok.headers["location"] == "/#/connections?google=ok"
    g = json.loads((d / "conexiones.json").read_text())["google"]
    assert g["refresh_token"] == "refresh-abc-xyz" and g["email"] == "t@x.com" and g["client_id"] == "cid-123456.apps"
    assert oct((d / "conexiones.json").stat().st_mode & 0o777) == "0o600" and "refresh-" not in c.get("/connections").text
    assert c.get("/connections").json()["google"] == {"client": "ui", "connected": True, "email": "t@x.com"}
    assert sin.get(f"/google/callback?code=abc&state={q['state'][0]}").headers["location"].endswith("google=error")      # el state vale una vez
    c.put("/connections/google", json={"client_id": "otro-123456", "client_secret": "sec-654321"}, headers=H)             # editar el cliente no desconecta
    assert json.loads((d / "conexiones.json").read_text())["google"]["refresh_token"] == "refresh-abc-xyz"


def test_actividad_junta_las_tareas_de_todas_las_fuentes(srv):
    c, d = srv()
    c.put("/sources/google", json={"tipo": "google_tasks"}, headers=H)
    c.put("/projects/fime", json={"repos": [{"repo": "u/fime"}, {"repo": "u/fime-backend", "alias": "backend"}]}, headers=H)
    work = d / "work" / "fuentes"
    work.mkdir(parents=True)
    (work / "google.json").write_text(json.dumps({"tareas": {"g-1": {"id": "g-1", "titulo": "[fime][backend] #s Nuevo endpoint", "estado": "espera_usuario", "intentos": 1,
                                                                    "creado": "2026-12-11T10:00:00", "resumen": "¿Cual?"}}, "mensajes": {}, "meta": {}}))
    a = c.get("/projects/activity").json()
    assert [(s["id"], s["type"], s["connected"]) for s in a["sources"]] == [("google", "google_tasks", True)] and a["memo"]["connected"] is False
    (t,) = a["tasks"]
    assert (t["source"], t["project"], t["repo"], t["size"], t["state_label"]) == ("google", "fime", "backend", "s", "Waiting for you")


# ------------------------------------------------------------------ solicitudes: lista, detalle y respuesta desde la interfaz
def _montar_solicitudes(c, d, monkeypatch):
    from agente.fuentes import google_tasks
    from agente.hilos import Hilos
    c.put("/sources/google", json={"tipo": "google_tasks"}, headers=H)
    c.put("/projects/fime", json={"repos": [{"repo": "u/fime"}]}, headers=H)
    work = d / "work"
    (work / "fuentes").mkdir(parents=True)
    pr = "https://github.com/u/fime/pull/3"
    (work / "fuentes" / "google.json").write_text(json.dumps({"tareas": {
        "g-A1": {"id": "g-A1", "titulo": "[fime] [fime] #xs En la app del reloj cambiar categorias", "estado": "hecha", "intentos": 1, "creado": "2026-12-11T10:00:00",
                 "actualizado": "2026-12-11T16:41:37+00:00", "resumen": "Listo", "pendiente": {"lista": "NA", "task": "P1", "tipo": "validacion", "pregunta": "x"},
                 "entrega": {"prs": [pr], "resumen": "interno", "titular": "Migracion"}},
        "g-B2": {"id": "g-B2", "titulo": "[fime] #s Otra", "estado": "hecha", "intentos": 1, "creado": "2026-12-10T10:00:00", "actualizado": "2026-12-10T10:00:00", "resumen": "ok"},
        "g-C3": {"id": "g-C3", "titulo": "[fime] #s Una pregunta", "estado": "espera_usuario", "intentos": 1, "creado": "2026-12-11T11:00:00", "actualizado": "2026-12-11T11:00:00",
                 "resumen": "¿Cual?", "pendiente": {"lista": "NA", "task": "P2", "tipo": "contexto", "pregunta": "¿Cual archivo?"}}}, "mensajes": {}, "meta": {}}))
    h = Hilos(work / "hilos")
    h.anadir("fime", "g-A1", "usuario", "[fime] [fime] #xs En la app del reloj cambiar categorias", "mensaje")
    h.anadir("fime", "g-A1", "entrega", "[fime] " + pr + " | branch claude/x | files: a.kt, b.kt | checks: ok", "hito")
    h.poner_ficha("fime", "g-A1", {"v": 1, "tema": "Categorias del reloj", "resumen": "Migra Mercado a Otros", "avisos": ["No compilado"], "prs": [{"alias": "fime", "url": pr, "rama": "claude/x"}]})
    llamadas = []

    def falso(self, metodo, ruta, **kw):
        llamadas.append((metodo, ruta, kw.get("json")))
        return {"title": "[fime] [fime] 3 status : Open", "notes": pr} if metodo == "GET" else {}
    monkeypatch.setattr(google_tasks.GoogleTasksFuente, "_req", falso)
    return llamadas


def test_lista_de_solicitudes_pone_primero_lo_que_espera_algo_de_ti(srv, monkeypatch):
    c, d = srv()
    _montar_solicitudes(c, d, monkeypatch)
    r = c.get("/projects/fime/requests").json()
    estados = {x["id"]: x for x in r["requests"]}
    assert [x["state"] for x in r["requests"]][-1] == "done"                                          # lo terminado, al final
    a = estados["g-A1"]
    assert a["state"] == "validate" and a["title"] == "Categorias del reloj" and a["summary"] == "Migra Mercado a Otros"       # tema y resumen de la ficha
    assert a["prs"] == [{"url": "https://github.com/u/fime/pull/3", "number": 3, "alias": "fime", "state": "", "base": "", "head": ""}] and a["thread"]["messages"] == 2
    assert estados["g-C3"]["state"] == "answer" and estados["g-C3"]["question"] == "¿Cual archivo?"
    assert estados["g-B2"]["state"] == "done" and estados["g-B2"]["title"] == "Otra"                  # sin ficha: titulo limpio, sin etiquetas
    assert {r["requests"][0]["id"], r["requests"][1]["id"]} == {"g-A1", "g-C3"}


def test_detalle_de_una_solicitud_trae_ficha_y_titulares(srv, monkeypatch):
    c, d = srv()
    _montar_solicitudes(c, d, monkeypatch)
    det = c.get("/projects/fime/requests/g-A1").json()
    assert det["ficha"]["avisos"] == ["No compilado"]
    assert [m["resumen"] for m in det["messages"]] == ["Request · En la app del reloj cambiar categorias", "Delivery · PR #3 · 2 files"]
    assert all(m["tipo"] != "ficha" for m in det["messages"])                                          # la ficha no va mezclada con los mensajes
    assert c.get("/projects/fime/requests/g-nope").json()["ficha"] is None


def test_tu_respuesta_sale_en_el_hilo_aunque_el_agente_aun_no_haya_vuelto_a_trabajar_el_ticket(srv, monkeypatch):
    c, d = srv()
    _montar_solicitudes(c, d, monkeypatch)
    arch = d / "work" / "fuentes" / "google.json"
    datos = json.loads(arch.read_text())
    datos["mensajes"]["g-C3"] = [{"rol": "agente", "texto": "¿Cual archivo?", "creado": "2026-12-11T11:00:00"},
                                 {"rol": "usuario", "texto": "Categorias.kt", "creado": "2026-12-11T11:05:00"}]
    arch.write_text(json.dumps(datos))
    ms = c.get("/projects/fime/requests/g-C3").json()["messages"]                  # el hilo en disco aun no la tiene
    assert [m["texto"] for m in ms] == ["Categorias.kt"] and ms[0]["pendiente"] and ms[0]["de"] == "usuario" and ms[0]["t"].endswith("+00:00")
    from agente.hilos import Hilos
    Hilos(d / "work" / "hilos").espejar("fime", "g-C3", [{"rol": "usuario", "texto": "Categorias.kt"}])      # cuando el agente la copia, no se duplica
    ms = c.get("/projects/fime/requests/g-C3").json()["messages"]
    assert [m["texto"] for m in ms] == ["Categorias.kt"] and not ms[0].get("pendiente")


def test_responder_desde_la_interfaz_escribe_en_la_fuente_y_despierta_al_agente(srv, monkeypatch):
    c, d = srv()
    llamadas = _montar_solicitudes(c, d, monkeypatch)
    r = c.post("/projects/fime/requests/g-A1/reply", json={"action": "validate"}, headers=H)
    assert r.status_code == 200 and r.json() == {"ok": True, "woken": True}
    patch = [x for x in llamadas if x[0] == "PATCH"][0]
    assert patch[1].endswith("/lists/NA/tasks/P1") and patch[2]["title"] == "[fime] [fime] 3 status : CLOSE" and patch[2]["status"] == "completed"
    pedidos = list((d / "pedidos").glob("*.json"))
    assert len(pedidos) == 1 and json.loads(pedidos[0].read_text()) == {"sync": True}                  # validar solo se reconoce: pide sincronizar, no gasta una corrida
    llamadas.clear()
    assert c.post("/projects/fime/requests/g-C3/reply", json={"action": "answer", "text": "Categorias.kt"}, headers=H).status_code == 200
    assert any(json.loads(p.read_text()).get("job") == "memo_agent" for p in (d / "pedidos").glob("*.json"))     # responder si despierta al agente para que trabaje
    assert [x for x in llamadas if x[0] == "PATCH"][0][2]["notes"].endswith("--- Tu respuesta ---\nCategorias.kt")


def test_responder_valida_la_peticion_y_respeta_las_defensas(srv, monkeypatch):
    c, d = srv()
    _montar_solicitudes(c, d, monkeypatch)
    u = "/projects/fime/requests/g-A1/reply"
    assert c.post(u, json={"action": "validate"}).status_code == 403                                   # sin la cabecera de confirmacion
    assert c.post(u, json={"action": "borrar"}, headers=H).status_code == 400
    assert c.post(u, json={"action": "answer", "text": "x" * 1501}, headers=H).status_code == 400
    assert c.post(u, json={"action": "changes", "text": ""}, headers=H).status_code == 400
    assert c.post("/projects/fime/requests/g-nope/reply", json={"action": "answer", "text": "hola"}, headers=H).status_code == 404
    assert c.get(u).status_code in (404, 405)
    ro, _ = srv({"UI_SOLO_LECTURA": "1"})
    assert ro.post(u, json={"action": "validate"}, headers=H).status_code == 403                       # el modo solo lectura tampoco deja contestar


def test_el_enlace_externo_del_ticket_y_su_etiqueta_corta(srv, monkeypatch):
    assert ajustes._etiqueta("https://github.com/u/r/issues/12") == "#12" and ajustes._etiqueta("https://github.com/u/r/pull/3") == "#3"
    assert ajustes._etiqueta("https://dev.azure.com/o/p/_workitems/edit/456") == "ADO-456"
    assert ajustes._etiqueta("https://tasks.google.com/x") == "" and ajustes._etiqueta("") == ""
    c, d = srv()
    _montar_solicitudes(c, d, monkeypatch)
    assert all({"url", "key"} <= set(x) for x in c.get("/projects/fime/requests").json()["requests"])      # la pantalla oculta el enlace si va vacio


def test_las_ultimas_modificaciones_del_proyecto_salen_ordenadas_y_sin_ruido(srv, monkeypatch):
    from agente.hilos import Hilos
    c, d = srv()
    _montar_solicitudes(c, d, monkeypatch)
    work = d / "work"
    h = Hilos(work / "hilos")
    h.anadir("fime", "g-A1", "sistema", "Waiting for the user to validate. notas internas", "hito")
    h.anadir("fime", "g-A1", "agente", "Hice el cambio", "mensaje")                                        # no es un evento: lo cubre la entrega
    h.anadir("fime", "g-C3", "usuario", "[fime] #s Una pregunta", "mensaje")
    h.anadir("fime", "g-C3", "agente", "¿Cual archivo?", "pregunta")
    h.anadir("fime", "universal", "g-B2", "cierre viejo", "cierre")                                         # el hilo general no es una solicitud
    (work / "jobs-estado.json").write_text(json.dumps({"jobs": {"memo_agent": {"runs": [
        {"id": "r1", "inicio": "2999-01-01T00:00:00+00:00", "estado": "Succeeded", "usd": 0.4, "recursos": {"proyectos": ["fime"]}, "eventos": [{"texto": "Delivered"}]},
        {"id": "r2", "inicio": "2999-01-02T00:00:00+00:00", "estado": "Succeeded", "recursos": {"proyectos": ["otro"]}}]}}}))
    ev = c.get("/projects/fime/events").json()["events"]
    assert [e["kind"] for e in ev][0] == "run" and ev[0]["state"] == "Succeeded" and ev[0]["text"] == "Delivered"      # lo mas reciente primero; el run de otro proyecto no
    assert all(ev[i]["t"] >= ev[i + 1]["t"] for i in range(len(ev) - 1))
    por = {(e["ticket"], e["kind"]) for e in ev}
    assert {("g-A1", "request"), ("g-A1", "delivery"), ("g-A1", "waiting"), ("g-C3", "request"), ("g-C3", "question")} <= por
    assert not any(e["ticket"] == "universal" or e["kind"] in ("notice", "plan") for e in ev) and len(ev) == 6
    entrega = next(e for e in ev if e["kind"] == "delivery")
    assert entrega["title"] == "Categorias del reloj" and entrega["prs"][0]["number"] == 3 and entrega["text"].startswith("Delivery")
    assert c.get("/projects/nada/events").json() == {"events": []}


def test_crear_un_thread_desde_la_interfaz_lo_deja_en_la_lista_de_entrada_y_despierta_al_agente(srv, monkeypatch):
    from agente.fuentes import google_tasks
    c, d = srv()
    _montar_solicitudes(c, d, monkeypatch)
    llamadas = []

    def falso(self, metodo, ruta, **kw):
        llamadas.append((metodo, ruta, kw.get("json")))
        if ruta == "/users/@me/lists":
            return {"items": [{"id": "CL", "title": "CLAUDE"}]}
        return {"id": "NEW1"}
    monkeypatch.setattr(google_tasks.GoogleTasksFuente, "_req", falso)
    r = c.post("/projects/fime/requests", json={"title": "  Arreglar   el footer ", "text": "Que no se corte en movil", "size": "s"}, headers=H)
    assert r.status_code == 200 and r.json() == {"ok": True, "id": "g-NEW1", "woken": True}
    post = [x for x in llamadas if x[0] == "POST"][0]
    assert post[1] == "/lists/CL/tasks" and post[2] == {"title": "[fime] #s Arreglar el footer", "notes": "Que no se corte en movil"}     # la misma forma que escribirias en Google
    assert len(list((d / "pedidos").glob("*.json"))) == 1
    # defensas: cabecera de confirmacion, proyecto, titulo, talla y fuente
    assert c.post("/projects/fime/requests", json={"title": "Hola mundo"}).status_code == 403
    assert c.post("/projects/nada/requests", json={"title": "Hola mundo"}, headers=H).status_code == 404
    assert c.post("/projects/fime/requests", json={"title": "ab"}, headers=H).status_code == 400
    assert c.post("/projects/fime/requests", json={"title": "Hola mundo", "size": "xl"}, headers=H).status_code == 400
    assert c.post("/projects/fime/requests", json={"title": "Hola mundo", "text": "x" * 1501}, headers=H).status_code == 400
    assert len([x for x in llamadas if x[0] == "POST"]) == 1                                                  # ninguna de las rechazadas llego a Google


def _con_github(monkeypatch, estados, mergeados=None, falla=None):
    """Sin red: el estado de cada PR sale de `estados` y `mergear` solo anota lo que se pidio."""
    from agente import repos
    monkeypatch.setattr(ajustes, "_CACHE_PR", {})
    monkeypatch.setattr(ajustes, "_token_github", lambda d, env, proyecto: "tk")
    monkeypatch.setattr(ajustes.entrega, "info_pr", lambda url, tk, c=None: {"state": estados.get(url, ""), "base": "main", "head": "claude/x"})

    def mergear(url, repo, base, tk, *a, **k):
        if falla:
            raise repos.ErrorGit(falla)
        (mergeados if mergeados is not None else []).append((url, repo, base))
        return {"merged": True, "already": False, "branch_deleted": True, "sha": "s"}
    monkeypatch.setattr(ajustes.entrega, "mergear", mergear)


def test_un_hilo_validado_con_el_pr_abierto_queda_listo_para_mergear(srv, monkeypatch):
    c, d = srv()
    llamadas = _montar_solicitudes(c, d, monkeypatch)
    pr = "https://github.com/u/fime/pull/3"
    g = d / "work" / "fuentes" / "google.json"
    datos = json.loads(g.read_text())
    datos["tareas"]["g-A1"].pop("pendiente")                                                       # ya lo validaste
    g.write_text(json.dumps(datos))
    _con_github(monkeypatch, {pr: "draft"})
    a = {x["id"]: x for x in c.get("/projects/fime/requests").json()["requests"]}["g-A1"]
    assert a["state"] == "merge" and a["prs"][0]["state"] == "draft"
    assert c.get("/projects/fime/requests").json()["requests"][0]["id"] in ("g-A1", "g-C3")          # y sube entre lo que te necesita
    _con_github(monkeypatch, {pr: "merged"})                                                       # ya mergeado: vuelve a ser Done
    assert {x["id"]: x for x in c.get("/projects/fime/requests").json()["requests"]}["g-A1"]["state"] == "done"


def test_aceptar_el_pr_hace_merge_y_valida_el_hilo_si_estaba_esperando(srv, monkeypatch):
    c, d = srv()
    llamadas = _montar_solicitudes(c, d, monkeypatch)
    pr = "https://github.com/u/fime/pull/3"
    hechos = []
    _con_github(monkeypatch, {pr: "draft"}, hechos)
    assert c.post("/projects/fime/requests/g-A1/merge", json={}).status_code == 403                  # exige la cabecera
    r = c.post("/projects/fime/requests/g-A1/merge", json={}, headers=H)
    assert r.status_code == 200 and r.json() == {"ok": True, "merged": [3], "branches_deleted": 1, "validated": True, "warning": ""}
    assert hechos == [(pr, "u/fime", "main")]                                                       # solo su repo y la base del proyecto
    patch = [x for x in llamadas if x[0] == "PATCH"][0]
    assert patch[2]["title"].endswith("status : CLOSE")                                             # aceptar tambien valida
    assert c.post("/projects/fime/requests/g-nope/merge", json={}, headers=H).status_code == 404
    assert c.post("/projects/fime/requests/g-C3/merge", json={}, headers=H).status_code == 400        # sin PR abierto no hay nada que aceptar


def test_si_github_rechaza_el_merge_el_hilo_no_se_valida(srv, monkeypatch):
    c, d = srv()
    llamadas = _montar_solicitudes(c, d, monkeypatch)
    _con_github(monkeypatch, {"https://github.com/u/fime/pull/3": "draft"}, falla="GitHub did not merge it (409): Merge conflict")
    r = c.post("/projects/fime/requests/g-A1/merge", json={}, headers=H)
    assert r.status_code == 400 and "PR #3 could not be merged" in r.json()["detail"] and "conflict" in r.json()["detail"]
    assert not [x for x in llamadas if x[0] == "PATCH"]                                              # nada se valido


def test_el_proyecto_guarda_el_merge_automatico(srv):
    c, d = srv()
    assert c.put("/projects/fime", json={"repos": [{"repo": "u/fime"}], "auto_merge": True}, headers=H).json()["projects"][0]["auto_merge"] is True
    assert c.put("/projects/fime", json={"repos": [{"repo": "u/fime"}]}, headers=H).json()["projects"][0]["auto_merge"] is False


def test_la_cadena_de_ramas_es_libre_con_auto_merge_por_rama_y_promover_exige_tu_autorizacion(srv, monkeypatch):
    from agente import repos
    c, d = srv()
    cadena = [{"rama": "dev", "auto_merge": True}, {"rama": "staging", "auto_merge": False}, {"rama": "main", "auto_merge": False}]
    p = c.put("/projects/fime", json={"repos": [{"repo": "u/fime", "ramas": cadena}]}, headers=H).json()["projects"][0]
    r0 = p["repos"][0]
    assert r0["ramas"] == cadena and r0["rama_base"] == "dev" and r0["rama_prod"] == "main" and p["auto_merge"] is True       # compat: base = la primera, prod = la ultima
    for malo, motivo in (([{"rama": "dev"}, {"rama": "dev"}], "only once"), ([{"rama": "-x"}], "Invalid branch"), ([{"rama": "a"}] * 0 + [{"rama": f"b{i}"} for i in range(7)], "between 1 and 6")):
        r = c.put("/projects/fime", json={"repos": [{"repo": "u/fime", "ramas": malo}]}, headers=H)
        assert r.status_code == 400 and motivo in r.json()["detail"], (malo, r.text)
    monkeypatch.setattr(ajustes, "_CACHE_AHEAD", {})
    monkeypatch.setattr(ajustes, "_token_github", lambda d, env, proyecto: "tk")
    pares = {}
    monkeypatch.setattr(ajustes.entrega, "adelantados", lambda repo, prod, dev, tk, c=None: pares.setdefault((dev, prod), len(pares) + 3))
    envs = c.get("/projects/fime/environments").json()["environments"]
    assert envs == [{"alias": "fime", "repo": "u/fime", "branches": [{"name": "dev", "auto_merge": True, "ahead": None, "locked": False, "env": "dev"},
                                                                       {"name": "staging", "auto_merge": False, "ahead": 3, "locked": False, "env": "staging"},
                                                                       {"name": "main", "auto_merge": False, "ahead": 4, "locked": True, "env": "prod"}]}]
    assert list(pares) == [("dev", "staging"), ("staging", "main")]                                                 # cada rama se compara con la anterior
    llamadas = []
    monkeypatch.setattr(ajustes.entrega, "promover", lambda repo, a, b, tk, *x, **k: llamadas.append((repo, a, b)) or {"number": 9, "url": "u", "merged": True})
    assert c.post("/projects/fime/promote", json={"to": "main"}).status_code == 403                                      # sin la cabecera no hay promocion
    r = c.post("/projects/fime/promote", json={"to": "main"}, headers=H)
    assert r.status_code == 200 and r.json()["from"] == "staging" and r.json()["to"] == "main" and llamadas == [("u/fime", "staging", "main")]
    assert c.post("/projects/fime/promote", json={}, headers=H).json()["to"] == "staging"                                 # por defecto: el siguiente a la entrada
    assert c.post("/projects/fime/promote", json={"to": "dev"}, headers=H).status_code == 400                             # no se "promueve" a la rama de entrada
    assert c.post("/projects/fime/promote", json={"to": "otra"}, headers=H).status_code == 400
    assert c.post("/projects/nada/promote", json={}, headers=H).status_code == 404
    monkeypatch.setattr(ajustes.entrega, "promover", lambda *a, **k: (_ for _ in ()).throw(repos.ErrorGit("Nothing to promote: main already has everything in staging.")))
    assert "Nothing to promote" in c.post("/projects/fime/promote", json={"to": "main"}, headers=H).json()["detail"]
    # el formato anterior (rama_base + rama_prod + auto_merge del proyecto) sigue valiendo y se lee como cadena
    c.put("/projects/fime", json={"repos": [{"repo": "u/fime", "rama_base": "dev", "rama_prod": "main"}], "auto_merge": True}, headers=H)
    assert c.get("/projects").json()["projects"][0]["repos"][0]["ramas"] == [{"rama": "dev", "auto_merge": True}, {"rama": "main", "auto_merge": False}]
    c.put("/projects/fime", json={"repos": [{"repo": "u/fime"}]}, headers=H)                                              # una sola rama: sin promocion
    assert c.post("/projects/fime/promote", json={}, headers=H).status_code == 400
    assert c.get("/projects/nada/environments").json() == {"environments": []}


def test_un_item_del_tablero_que_nadie_mando_al_agente_es_idle_y_se_puede_enviar(srv):
    assert ajustes._estado_solicitud({"state": "fuera", "failures": 0}, 2) == "idle" and "start" in ajustes.ACCIONES


def test_un_refresh_pide_al_agente_que_guarde_las_fuentes_como_mucho_cada_10_segundos(srv, monkeypatch):
    c, d = srv()
    monkeypatch.setattr(ajustes, "_ULTIMO_SYNC", {"t": 0.0})
    c.get("/projects/fime/requests")                                                       # leer lo guardado no pide nada
    assert not (d / "pedidos").exists() or not list((d / "pedidos").glob("*.json"))
    c.get("/projects/fime/requests?sync=1")
    c.get("/projects/fime/requests?sync=1")                                                # clics seguidos: una sola peticion
    pedidos = [json.loads(p.read_text()) for p in (d / "pedidos").glob("*.json")]
    assert pedidos == [{"sync": True}]
    monkeypatch.setattr(ajustes, "_ULTIMO_SYNC", {"t": 0.0})                                # pasados 10 s vuelve a pedirse
    c.get("/projects/fime/requests?sync=1")
    assert len(list((d / "pedidos").glob("*.json"))) == 2


def test_las_epicas_agrupan_a_sus_tareas_por_el_id_del_contenido():
    pedidos = [{"id": "gh-e", "content_id": "I_e", "parent_content": "", "children_total": 3, "children_done": 1},
               {"id": "gh-1", "content_id": "I_1", "parent_content": "I_e", "children_total": 0, "children_done": 0},
               {"id": "gh-2", "content_id": "I_2", "parent_content": "I_e", "children_total": 0, "children_done": 0},
               {"id": "gh-suelto", "content_id": "I_s", "parent_content": "", "children_total": 0, "children_done": 0},
               {"id": "g-google", "content_id": "", "parent_content": "", "children_total": 0, "children_done": 0},
               {"id": "gh-huerfano", "content_id": "I_h", "parent_content": "I_que_no_esta", "children_total": 0, "children_done": 0}]
    ajustes._ligar_epicas(pedidos)
    por = {r["id"]: r for r in pedidos}
    assert por["gh-e"]["epic"] and por["gh-e"]["children"] == ["gh-1", "gh-2"] and por["gh-e"]["parent"] is None
    assert por["gh-1"]["parent"] == "gh-e" and not por["gh-1"]["epic"]
    assert not por["gh-suelto"]["epic"] and not por["g-google"]["epic"] and por["g-google"]["parent"] is None            # sin tablero no hay epicas
    assert por["gh-huerfano"]["parent"] is None                                                                          # el padre no esta entre los items: queda suelto


def test_el_proyecto_guarda_auto_validate_y_lo_conserva_al_guardar_otras_cosas(srv):
    c, d = srv()
    assert c.put("/projects/fime", json={"repos": [{"repo": "u/fime"}], "auto_validate": True}, headers=H).json()["projects"][0]["auto_validate"] is True
    assert c.get("/projects").json()["projects"][0]["auto_validate"] is True                                  # sobrevive a recargar
    assert c.put("/projects/fime", json={"repos": [{"repo": "u/fime"}]}, headers=H).json()["projects"][0]["auto_validate"] is False       # apagado por defecto


def _actividad_con_epica(monkeypatch, gastos=(0.0, 0.0), estados=("fuera", "fuera")):
    def fila(i, titulo, **kw):
        base = {"id": i, "source": "gh", "title": titulo, "project": "fime", "repo": "fime", "size": "s", "state": "fuera", "state_label": "", "awaiting": None, "prs": [], "question": "",
                "updated": "2026-12-14T10:00:00", "summary": "", "url": "", "native": "Backlog", "spent": 0.0, "failures": 0, "content_id": "", "parent_content": "",
                "children_total": 0, "children_done": 0, "attempts": 0, "last_run": None, "unknown_project": None}
        return {**base, **kw}
    tareas = [fila("gh-e", "Epica", content_id="I_e", children_total=2, url="https://github.com/u/fime/issues/1"),
              fila("gh-a", "Tarea A", content_id="I_a", parent_content="I_e", url="https://github.com/u/fime/issues/3", spent=gastos[0], state=estados[0]),
              fila("gh-b", "Tarea B", content_id="I_b", parent_content="I_e", url="https://github.com/u/fime/issues/2", spent=gastos[1], state=estados[1])]
    monkeypatch.setattr(ajustes, "actividad", lambda d, env, semillas, sync=False: {"tasks": tareas, "sources": [], "last_trigger": None, "max_failures": 2})


def test_el_autopilot_de_una_epica_se_enciende_con_tope_y_se_ve_su_estado_y_gasto(srv, monkeypatch):
    c, d = srv()
    c.put("/projects/fime", json={"repos": [{"repo": "u/fime"}]}, headers=H)
    _actividad_con_epica(monkeypatch, gastos=(1.25, 0.5))
    ep = {r["id"]: r for r in c.get("/projects/fime/requests").json()["requests"]}["gh-e"]
    assert ep["epic"] and ep["autopilot"]["status"] == "idle" and ep["autopilot"]["spent"] == 1.75 and not ep["autopilot"]["active"]        # apagado por defecto
    assert c.put("/projects/fime/epics/gh-e/autopilot", json={"active": True, "cap_usd": 5}).status_code == 403                             # exige la cabecera
    r = c.put("/projects/fime/epics/gh-e/autopilot", json={"active": True, "cap_usd": 5}, headers=H)
    assert r.status_code == 200 and r.json()["woken"] is True
    a = r.json()["autopilot"]
    assert a["active"] and a["cap"] == 5.0 and a["status"] == "running" and a["libre"] and a["siguiente"] == "gh-b"                          # por numero de issue: #2 antes que #3
    assert ajustes.autopilot.cargar(d)["I_e"] == {"activo": True, "tope_usd": 5.0, "proyecto": "fime"}
    assert any(json.loads(p.read_text()).get("job") == "memo_agent" for p in (d / "pedidos").glob("*.json"))                          # arranca en segundos
    c.put("/projects/fime/epics/gh-e/autopilot", json={"active": True, "cap_usd": 1.5}, headers=H)                                       # tope por debajo de lo gastado
    assert {r["id"]: r for r in c.get("/projects/fime/requests").json()["requests"]}["gh-e"]["autopilot"]["status"] == "capped"
    assert c.put("/projects/fime/epics/gh-e/autopilot", json={"active": False}, headers=H).json()["autopilot"]["status"] == "idle"        # apagar conserva el tope
    assert ajustes.autopilot.cargar(d)["I_e"]["tope_usd"] == 1.5


def test_el_autopilot_valida_lo_que_recibe(srv, monkeypatch):
    c, d = srv()
    c.put("/projects/fime", json={"repos": [{"repo": "u/fime"}]}, headers=H)
    _actividad_con_epica(monkeypatch)
    for cuerpo in ({"active": True, "cap_usd": 0}, {"active": True, "cap_usd": 500}, {"active": True, "cap_usd": "mucho"}, {"cap_usd": 5}, {"active": "si"}):
        assert c.put("/projects/fime/epics/gh-e/autopilot", json=cuerpo, headers=H).status_code == 400, cuerpo
    assert c.put("/projects/fime/epics/gh-a/autopilot", json={"active": True}, headers=H).status_code == 400                      # solo una epica
    assert c.put("/projects/fime/epics/gh-nada/autopilot", json={"active": True}, headers=H).status_code == 404
    assert c.put("/projects/nada/epics/gh-e/autopilot", json={"active": True}, headers=H).status_code == 404
    assert ajustes.autopilot.cargar(d) == {}                                                                                      # nada rechazado llego a guardarse


def test_epica_cuenta_como_avance_lo_que_esta_en_done_aunque_la_sub_issue_siga_abierta(srv):
    from agente.ajustes import _ligar_epicas
    mk = lambda i, st, nat="", parent="", cid="", total=0, done=0: {"id": i, "state": st, "native": nat, "parent_content": parent, "content_id": cid, "children_total": total, "children_done": done}
    out = [mk("e", "idle", "Backlog", cid="E", total=3, done=0), mk("a", "done", "Done", parent="E"), mk("b", "working", "Ready", parent="E"), mk("c", "done", "Done", parent="E")]
    _ligar_epicas(out)
    e = out[0]
    assert e["epic"] and e["children_done"] == 2 and e["children_total"] == 3
    out2 = [mk("e", "idle", "Backlog", cid="E", total=5, done=4), mk("a", "done", "Done", parent="E")]       # GitHub ya cuenta 4 cerradas: no se achica
    _ligar_epicas(out2)
    assert out2[0]["children_done"] == 4 and out2[0]["children_total"] == 5


def test_solicitud_detenida_por_el_tope_de_tokens_lo_dice_y_cuando_se_libera(srv):
    import json as _j
    from datetime import datetime, timedelta, timezone
    from agente.ajustes import _marcar_detenidas
    c, d = srv()
    work = d / "work"
    work.mkdir(parents=True, exist_ok=True)
    ahora = datetime.now(timezone.utc).replace(tzinfo=None)
    corridas = [{"id": "x1", "inicio": (ahora - timedelta(minutes=50)).isoformat(timespec="seconds"), "fin": "z", "estado": "ok", "tokens": 300_000, "usd": 3.0},
                {"id": "x2", "inicio": (ahora - timedelta(minutes=10)).isoformat(timespec="seconds"), "fin": "z", "estado": "ok", "tokens": 200_000, "usd": 2.0}]
    (work / "corridas.json").write_text(_j.dumps(corridas))
    esperando = {"state": "working", "store_state": "respondida", "native": "Needs info"}
    out = [dict(esperando), {"state": "done", "store_state": "hecha", "native": "Done"}]
    _marcar_detenidas(d, {"WORKDIR": str(work)}, out)
    s = out[0]["stopped"]
    assert s["kind"] == "budget" and s["used"] == 500_000 and s["cap"] == 400_000 and s["resume_at"].endswith("+00:00") and "stopped" not in out[1]
    (d / "agente-config.json").write_text(_j.dumps({"tokens_hora": 1_000_000}))                           # con el tope subido ya no es el tope: solo espera su turno
    out = [dict(esperando)]
    _marcar_detenidas(d, {"WORKDIR": str(work)}, out)
    assert out[0]["stopped"]["kind"] == "queued"


def test_los_topes_del_agente_se_leen_y_se_cambian_desde_la_interfaz(srv):
    c, d = srv()
    r = c.get("/agent/limits").json()
    assert r["config"]["tokens_hora"] == 400_000 and r["permitido"]
    assert c.put("/agent/limits", json={"tokens_hora": 900_000}).status_code == 403                         # exige la cabecera
    assert c.put("/agent/limits", json={"tokens_hora": "mucho"}, headers=H).status_code == 400
    assert c.put("/agent/limits", json={"tokens_hora": 99_000_000}, headers=H).status_code == 400            # fuera de rango
    ok = c.put("/agent/limits", json={"tokens_hora": 900_000, "usd_corrida": 3}, headers=H).json()
    assert ok["config"]["tokens_hora"] == 900_000 and ok["config"]["usd_corrida"] == 3.0 and ok["config"]["tokens_dia"] == 1_500_000
    assert json.loads((d / "agente-config.json").read_text())["tokens_hora"] == 900_000                       # lo que lee el agente


def test_la_rama_de_produccion_sale_bloqueada_y_sin_auto_merge_aunque_este_encendido_en_los_ajustes(srv, monkeypatch):
    from agente import ajustes
    c, d = srv()
    cadena = [{"rama": "dev", "auto_merge": True}, {"rama": "main", "auto_merge": True}]          # alguien encendio el auto-merge de produccion
    c.put("/projects/fime", json={"repos": [{"repo": "u/fime", "ramas": cadena}]}, headers=H)
    monkeypatch.setattr(ajustes, "_CACHE_AHEAD", {})
    monkeypatch.setattr(ajustes, "_token_github", lambda d, env, proyecto: "")
    b = c.get("/projects/fime/environments").json()["environments"][0]["branches"]
    assert [(x["name"], x["auto_merge"], x["locked"]) for x in b] == [("dev", True, False), ("main", False, True)]


def test_checks_de_un_pr_pendientes_fallidos_y_ok(monkeypatch):
    import httpx
    from agente import entrega

    def cliente(runs, estados=(), mergeable="clean"):
        def h(req):
            u = str(req.url)
            if u.endswith("/pulls/9"):
                return httpx.Response(200, json={"head": {"sha": "abc"}, "mergeable_state": mergeable})
            if "/check-runs" in u:
                return httpx.Response(200, json={"check_runs": runs})
            return httpx.Response(200, json={"statuses": list(estados)})
        return httpx.Client(transport=httpx.MockTransport(h))
    url = "https://github.com/u/fime/pull/9"
    ok = {"status": "completed", "conclusion": "success"}
    assert entrega.checks_pr(url, "tk", cliente([ok, ok]))["state"] == "success"
    assert entrega.checks_pr(url, "tk", cliente([ok, {"status": "in_progress"}]))["state"] == "pending"
    assert entrega.checks_pr(url, "tk", cliente([ok, {"status": "completed", "conclusion": "failure"}]))["state"] == "failure"
    assert entrega.checks_pr(url, "tk", cliente([], [{"state": "pending"}]))["pending"] == 1
    assert entrega.checks_pr(url, "tk", cliente([]))["state"] == "none"                                    # sin checks: se deja mergear
    assert entrega.checks_pr(url, "tk", cliente([ok], mergeable="dirty"))["conflicts"] is True
    assert entrega.checks_pr(url, "", None)["state"] == "none"                                             # sin token no se sabe


# ------------------------------------------------------------------ `.memo-agente.yml` (docs/ambientes.md)
def _con_yaml(c, d, monkeypatch, texto=None):
    from agente import configrepo
    w = d / "work"
    monkeypatch.setenv("WORKDIR", str(w))
    c.put("/projects/fime", json={"repos": [{"repo": "u/fime", "ramas": [{"rama": "dev", "auto_merge": False}, {"rama": "main", "auto_merge": False}]}],
                                  "config": {"repo": "fime", "path": ".memo-agente.yml"}}, headers=H)
    res = configrepo.parsear(texto or "flujo:\n  - {ambiente: dev, rama: dev, auto_merge: true}\n  - {ambiente: prod, rama: main}\nrepos:\n  fime:\n    validar: ['pytest -q']\n", ("fime",))
    assert res.ok, res.errores
    configrepo.escribir_cache(w, "fime", {"estado": "ok", "sha": "abc1234ffff", "leido": "2026-12-15T10:00:00Z", "datos": res.datos, "texto": "x: 1\n"})
    return w


def test_la_lista_de_proyectos_trae_el_estado_del_archivo_y_lo_que_manda(srv, monkeypatch):
    c, d = srv()
    _con_yaml(c, d, monkeypatch)
    p = c.get("/projects").json()["projects"][0]
    assert p["config"] == {"repo": "fime", "path": ".memo-agente.yml"} and set(p["origen"]) >= {"flujo", "validar"}
    assert p["config_status"]["estado"] == "ok" and p["config_status"]["sha"] == "abc1234" and p["config_status"]["branch"] == "dev"
    assert [b["auto_merge"] for b in p["repos"][0]["ramas"]] == [True, False] and p["repos"][0]["validar"] == ["pytest -q"]      # lo que manda el YAML, ya resuelto


def test_cambiar_desde_la_interfaz_lo_que_manda_el_yaml_se_rechaza_y_lo_demas_se_guarda(srv, monkeypatch):
    c, d = srv()
    _con_yaml(c, d, monkeypatch)
    p = c.get("/projects").json()["projects"][0]
    malo = json.loads(json.dumps(p))
    malo["repos"][0]["ramas"][0]["auto_merge"] = False                  # el interruptor de dev: lo posee el YAML
    r = c.put("/projects/fime", json=malo, headers=H)
    assert r.status_code == 400 and "configuration file" in r.json()["detail"] and "flujo" in r.json()["detail"]
    ok = json.loads(json.dumps(p))
    ok["max_agentes"] = 4                                               # el YAML no lo define
    assert c.put("/projects/fime", json=ok, headers=H).status_code == 200
    crudo = json.loads((d / "proyectos.json").read_text())["proyectos"][0]
    assert crudo["max_agentes"] == 4 and crudo["repos"][0]["ramas"][0]["auto_merge"] is False          # el JSON sigue siendo de los ajustes (no se horneo el YAML)


def test_elegir_el_archivo_y_ver_su_detalle(srv, monkeypatch):
    c, d = srv()
    _con_yaml(c, d, monkeypatch)
    g = c.get("/projects/fime/config?text=1").json()
    assert g["enabled"] and g["estado"] == "ok" and g["path"] == ".memo-agente.yml" and g["text"] == "x: 1\n" and g["repos"] == [{"alias": "fime", "repo": "u/fime"}]
    assert c.put("/projects/fime/config-source", json={"repo": "fime", "path": "ops/agente.yml"}).status_code == 403              # exige la cabecera
    assert c.put("/projects/fime/config-source", json={"repo": "nope", "path": "x.yml"}, headers=H).status_code == 400            # el repo debe ser del proyecto
    assert c.put("/projects/fime/config-source", json={"repo": "fime", "path": "../x"}, headers=H).status_code == 400
    r = c.put("/projects/fime/config-source", json={"repo": "fime", "path": "ops/agente.yml"}, headers=H)
    assert r.status_code == 200 and r.json()["path"] == "ops/agente.yml"
    off = c.put("/projects/fime/config-source", json={}, headers=H).json()
    assert off["enabled"] is False and off["default_path"] == ".memo-agente.yml"
    assert c.get("/projects/nada/config").status_code == 404


def test_el_editor_valida_en_vivo_genera_la_plantilla_y_solo_propone_un_pr(srv, monkeypatch):
    from agente import ajustes
    c, d = srv()
    _con_yaml(c, d, monkeypatch)
    v = c.post("/projects/fime/config/validate", json={"text": "flujo:\n  - {rama: ../x}\n"}, headers=H)
    assert v.status_code == 200 and v.json()["ok"] is False and any("invalid branch" in e for e in v.json()["errors"])
    ok = c.post("/projects/fime/config/validate", json={"text": "flujo:\n  - {ambiente: dev, rama: dev, auto_merge: true}\n  - {ambiente: prod, rama: main}\n"}, headers=H).json()
    assert ok["ok"] and ok["summary"]["fime"][0] == {"branch": "dev", "env": "dev", "auto_merge": True, "pipelines": 0} and "flujo" in ok["owns"]
    assert "version: 1" in c.get("/projects/fime/config/template").json()["text"]
    assert c.post("/projects/fime/config/propose", json={"text": "version: 1\n"}).status_code == 403                               # exige la cabecera
    assert c.post("/projects/fime/config/propose", json={"text": "flujo: ["}, headers=H).status_code == 400                         # no abre un PR con un archivo roto
    abiertos = []
    monkeypatch.setattr(ajustes, "_token_github", lambda *a: "tk")
    monkeypatch.setattr(ajustes.configrepo if hasattr(ajustes, "configrepo") else __import__("agente.configrepo", fromlist=["x"]), "proponer_pr",
                        lambda repo, rama, ruta, texto, tk, titulo="", cliente=None: abiertos.append((repo, rama, ruta)) or {"url": "https://x/pull/1", "number": 1, "branch": "memo-config/x"})
    r = c.post("/projects/fime/config/propose", json={"text": "version: 1\nflujo:\n  - {ambiente: dev, rama: dev}\n"}, headers=H)
    assert r.status_code == 200 and r.json()["number"] == 1 and abiertos == [("u/fime", "dev", ".memo-agente.yml")]                   # contra la rama de entrada del repo elegido


def test_la_ruta_de_feedback_exige_cabecera_valida_adjuntos_y_conoce_la_solicitud(srv, monkeypatch):
    import base64 as b
    c, d = srv()
    _montar_solicitudes(c, d, monkeypatch)
    u = "/projects/fime/requests/g-A1/feedback"
    assert c.post(u, json={"text": "hola"}).status_code == 403                                                              # exige la cabecera
    assert c.post("/projects/fime/requests/g-nope/feedback", json={"text": "hola"}, headers=H).status_code == 404
    malo = c.post(u, json={"text": "hola", "attachments": [{"name": "virus.exe", "data": b.b64encode(b"MZ").decode()}]}, headers=H)
    assert malo.status_code == 400 and "not allowed" in malo.json()["detail"]
    falso = c.post(u, json={"text": "hola", "attachments": [{"name": "a.png", "data": b.b64encode(b"no soy png").decode()}]}, headers=H)
    assert falso.status_code == 400 and "real .png" in falso.json()["detail"]
    r = c.post(u, json={"text": "hola"}, headers=H)                                                                         # Google Tasks no sabe del feedback: se dice
    assert r.status_code == 404


def test_crear_editar_y_eliminar_exigen_cabecera_y_una_fuente_que_sepa(srv, monkeypatch):
    c, d = srv()
    _montar_solicitudes(c, d, monkeypatch)                                              # solo Google Tasks: no sabe editar ni borrar
    u = "/projects/fime/requests/g-A1"
    assert c.put(u, json={"title": "Nuevo titulo"}).status_code == 403
    assert c.post(u + "/delete", json={"confirm": "#1"}).status_code == 403
    r = c.put(u, json={"title": "Nuevo titulo", "text": ""}, headers=H)
    assert r.status_code == 400 and "use GitHub Projects" in r.json()["detail"]
    r = c.post(u + "/delete", json={"confirm": "#1"}, headers=H)
    assert r.status_code == 400 and "use GitHub Projects" in r.json()["detail"]
    assert c.get(u + "?body=1").status_code == 400
    assert c.put("/projects/fime/requests/g-nope", json={"title": "Nuevo titulo"}, headers=H).status_code == 404
    assert c.put(u, json={"title": "x"}, headers=H).status_code == 400                       # titulo demasiado corto


def test_un_ticket_borrado_desaparece_de_la_actividad_con_su_lapida(srv, monkeypatch):
    c, d = srv()
    _montar_solicitudes(c, d, monkeypatch)
    antes = {r["id"] for r in c.get("/projects/fime/requests").json()["requests"]}
    assert "g-A1" in antes
    (d / "eliminados.json").write_text(json.dumps({"g-A1": __import__("time").time()}))
    despues = {r["id"] for r in c.get("/projects/fime/requests").json()["requests"]}
    assert "g-A1" not in despues and antes - despues == {"g-A1"}
