"""Pipelines por ambiente: workflows de GitHub Actions como requisito para promover y como despliegue tras fusionar (docs/ambientes.md)."""
import json

import httpx
import pytest

from agente import entrega, flujo, repos
from agente.proyectos import Rama

from tests.test_ajustes import H, srv  # noqa: F401  (la fixture `srv` y la cabecera de confirmacion)


def _cliente(respuestas):
    visto = []

    def h(req):
        visto.append((req.method, str(req.url), req.content.decode() if req.content else ""))
        for clave, resp in respuestas.items():
            if clave in str(req.url):
                return resp(req) if callable(resp) else resp
        return httpx.Response(404, json={})
    return httpx.Client(transport=httpx.MockTransport(h)), visto


def _run(estado="completed", conclusion="success", sha="s1"):
    return httpx.Response(200, json={"workflow_runs": [{"status": estado, "conclusion": conclusion, "head_sha": sha, "html_url": "https://github.com/u/r/actions/runs/1", "id": 1}]})


def test_lanzar_un_workflow_manda_la_rama_y_los_inputs_y_explica_los_errores():
    c, visto = _cliente({"/dispatches": httpx.Response(204)})
    entrega.lanzar_workflow("u/r", "ci.yml", "dev", {"env": "staging"}, "tk", c)
    assert visto[0][0] == "POST" and "/actions/workflows/ci.yml/dispatches" in visto[0][1] and json.loads(visto[0][2]) == {"ref": "dev", "inputs": {"env": "staging"}}
    for codigo, frase in ((403, "workflow` scope"), (404, "workflow_dispatch"), (422, "rejected")):
        c, _ = _cliente({"/dispatches": httpx.Response(codigo, json={})})
        with pytest.raises(repos.ErrorGit, match=frase):
            entrega.lanzar_workflow("u/r", "ci.yml", "dev", None, "tk", c)
    with pytest.raises(repos.ErrorGit, match="no GitHub token|There is no GitHub token"):
        entrega.lanzar_workflow("u/r", "ci.yml", "dev", None, "")


@pytest.mark.parametrize("estado,conclusion,esperado", [("completed", "success", "success"), ("completed", "failure", "failure"), ("in_progress", None, "running"), ("queued", None, "queued")])
def test_estado_de_un_workflow(estado, conclusion, esperado):
    c, visto = _cliente({"/runs": _run(estado, conclusion)})
    assert entrega.estado_workflow("u/r", "ci.yml", "dev", "tk", c)["state"] == esperado
    assert "branch=dev" in visto[0][1]
    c, _ = _cliente({"/runs": httpx.Response(200, json={"workflow_runs": []})})
    assert entrega.estado_workflow("u/r", "ci.yml", "dev", "tk", c)["state"] == "none" and entrega.estado_workflow("u/r", "ci.yml", "dev", "", None)["state"] == "none"


def test_un_requisito_solo_vale_si_paso_sobre_el_ultimo_commit():
    cabeza = lambda sha: httpx.Response(200, json={"object": {"sha": sha}})                       # noqa: E731
    c, _ = _cliente({"/runs": _run(sha="s1"), "/git/ref/heads/dev": cabeza("s1")})
    assert entrega.requisito_ok("u/r", "ci.yml", "dev", "tk", c)[0] is True
    c, _ = _cliente({"/runs": _run(sha="s1"), "/git/ref/heads/dev": cabeza("s2")})                # paso, pero sobre un commit viejo
    ok, motivo, _ = entrega.requisito_ok("u/r", "ci.yml", "dev", "tk", c)
    assert not ok and "older commit" in motivo
    c, _ = _cliente({"/runs": _run("in_progress", None)})
    assert "still running" in entrega.requisito_ok("u/r", "ci.yml", "dev", "tk", c)[1]
    c, _ = _cliente({"/runs": _run(conclusion="failure")})
    assert "failed" in entrega.requisito_ok("u/r", "ci.yml", "dev", "tk", c)[1]
    c, _ = _cliente({"/runs": httpx.Response(200, json={"workflow_runs": []})})
    assert "has not run" in entrega.requisito_ok("u/r", "ci.yml", "dev", "tk", c)[1]


PIPE = {"workflow": "ci.yml", "al": "promover", "requerido": True, "inputs": {}, "ref": ""}


def _proyecto_con_pipeline(c, d):
    cadena = [{"rama": "dev", "auto_merge": True}, {"rama": "main", "auto_merge": False, "pipelines": [PIPE]}]
    c.put("/projects/fime", json={"repos": [{"repo": "u/fime", "ramas": cadena}]}, headers=H)
    # el `pipelines` por rama solo lo pone el YAML: se simula con la cache que el agente deja
    from agente import configrepo
    res = configrepo.parsear("flujo:\n  - {ambiente: dev, rama: dev}\n  - ambiente: prod\n    rama: main\n    pipelines: [{workflow: ci.yml, al: promover}]\n", ("fime",))
    assert res.ok, res.errores
    c.put("/projects/fime", json={"repos": [{"repo": "u/fime", "ramas": cadena[:1] + [{"rama": "main", "auto_merge": False}]}], "config": {"repo": "fime"}}, headers=H)
    configrepo.escribir_cache(d / "work", "fime", {"estado": "ok", "datos": res.datos})


def test_promover_exige_que_el_workflow_requerido_haya_pasado(srv, monkeypatch):
    from agente import ajustes
    c, d = srv()
    monkeypatch.setenv("WORKDIR", str(d / "work"))
    _proyecto_con_pipeline(c, d)
    monkeypatch.setattr(ajustes, "_token_github", lambda *a: "tk")
    promovidos = []
    monkeypatch.setattr(ajustes.entrega, "promover", lambda repo, a, b, tk, *x, **k: promovidos.append((a, b)) or {"number": 5, "url": "u", "merged": True})
    monkeypatch.setattr(ajustes.entrega, "requisito_ok", lambda *a, **k: (False, "ci.yml has not run on dev yet", {}))
    r = c.post("/projects/fime/promote", json={"to": "main"}, headers=H)
    assert r.status_code == 400 and "Required pipeline" in r.json()["detail"] and "has not run on dev" in r.json()["detail"] and promovidos == []
    monkeypatch.setattr(ajustes.entrega, "requisito_ok", lambda *a, **k: (True, "", {}))
    assert c.post("/projects/fime/promote", json={"to": "main"}, headers=H).status_code == 200 and promovidos == [("dev", "main")]


def test_el_panel_dice_si_el_requisito_se_cumple_y_los_pipelines_con_su_estado(srv, monkeypatch):
    from agente import ajustes
    c, d = srv()
    monkeypatch.setenv("WORKDIR", str(d / "work"))
    _proyecto_con_pipeline(c, d)
    monkeypatch.setattr(ajustes, "_token_github", lambda *a: "tk")
    monkeypatch.setattr(ajustes, "_CACHE_AHEAD", {})
    monkeypatch.setattr(ajustes, "_CACHE_WF", {})
    monkeypatch.setattr(ajustes, "_CACHE_REQ", {})
    monkeypatch.setattr(ajustes.entrega, "adelantados", lambda *a, **k: 2)
    monkeypatch.setattr(ajustes.entrega, "estado_workflow", lambda repo, wf, rama, tk, c=None: {"state": "running", "url": "https://x/run/1", "sha": "s", "id": 1})
    monkeypatch.setattr(ajustes.entrega, "requisito_ok", lambda *a, **k: (False, "ci.yml is still running on dev", {}))
    b = c.get("/projects/fime/environments").json()["environments"][0]["branches"]
    assert "pipelines" not in b[0] and b[1]["pipelines"] == [{"workflow": "ci.yml", "al": "promover", "required": True, "branch": "dev", "state": "running", "url": "https://x/run/1"}]
    assert b[1]["gate"] == {"workflow": "ci.yml", "reason": "ci.yml is still running on dev", "state": "running"}


def test_solo_se_pueden_lanzar_los_workflows_de_la_configuracion(srv, monkeypatch):
    from agente import ajustes
    c, d = srv()
    monkeypatch.setenv("WORKDIR", str(d / "work"))
    _proyecto_con_pipeline(c, d)
    monkeypatch.setattr(ajustes, "_token_github", lambda *a: "tk")
    lanzados = []
    monkeypatch.setattr(ajustes.entrega, "lanzar_workflow", lambda repo, wf, ref, ins, tk, c=None: lanzados.append((repo, wf, ref)))
    assert c.post("/projects/fime/pipelines/run", json={"workflow": "ci.yml"}).status_code == 403                  # exige la cabecera
    assert c.post("/projects/fime/pipelines/run", json={"workflow": "borrar-todo.yml"}, headers=H).status_code == 400   # uno que no esta en la configuracion
    r = c.post("/projects/fime/pipelines/run", json={"workflow": "ci.yml"}, headers=H)
    assert r.status_code == 200 and lanzados == [("u/fime", "ci.yml", "dev")]                                        # un requisito para promover corre sobre la rama de ORIGEN


def test_la_cascada_se_detiene_si_falta_un_requisito_y_despliega_tras_fusionar(monkeypatch):
    class Hilos:
        def __init__(self): self.msgs = []
        def anadir(self, pid, tid, de, texto, tipo="mensaje", resumen="", **k): self.msgs.append((tipo, resumen, texto))

    class P:
        id = "fime"

    prod = Rama("main", False, "prod", False, "persona", (), (PIPE,))
    monkeypatch.setattr(flujo.entrega, "requisito_ok", lambda *a, **k: (False, "ci.yml failed on dev", {}))
    assert flujo._requisitos_pendientes("u/fime", prod, "dev", "tk") == "Ci.yml failed on dev."
    monkeypatch.setattr(flujo.entrega, "requisito_ok", lambda *a, **k: (True, "", {}))
    assert flujo._requisitos_pendientes("u/fime", prod, "dev", "tk") == ""
    lanzados, h = [], Hilos()
    monkeypatch.setattr(flujo.entrega, "lanzar_workflow", lambda repo, wf, ref, ins, tk: lanzados.append((wf, ref)))
    dev = Rama("dev", True, "dev", False, "ninguna", (), ({"workflow": "deploy.yml", "al": "merge", "requerido": False, "inputs": {"env": "dev"}, "ref": ""}, PIPE))
    flujo._desplegar(P, h, "t1", "u/fime", dev, "tk")
    assert lanzados == [("deploy.yml", "dev")] and h.msgs[0][0] == "hito"                                              # solo los `al: merge`
    monkeypatch.setattr(flujo.entrega, "lanzar_workflow", lambda *a: (_ for _ in ()).throw(repos.ErrorGit("Could not start deploy.yml: no permission.")))
    flujo._desplegar(P, h, "t1", "u/fime", dev, "tk")
    assert h.msgs[-1][0] == "aviso" and "no permission" in h.msgs[-1][2]                                                # un fallo se dice, no rompe
