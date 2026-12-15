import copy
import json

import pytest

from agente import equipos as E
from agente import proyectos as P

EJEMPLO = {
    "version": 1,
    "personas": [
        {"login": "TeoEchavarria", "nombre": "Teo"},
        {"login": "ana-dev", "nombre": "Ana"},
        {"login": "luis-qa", "nombre": "Luis"},
    ],
    "equipos": [
        {"id": "plataforma", "nombre": "Plataforma",
         "miembros": [{"login": "teoechavarria", "rol": "lead"}, {"login": "ana-dev", "rol": "dev"}]},
        {"id": "movil", "nombre": "App móvil",
         "miembros": [{"login": "ana-dev", "rol": "lead"}, {"login": "luis-qa", "rol": "viewer"}]},
    ],
}


def _con(**cambios):
    c = copy.deepcopy(EJEMPLO)
    for k, v in cambios.items():
        c[k] = v(c[k])
    return c


def test_ejemplo_valido_y_login_en_minusculas():
    m = E.validar(EJEMPLO)
    assert set(m.personas) == {"teoechavarria", "ana-dev", "luis-qa"}
    assert set(m.equipos) == {"plataforma", "movil"}


def test_persona_en_dos_equipos_con_rol_distinto():
    m = E.validar(EJEMPLO)
    assert E.equipos_de(m, "Ana-Dev") == ["plataforma", "movil"]
    assert (E.rol_en(m, "ana-dev", "plataforma"), E.rol_en(m, "ana-dev", "movil")) == ("dev", "lead")
    assert E.leads(m, "movil") == ["ana-dev"]
    assert E.leads(m, "plataforma") == ["teoechavarria"]
    assert E.leads(m, "nada") == [] and E.equipos_de(m, "nadie") == []


def test_proyectos_de_una_persona():
    m = E.validar(EJEMPLO)
    ps = {"memo-agente": P.Proyecto("memo-agente", "a/b", equipos=("plataforma",)),
          "fime": P.Proyecto("fime", "a/c", equipos=("plataforma", "movil")),
          "memo": P.Proyecto("memo", "a/d")}
    assert E.proyectos_de(m, "luis-qa", ps) == ["fime"]
    assert E.proyectos_de(m, "ana-dev", ps) == ["memo-agente", "fime"]


@pytest.mark.parametrize("cuerpo, texto", [
    (_con(personas=lambda p: p + [{"login": "mal login", "nombre": "X"}]), "login"),
    (_con(personas=lambda p: p + [{"login": "ana-dev", "nombre": "Otra"}]), "Duplicated person"),
    (_con(personas=lambda p: p + [{"login": "sin-nombre", "nombre": ""}]), "name"),
    (_con(equipos=lambda e: e + [{"id": "Malo!", "nombre": "X", "miembros": []}]), "team id"),
    (_con(equipos=lambda e: e + [dict(e[0])]), "Duplicated team"),
    (_con(equipos=lambda e: [{**e[0], "miembros": e[0]["miembros"] + [{"login": "fantasma", "rol": "dev"}]}]), "not in `personas`"),
    (_con(equipos=lambda e: [{**e[0], "miembros": e[0]["miembros"] + [{"login": "ana-dev", "rol": "viewer"}]}]), "more than once"),
    (_con(equipos=lambda e: [{**e[0], "miembros": [{"login": "ana-dev", "rol": "jefe"}]}]), "role"),
    (_con(equipos=lambda e: [{**e[0], "miembros": [{"login": "ana-dev", "rol": "dev"}]}]), "lead"),
    ([], "JSON object"),
])
def test_validacion_rechaza_con_mensaje_claro(cuerpo, texto):
    with pytest.raises(ValueError, match=texto):
        E.validar(cuerpo)


def test_sin_archivo_es_como_hoy(tmp_path):
    m, error = E.leer(tmp_path)
    assert m.vacio and error == ""
    assert E.equipos_de(m, "ana-dev") == []


def test_archivo_invalido_no_rompe_y_explica(tmp_path):
    (tmp_path / "equipos.json").write_text("{no es json")
    m, error = E.leer(tmp_path)
    assert m.vacio and "equipos.json" in error
    (tmp_path / "equipos.json").write_text(json.dumps(_con(equipos=lambda e: [{**e[0], "miembros": []}])))
    m, error = E.leer(tmp_path)
    assert m.vacio and "lead" in error


def test_guardar_ida_y_vuelta_y_equipo_en_uso(tmp_path):
    E.guardar(tmp_path, EJEMPLO)
    assert not (tmp_path / "equipos.json.tmp").exists()
    assert E.cargar_equipos(tmp_path) == E.validar(EJEMPLO)
    with pytest.raises(ValueError, match="fime"):
        E.guardar(tmp_path, _con(equipos=lambda e: e[:1]), {"movil": ["fime"]})
    assert set(E.cargar_equipos(tmp_path).equipos) == {"plataforma", "movil"}


# ------------------------------------------------------------------ dueño (C2): una prueba por fila de la tabla
M = E.validar(EJEMPLO)
FIME = P.Proyecto("fime", "a/c", equipos=("movil",))                    # lead: ana-dev; viewer: luis-qa


def test_dueno_asignado_miembro():
    assert E.dueno(["Ana-Dev"], FIME, M, "TeoEchavarria") == ("ana-dev", "assignee", ["ana-dev"], ["ana-dev"])
    pl = P.Proyecto("x", "a/b", equipos=("plataforma",))
    assert E.dueno(["ana-dev"], pl, M) == ("ana-dev", "assignee", ["ana-dev"], ["ana-dev", "teoechavarria"])


def test_dueno_asignado_viewer_o_sin_equipo_en_el_proyecto():
    assert E.dueno(["luis-qa"], FIME, M) == ("luis-qa", "assignee_fuera", ["luis-qa", "ana-dev"], ["ana-dev"])
    assert E.dueno(["teoechavarria"], FIME, M) == ("teoechavarria", "assignee_fuera", ["teoechavarria", "ana-dev"], ["ana-dev"])


def test_dueno_asignado_desconocido():
    assert E.dueno(["extrano"], FIME, M) == ("extrano", "desconocido", ["extrano", "ana-dev"], ["ana-dev"])


def test_dueno_varios_asignados():
    d = E.dueno(["luis-qa", "teoechavarria", "ana-dev"], FIME, M)
    assert d.owner == "luis-qa" and d.origen == "assignee_fuera"
    assert d.notificar == ["luis-qa", "teoechavarria", "ana-dev"] and d.validadores == ["ana-dev"]


def test_dueno_sin_asignado_con_equipos():
    assert E.dueno([], FIME, M, "TeoEchavarria") == (None, "lead", ["ana-dev"], ["ana-dev"])


def test_dueno_personal_sin_proyecto_o_con_equipo_borrado():
    assert E.dueno([], P.Proyecto("memo", "a/d"), M, "TeoEchavarria") == ("teoechavarria", "personal", [], [])
    assert E.dueno([], None, M, "TeoEchavarria") == ("teoechavarria", "personal", [], [])
    assert E.dueno([], P.Proyecto("x", "a/b", equipos=("borrado",)), M, "u") == ("u", "personal", [], [])


def test_dueno_ignora_logins_invalidos():
    assert E.dueno(["@todos y mas", "ana-dev"], FIME, M).owner == "ana-dev"
