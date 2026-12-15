"""D2 · Ambientes: cada rama de la cadena tiene un rol (dev, pruebas, prod) y sus reglas."""
import json
from types import SimpleNamespace

import pytest

from agente import ajustes, entrega, eventos, proyectos
from agente.proyectos import Rama

CADENA = [{"nombre": "dev", "ambiente": "dev", "auto_validate": True, "auto_merge": True},
          {"nombre": "pruebas", "ambiente": "pruebas", "auto_merge": True},
          {"nombre": "main", "ambiente": "prod", "auto_merge": True, "autorizacion": "ninguna"}]


def _p(ramas=CADENA, **k):
    return proyectos.validar("web", {"repo": "u/web", "ramas": ramas, **k})


# ---------------------------------------------------------------- compatibilidad
def test_proyecto_antiguo_se_lee_igual(tmp_path):
    (tmp_path / "proyectos.json").write_text(json.dumps({"proyectos": [{"id": "web", "repo": "u/web", "rama_base": "dev"}]}))
    p = proyectos.cargar_proyectos(tmp_path / "no", tmp_path)["web"]
    assert p.cadena == (Rama("dev", ambiente="dev"),) and p.auto_validate is False        # (mezclado con C: `ramas` siempre trae la cadena del repo)


def test_cadena_antigua_sin_ambientes_y_auto_validate_global(tmp_path):
    (tmp_path / "proyectos.json").write_text(json.dumps({"proyectos": [
        {"id": "web", "repo": "u/web", "auto_validate": True, "ramas": ["dev", "staging", {"nombre": "main", "auto_merge": True}]}]}))
    p = proyectos.cargar_proyectos(tmp_path / "no", tmp_path)["web"]
    assert [r.ambiente for r in p.cadena] == ["dev", "staging", "prod"]
    assert p.auto_validate is True and p.cadena[0].auto_validate is True
    assert p.cadena[-1].autorizacion == "persona"


def test_guardar_y_releer(tmp_path):
    proyectos.guardar(tmp_path / "no", tmp_path, "web", {"repo": "u/web", "ramas": CADENA})
    p = proyectos.cargar_proyectos(tmp_path / "no", tmp_path)["web"]
    assert [r.nombre for r in p.ramas] == ["dev", "pruebas", "main"] and p.auto_validate
    amb = ajustes.lista_ambientes(tmp_path, tmp_path / "no")["environments"][0]
    assert amb["project"] == "web" and amb["branches"][2]["autorizacion"] == "persona"


# ---------------------------------------------------------------- validacion de ajustes
@pytest.mark.parametrize("ramas", [
    [{"nombre": f"r{i}"} for i in range(7)],
    [{"nombre": "dev"}, {"nombre": "dev"}],
    [{"nombre": "main", "ambiente": "prod"}, {"nombre": "dev", "ambiente": "dev"}],
    [{"nombre": "pruebas", "ambiente": "pruebas"}, {"nombre": "main", "ambiente": "prod"}],
    [{"nombre": "dev"}, {"nombre": "pruebas", "ambiente": "pruebas"}],
    [{"nombre": "dev", "autorizacion": "robot"}],
    [{"nombre": "../x"}],
    "dev",
])
def test_ajustes_invalidos(ramas):
    with pytest.raises(ValueError):
        _p(ramas)


# ---------------------------------------------------------------- reglas
def test_dev_auto_merge_si_pasan_checks():
    p = _p()
    assert proyectos.merge_automatico(p, True)[0] is True
    assert proyectos.merge_automatico(p, False)[0] is False


def test_sin_cadena_no_hay_merge_automatico():
    assert proyectos.merge_automatico(proyectos.validar("web", {"repo": "u/web"}), True)[0] is False


def test_pruebas_exige_validar():
    p = _p()
    assert proyectos.puede_promover(p, "dev", None)[0] is True
    ok, motivo = proyectos.puede_promover(p, "pruebas", False, autorizado=True)
    assert not ok and "failed" in motivo
    assert proyectos.puede_promover(p, "pruebas", None, autorizado=True)[0] is False


@pytest.mark.parametrize("ultima", [
    {"nombre": "main", "ambiente": "prod", "auto_merge": True, "auto_validate": True, "autorizacion": "ninguna"},
    {"nombre": "main", "ambiente": "release", "auto_merge": True},
])
def test_prod_nunca_se_mergea_sola(ultima):
    p = _p([CADENA[0], CADENA[1], ultima])
    ok, motivo = proyectos.puede_promover(p, "pruebas", True)
    assert not ok and "person" in motivo
    assert proyectos.puede_promover(p, "pruebas", True, autorizado=True)[0] is True
    solo_prod = _p([ultima | {"ambiente": "prod"}])
    assert proyectos.merge_automatico(solo_prod, True)[0] is False


# ---------------------------------------------------------------- promover (criterio de hecho)
class _Cliente:
    def __init__(self):
        self.merges = []

    def post(self, url, json, headers):
        self.merges.append((json["head"], json["base"]))
        return SimpleNamespace(status_code=201)


def test_llega_hasta_pruebas_y_se_detiene_en_prod(tmp_path, monkeypatch):
    emitidos = []
    monkeypatch.setattr(eventos, "emitir", lambda tipo, texto, **k: emitidos.append((tipo, texto)))
    p, c = _p(), _Cliente()
    ok = lambda wt, p: SimpleNamespace(ok=True, resumen=lambda: "ok")
    assert entrega.promover_cadena(p, "dev", "tk", tmp_path, comprobar=ok, cliente=c)["promovida"] is True
    r = entrega.promover_cadena(p, "pruebas", "tk", tmp_path, comprobar=ok, cliente=c)
    assert r["promovida"] is False and "person" in r["motivo"]
    assert c.merges == [("dev", "pruebas")]
    assert emitidos[-1][0] == "promocion" and "Not promoted" in emitidos[-1][1]


def test_pruebas_que_falla_no_se_promueve(tmp_path, monkeypatch):
    emitidos = []
    monkeypatch.setattr(eventos, "emitir", lambda tipo, texto, **k: emitidos.append(texto))
    p, c = _p(), _Cliente()
    mal = lambda wt, p: SimpleNamespace(ok=False, resumen=lambda: "pytest failed")
    r = entrega.promover_cadena(p, "pruebas", "tk", tmp_path, autorizado=True, comprobar=mal, cliente=c)
    assert r["promovida"] is False and c.merges == []
    assert any("pytest failed" in t for t in emitidos)
