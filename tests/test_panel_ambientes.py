"""D4 · Panel Ambientes: la vista por repo (reglas + commits pendientes) y la promocion desde la interfaz. Sin red."""
import httpx
import pytest

from agente import proyectos

if not hasattr(proyectos, "Rama"):          # D2 (la cadena de ramas) aun no esta en esta rama
    pytest.skip("necesita el modelo de ambientes de D2", allow_module_level=True)

from agente import panel_ambientes as PA  # noqa: E402

ENV = {"GITHUB_TOKEN": "ghp_prueba"}
RAMAS = [{"nombre": "main", "ambiente": "dev", "auto_merge": True, "auto_validate": True},
         {"nombre": "staging", "ambiente": "pruebas"}, {"nombre": "prod", "ambiente": "prod", "auto_merge": True}]


def _cliente(vistos: list, ahead=None, merge=201):
    ahead = ahead or {}

    def h(req: httpx.Request):
        vistos.append((req.method, req.url.path))
        if req.method == "GET" and "/compare/" in req.url.path:
            base_head = req.url.path.split("/compare/")[1]
            if base_head not in ahead:
                return httpx.Response(404, json={})
            return httpx.Response(200, json={"ahead_by": ahead[base_head]})
        if req.method == "POST" and req.url.path.endswith("/merges"):
            return httpx.Response(merge, json={})
        return httpx.Response(404, json={})
    return httpx.Client(transport=httpx.MockTransport(h))


def _guardar(tmp_path, ramas=RAMAS, repos=None):
    proyectos.guardar(tmp_path, tmp_path, "web", {"repos": repos or [{"repo": "u/web", "rama_base": "main"}], "ramas": ramas})


def test_vista_reglas_y_pendientes(tmp_path):
    _guardar(tmp_path, repos=[{"repo": "u/web", "rama_base": "main"}, {"repo": "u/web-api", "alias": "api", "rama_base": "dev"}])
    v = PA.vista(tmp_path, tmp_path, ENV, "web", _cliente([], {"staging...main": 2}))
    web, api = v["repos"]
    dev, pru, prod = web["branches"]
    assert dev["auto_merge"] and dev["auto_validate"] and dev["next"] == "staging" and dev["pending"] is None
    assert pru["pending"] == 2 and pru["ambiente"] == "pruebas"
    assert prod["requires_authorization"] and not prod["auto_merge"] and prod["pending"] is None and prod["next"] is None
    assert web["configured"] and not api["configured"] and [b["nombre"] for b in api["branches"]] == ["dev"]


def test_vista_sin_token_no_llama_a_github(tmp_path):
    _guardar(tmp_path)
    vistos: list = []
    v = PA.vista(tmp_path, tmp_path, {}, "web", _cliente(vistos))
    assert vistos == [] and v["repos"][0]["branches"][1]["pending"] is None


def test_vista_proyecto_desconocido(tmp_path):
    with pytest.raises(KeyError):
        PA.vista(tmp_path, tmp_path, ENV, "nada")


DOS = [{"nombre": "main", "ambiente": "dev"}, {"nombre": "prod", "ambiente": "prod"}]


def test_promover_dev_a_pruebas(tmp_path):
    _guardar(tmp_path)
    vistos: list = []
    r = PA.promover(tmp_path, tmp_path, ENV, "web", {"from": "main", "authorized": True}, _cliente(vistos))
    assert r["promovida"] and r["hacia"] == "staging"
    assert ("POST", "/repos/u/web/merges") in vistos


def test_promover_a_prod_con_autorizacion(tmp_path):
    _guardar(tmp_path, DOS)
    vistos: list = []
    r = PA.promover(tmp_path, tmp_path, ENV, "web", {"from": "main", "authorized": True}, _cliente(vistos))
    assert r["promovida"] and r["hacia"] == "prod"


def test_promover_a_prod_sin_autorizacion_no_fusiona(tmp_path):
    _guardar(tmp_path, DOS)
    vistos: list = []
    r = PA.promover(tmp_path, tmp_path, ENV, "web", {"from": "main"}, _cliente(vistos))
    assert not r["promovida"] and "authorization" in r["motivo"] and vistos == []


def test_desde_pruebas_sin_checks_no_promueve(tmp_path):
    """El panel no corre `validar`: la regla de D2 (pruebas exige checks) se respeta y el motivo vuelve a la interfaz."""
    _guardar(tmp_path)
    vistos: list = []
    r = PA.promover(tmp_path, tmp_path, ENV, "web", {"from": "staging", "authorized": True}, _cliente(vistos))
    assert not r["promovida"] and "checks" in r["motivo"] and vistos == []


def test_promover_rama_desconocida(tmp_path):
    _guardar(tmp_path)
    with pytest.raises(ValueError):
        PA.promover(tmp_path, tmp_path, ENV, "web", {"from": "otra", "authorized": True})
