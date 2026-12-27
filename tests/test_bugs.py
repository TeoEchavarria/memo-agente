"""B · Reporte de bugs: parecido con issues abiertos, sanitizado de lo que sale a GitHub y los dos caminos (crear / sumarse)."""
import base64
import json
import threading

import httpx
import pytest

from agente import ajustes, bugs

PNG = "data:image/png;base64," + base64.b64encode(b"\x89PNG\r\n\x1a\n" + b"0" * 64).decode()


def issue(n, titulo, cuerpo="", votos=0, **extra):
    return {"number": n, "title": titulo, "body": cuerpo, "html_url": f"https://github.com/o/r/issues/{n}", "reactions": {"+1": votos}, "comments": 0, **extra}


def con_firma(pagina, fallos):
    return "<!-- memo-bug " + json.dumps({"page": pagina, "fails": fallos}) + " -->"


# ---------------------------------------------------------------- parecido
def test_el_mismo_fallo_con_otras_palabras_se_reconoce():
    abiertos = [issue(1, "Projects page shows a blank list after saving a repo", "The recent activity list is empty and the spinner never stops"),
                issue(2, "Dark theme: buttons unreadable in the jobs table"),
                issue(3, "Usage chart shows wrong cost for Haiku")]
    r = {"title": "Projects list is blank", "found": "After I save a repo the projects list stays blank, spinner keeps going", "expected": "See my projects", "page": "#/projects"}
    out = bugs.parecidos(r, abiertos)
    assert out and out[0]["number"] == 1 and out[0]["score"] >= 0.3


def test_lo_que_no_se_parece_no_se_ofrece():
    r = {"found": "The catalog upload button does nothing with csv files", "expected": "File uploads", "page": "#/catalog"}
    assert bugs.parecidos(r, [issue(2, "Dark theme buttons unreadable in the jobs table"), issue(3, "Usage chart shows wrong cost")]) == []


def test_tolera_erratas_y_plurales():
    assert bugs.similitud("the requests lists never loads", "request list never load") > 0.4


def test_una_peticion_fallida_igual_en_la_misma_pantalla_basta():
    abiertos = [issue(5, "Server problem", "Something breaks",
                      body=con_firma("projects", ["GET /projects/:id/requests 500"]))]
    r = {"found": "Nothing shows", "expected": "A list", "page": "#/projects/fime?scope=all",
         "requests": [{"method": "GET", "path": "/api/settings/projects/fime/requests?sync=1", "status": 500},
                      {"method": "GET", "path": "/projects/42/requests", "status": 500}]}
    out = bugs.parecidos(r, abiertos)
    assert out and out[0]["number"] == 5 and any("failing request" in x for x in out[0]["reasons"])


def test_ignora_pull_requests_y_ordena_por_puntaje_y_votos():
    abiertos = [issue(1, "Projects blank list", pull_request={"url": "x"}), issue(2, "Projects blank list when saving", votos=1), issue(3, "Projects blank list when saving", votos=4)]
    out = bugs.parecidos({"found": "projects blank list when saving", "expected": "x", "page": "#/projects"}, abiertos)
    assert [x["number"] for x in out] == [3, 2]


def test_las_rutas_pierden_ids_y_query():
    assert bugs.ruta_normal("/api/settings/projects/12/runs/9f8e7d6c5b4a?x=1") == "/api/settings/projects/:id/runs/:id"
    assert bugs.pantalla("#/projects/fime?scope=x") == "projects"


# ---------------------------------------------------------------- lo que sale hacia GitHub
def test_las_peticiones_solo_llevan_metodo_ruta_estado_y_ms():
    sucias = [{"method": "post", "path": "https://x.io/api/settings/connections/github?token=SECRETO", "status": 403, "ms": 12,
               "headers": {"Authorization": "Bearer SECRETO"}, "body": "SECRETO"}] + ["no soy un dict"] * 3
    out = bugs.limpiar_peticiones(sucias)
    assert out == [{"method": "POST", "path": "/api/settings/connections/github", "status": 403, "ms": 12}]
    assert "SECRETO" not in json.dumps(out)
    assert len(bugs.limpiar_peticiones([{"path": "/a"}] * 500)) == bugs.MAX_PETICIONES


def test_el_cuerpo_rompe_menciones_y_lleva_la_firma():
    cuerpo = bugs.cuerpo_issue({"found": "ping @someone now", "expected": "nada", "page": "#/projects"},
                               [{"method": "GET", "path": "/api/x/1", "status": 500, "ms": 3}], {"shot": "https://u/s.png"}, {"browser": "UA", "viewport": "1x1"})
    assert "@someone" not in cuerpo and "@\u200bsomeone" in cuerpo
    assert "![screenshot](https://u/s.png)" in cuerpo and "## How I got here" not in cuerpo
    assert bugs.firma_de({"body": cuerpo}) == {"page": "projects", "fails": ["GET /api/x/:id 500"]}


def test_imagenes_solo_png_jpeg_webp_reales_y_chicas():
    assert bugs.decodificar_imagen(PNG)[0] == "png"
    for malo in ("data:image/svg+xml;base64,PHN2Zz4=", "data:text/html;base64,PGI+", "http://x/y.png",
                 "data:image/png;base64," + base64.b64encode(b"no soy png").decode(),
                 "data:image/png;base64," + base64.b64encode(b"\x89PNG\r\n\x1a\n" + b"0" * (bugs.MAX_IMAGEN + 1)).decode()):
        with pytest.raises(bugs.ErrorBugs):
            bugs.decodificar_imagen(malo)


def test_sin_texto_no_hay_reporte():
    with pytest.raises(bugs.ErrorBugs):
        bugs.validar({"found": "  ", "expected": "x"})
    bugs.validar({"found": "x", "expected": ""})                    # una sola frase basta


# ---------------------------------------------------------------- GitHub falso
class GH:
    def __init__(self, rama=False, estado="open"):
        self.llamadas, self.rama, self.estado = [], rama, estado
        self.cliente = httpx.Client(transport=httpx.MockTransport(self.responder), timeout=5)

    def responder(self, req):
        ruta, m = req.url.path, req.method
        cuerpo = json.loads(req.content) if req.content else None
        self.llamadas.append((m, ruta, cuerpo))
        if m == "GET" and ruta == "/repos/o/r/issues":
            return httpx.Response(200, json=[issue(7, "Existing"), issue(8, "A PR", pull_request={"url": "x"})])
        if m == "GET" and ruta == "/repos/o/r/git/ref/heads/bug-evidence":
            return httpx.Response(200 if self.rama else 404, json={})
        if m == "GET" and ruta == "/repos/o/r":
            return httpx.Response(200, json={"default_branch": "main"})
        if m == "GET" and ruta == "/repos/o/r/git/ref/heads/main":
            return httpx.Response(200, json={"object": {"sha": "abc"}})
        if m == "POST" and ruta == "/repos/o/r/git/refs":
            return httpx.Response(201, json={})
        if m == "PUT" and ruta.startswith("/repos/o/r/contents/reports/"):
            return httpx.Response(201, json={})
        if m == "POST" and ruta == "/repos/o/r/issues":
            return httpx.Response(201, json={"number": 99, "html_url": "https://github.com/o/r/issues/99"})
        if m == "GET" and ruta == "/repos/o/r/issues/7":
            return httpx.Response(200, json=issue(7, "Existing", state=self.estado, votos=3))
        if m == "POST" and ruta in ("/repos/o/r/issues/7/comments", "/repos/o/r/issues/7/reactions"):
            return httpx.Response(201, json={})
        return httpx.Response(404, json={})


REPORTE = {"found": "It breaks", "expected": "It works", "page": "#/projects", "screenshot": PNG, "path_screenshot": PNG,
           "requests": [{"method": "GET", "path": "/api/x", "status": 500, "ms": 1}]}


def test_crear_sube_las_capturas_a_la_rama_de_evidencia_y_abre_el_issue():
    gh = GH()
    r = bugs.crear("o/r", "tk", REPORTE, {"browser": "UA"}, gh.cliente)
    assert r == {"mode": "new", "number": 99, "url": "https://github.com/o/r/issues/99", "title": "It breaks"}
    metodos = [(m, p) for m, p, _ in gh.llamadas]
    assert ("POST", "/repos/o/r/git/refs") in metodos and sum(1 for m, p in metodos if m == "PUT") == 2
    nuevo = next(c for m, p, c in gh.llamadas if m == "POST" and p == "/repos/o/r/issues")
    assert nuevo["labels"] == ["bug-report"] and "blob/bug-evidence/reports/" in nuevo["body"]
    assert "| GET | `/api/x` | 500 | 1 |" in nuevo["body"]


def test_sumarse_comenta_y_vota_sin_crear_otro_issue():
    gh = GH(rama=True)
    r = bugs.sumarse("o/r", "tk", 7, REPORTE, gh.cliente)
    assert r["mode"] == "join" and r["votes"] == 3
    metodos = [(m, p) for m, p, _ in gh.llamadas]
    assert ("POST", "/repos/o/r/issues/7/comments") in metodos and ("POST", "/repos/o/r/issues") not in metodos
    voto = next(c for m, p, c in gh.llamadas if p.endswith("/reactions"))
    assert voto == {"content": "+1"}
    assert "also happened to me" in next(c for m, p, c in gh.llamadas if p.endswith("/comments"))["body"]


def test_no_se_suma_a_un_issue_cerrado():
    with pytest.raises(bugs.ErrorBugs, match="closed"):
        bugs.sumarse("o/r", "tk", 7, REPORTE, GH(rama=True, estado="closed").cliente)


def test_sin_permiso_el_mensaje_dice_que_falta():
    c = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(403, json={})))
    with pytest.raises(bugs.ErrorBugs, match="Issues"):
        bugs.abiertos("o/r", "tk", c)


def test_abiertos_descarta_pull_requests():
    assert [i["number"] for i in bugs.abiertos("o/r", "tk", GH().cliente)] == [7]


# ---------------------------------------------------------------- por HTTP (ajustes)
H = {"X-Requested-With": "memo-agente"}


@pytest.fixture
def srv(tmp_path):
    from pathlib import Path
    cfg = Path(__file__).resolve().parents[1] / "config"
    s = ajustes.servir(0, tmp_path, {"VOLUMES_DIR": str(tmp_path / "vol"), "WORKDIR": str(tmp_path / "work"), "BUGS_REPO": "o/r", "GITHUB_TOKEN": "ghp_real_token_123"}, cfg)
    threading.Thread(target=s.serve_forever, daemon=True).start()
    yield httpx.Client(base_url=f"http://127.0.0.1:{s.server_address[1]}", timeout=5)
    s.shutdown()


def test_config_solo_dice_repo_y_si_hay_token(srv):
    r = srv.get("/bugs/config").json()
    assert r == {"repo": "o/r", "connected": True, "version": ""} and "ghp_real" not in json.dumps(r)


def test_escribir_exige_la_cabecera(srv):
    assert srv.post("/bugs/similar", json={}).status_code == 403
    assert srv.post("/bugs/report", json={}).status_code == 403


def test_enviar_valida_antes_de_tocar_la_red(srv):
    r = srv.post("/bugs/report", headers=H, json={"mode": "new", "found": "  "})
    assert r.status_code == 400 and "found" in r.json()["detail"]
    assert srv.post("/bugs/report", headers=H, json={"mode": "otro", "found": "x", "expected": "y"}).status_code == 400
    assert srv.post("/bugs/report", headers=H, json={"mode": "join", "found": "x", "expected": "y"}).status_code == 400


def test_similar_y_enviar_por_el_servicio(srv, monkeypatch):
    gh = GH()
    monkeypatch.setattr(ajustes.bugs, "abiertos", lambda repo, tk, c=None: [issue(7, "It breaks on projects page", "It breaks", votos=2)])
    r = srv.post("/bugs/similar", headers=H, json={"found": "It breaks on the projects page", "expected": "works", "page": "#/projects"}).json()
    assert r["repo"] == "o/r" and r["matches"][0]["number"] == 7
    real = httpx.Client
    monkeypatch.setattr(ajustes.bugs.httpx, "Client", lambda **k: gh.cliente)
    ok = srv.post("/bugs/report", headers=H, json={"mode": "new", "found": "It breaks", "expected": "works", "page": "#/projects"})
    assert ok.status_code == 200 and ok.json()["number"] == 99
    monkeypatch.setattr(ajustes.bugs.httpx, "Client", real)


def test_sin_token_pide_conectar_github(tmp_path):
    from pathlib import Path
    cfg = Path(__file__).resolve().parents[1] / "config"
    s = ajustes.servir(0, tmp_path, {"VOLUMES_DIR": str(tmp_path / "vol"), "WORKDIR": str(tmp_path / "work")}, cfg)
    threading.Thread(target=s.serve_forever, daemon=True).start()
    try:
        c = httpx.Client(base_url=f"http://127.0.0.1:{s.server_address[1]}", timeout=5)
        assert c.get("/bugs/config").json()["connected"] is False
        r = c.post("/bugs/similar", headers=H, json={"found": "x", "expected": "y"})
        assert r.status_code == 400 and "Connect GitHub" in r.json()["detail"]
    finally:
        s.shutdown()


def test_cualquier_rol_puede_reportar():
    from agente import permisos
    assert permisos.regla("POST", "/bugs/similar") == ("G", "reportar", None) and permisos.regla("POST", "/bugs/report")[1] == "reportar"
    from agente import equipos
    assert equipos.puede("viewer", "reportar")


# ---------------------------------------------------------------- reporte de una frase
def test_el_issue_de_una_frase_lleva_proyecto_errores_y_version():
    gh = GH()
    r = bugs.crear("o/r", "tk", {"found": "Save does nothing", "page": "#/jobs", "errors": [{"message": "TypeError: x is undefined", "at": "jobs.js:12", "times": 3}]},
                   {"browser": "UA", "version": "abc1234"}, gh.cliente, proyecto="memo-agente")
    assert r["title"] == "[memo-agente] #s Save does nothing"
    cuerpo = next(c for m, p, c in gh.llamadas if m == "POST" and p == "/repos/o/r/issues")["body"]
    assert "What I expected" not in cuerpo and "version `abc1234`" in cuerpo
    assert "- `TypeError: x is undefined` (jobs.js:12) ×3" in cuerpo


def test_los_errores_salen_sin_correos_tokens_ni_direcciones():
    e = bugs.limpiar_errores([
        {"message": "Failed for ana@example.com at https://host/x?token=1", "at": "a.js:1"},
        {"message": "bearer abcdefghijkl rejected", "at": "../../etc/passwd"},
        {"message": "id " + "a1" * 20}, {"message": ""}, "no", {"message": "x" * 900, "times": "9"}])
    assert [x["message"] for x in e[:3]] == ["Failed for [email] at [url]", "[hidden] rejected", "id [hidden]"]
    assert [x["at"] for x in e] == ["a.js:1", "", "", ""] and len(e) == 4 and e[3]["times"] == 1
    assert len(bugs.limpiar_errores([{"message": f"e{i}"} for i in range(50)])) == bugs.MAX_ERRORES
    assert bugs.limpiar_errores("x") == []


def test_un_token_pegado_en_el_texto_no_llega_al_issue():
    gh = GH()
    tk = "ghp_" + "a1B2" * 9
    bugs.crear("o/r", "tk", {"found": "fails with " + tk}, {}, gh.cliente)
    nuevo = next(c for m, p, c in gh.llamadas if m == "POST" and p == "/repos/o/r/issues")
    assert tk not in json.dumps(nuevo)


def test_el_titulo_nombra_el_proyecto_que_tiene_el_repo(srv, tmp_path, monkeypatch):
    from agente import proyectos
    monkeypatch.setattr(ajustes.proyectos, "cargar_proyectos", lambda *a, **k: {"web": proyectos.Proyecto("web", "O/R")})
    from pathlib import Path
    assert ajustes._proyecto_de_repo(tmp_path, Path("."), "o/r") == "web" and ajustes._proyecto_de_repo(tmp_path, Path("."), "o/otro") == ""


def test_la_version_solo_si_parece_un_commit():
    assert ajustes.version({"MEMO_VERSION": "abc1234"}) == "abc1234" and ajustes.version({"MEMO_VERSION": "a b`"}) == "" and ajustes.version({}) == ""


def test_el_mismo_texto_se_ofrece_como_el_mismo_bug():
    otros = [issue(8, "Jobs list is slow"), issue(9, "Catalog upload fails")]
    r = bugs.parecidos({"found": "Save does nothing on the jobs page"}, [issue(7, "Save does nothing on jobs page", "Save does nothing on jobs page"), *otros])
    assert r[0]["number"] == 7 and r[0]["close"] is True and not any(x["close"] for x in r[1:])
