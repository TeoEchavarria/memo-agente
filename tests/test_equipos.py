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


# ------------------------------------------------------------------ C3: ámbito (docs/propuestas/equipos-alcance.md)
PS = {"memo-agente": P.Proyecto("memo-agente", "a/b", equipos=("plataforma",)),
      "fime": P.Proyecto("fime", "a/c", equipos=("plataforma", "movil")),
      "memo": P.Proyecto("memo", "a/d")}
ANA = "ana-dev"


def _vis(scope, login=ANA, m=M):
    return [pid for pid, p in PS.items() if E.en_ambito(scope, login, p, None, m)]


def test_yo_del_archivo_o_owner_de_la_fuente():
    assert E.yo(E.validar({**EJEMPLO, "yo": "Ana-Dev"}), "TeoEchavarria") == ANA
    assert E.yo(M, "TeoEchavarria") == "teoechavarria"
    assert E.yo(E.Modelo(), None) == ""
    with pytest.raises(ValueError, match="yo"):
        E.validar({**EJEMPLO, "yo": "mal login"})
    assert E.a_dict(E.validar({**EJEMPLO, "yo": "ana-dev"}))["yo"] == ANA and "yo" not in E.a_dict(M)


def test_ambitos_de_persona_en_dos_equipos():
    assert E.ambitos(ANA, M) == [{"id": "mine", "label": "My work"},
                                 {"id": "plataforma", "label": "Plataforma", "role": "dev"},
                                 {"id": "movil", "label": "App móvil", "role": "lead"},
                                 {"id": "all", "label": "All teams"}]
    assert [a["id"] for a in E.ambitos("nadie", M)] == ["mine", "all"]
    assert E.ambito_valido("movil", M) and E.ambito_valido("mine", M) and not E.ambito_valido("otro", M)


def test_proyectos_por_ambito_y_proyecto_en_dos_equipos():
    assert _vis("mine") == ["memo-agente", "fime", "memo"]           # sus equipos + personales
    assert _vis("mine", "luis-qa") == ["fime", "memo"]
    assert _vis("plataforma") == ["memo-agente", "fime"]
    assert _vis("movil") == ["fime"]                                 # fime sale en los dos equipos
    assert _vis("all") == list(PS)                                   # y una sola vez en all


@pytest.mark.parametrize("scope, proyecto, owner, entra", [
    ("mine", "fime", ANA, True),                 # asignada a mí
    ("mine", "fime", "teoechavarria", False),    # de otro
    ("mine", "fime", None, True),                # sin dueño donde soy lead (movil)
    ("mine", "memo-agente", None, False),        # sin dueño donde solo soy dev
    ("mine", None, ANA, True),                   # sin proyecto pero mía
    ("mine", None, None, False),
    ("plataforma", "memo-agente", "teoechavarria", True),
    ("movil", "memo-agente", ANA, False),
    ("movil", None, ANA, False),                 # sin proyecto: solo all (y mine)
    ("all", None, None, True),
])
def test_tareas_por_ambito(scope, proyecto, owner, entra):
    assert E.en_ambito(scope, ANA, PS.get(proyecto), {"owner": owner}, M) is entra


def test_sin_equipos_todo_entra():
    vacio = E.Modelo()
    assert E.ambitos("teo", vacio) == [{"id": "all", "label": "All teams"}]
    assert _vis("mine", "teo", vacio) == list(PS)
    assert E.en_ambito("mine", "teo", None, {"owner": "otro"}, vacio)


class _Fuente:
    id, tipo, etiqueta = "gh", "github_projects", "GitHub"

    def tareas(self, sincronizar):
        return {"items": [{"id": "1", "titulo": "[fime] de Ana", "owner": ANA, "owner_origen": "assignee"},
                          {"id": "2", "titulo": "[fime] sin asignar", "owner": None, "owner_origen": "lead"},
                          {"id": "3", "titulo": "[memo-agente] de Teo", "owner": "teoechavarria", "owner_origen": "assignee"},
                          {"id": "4", "titulo": "sin proyecto", "owner": None}]}


@pytest.mark.parametrize("scope, ids, runs", [("mine", ["1", "2"], ["r1", "r2"]), ("movil", ["1", "2"], ["r1"]),
                                              ("plataforma", ["1", "2", "3"], ["r1", "r2"]), ("all", ["1", "2", "3", "4"], ["r1", "r2", "r3"]),
                                              (None, ["1", "2", "3", "4"], ["r1", "r2", "r3"])])
def test_actividad_filtra_por_ambito(tmp_path, monkeypatch, scope, ids, runs):
    from types import SimpleNamespace

    from agente import ajustes, fuentes
    (tmp_path / "equipos.json").write_text(json.dumps({**EJEMPLO, "yo": ANA}), encoding="utf-8")
    (tmp_path / "jobs-estado.json").write_text(json.dumps({"jobs": {"memo_agent": {"runs": [
        {"id": "r1", "recursos": {"proyectos": ["fime"]}}, {"id": "r2", "recursos": {"proyectos": ["memo-agente"]}},
        {"id": "r3", "recursos": {}}]}}}), encoding="utf-8")
    monkeypatch.setattr(fuentes, "cargar", lambda cfg: SimpleNamespace(lista=[_Fuente()]))
    monkeypatch.setattr(P, "cargar_proyectos", lambda *a, **k: PS)
    a = ajustes.actividad(tmp_path, {"WORKDIR": str(tmp_path)}, tmp_path, scope=scope)
    assert [t["id"] for t in a["tasks"]] == ids and a["total_tasks"] == 4
    assert [r["id"] for r in a["runs"]] == runs
    with pytest.raises(ValueError, match="Unknown scope"):
        ajustes.actividad(tmp_path, {"WORKDIR": str(tmp_path)}, tmp_path, scope="nada")


def test_actividad_responsable_por_evento(tmp_path, monkeypatch):
    """D1: tarea asignada, sin asignar y run sin ticket (owner null)."""
    from types import SimpleNamespace

    from agente import ajustes, fuentes
    (tmp_path / "equipos.json").write_text(json.dumps({**EJEMPLO, "yo": ANA}), encoding="utf-8")
    (tmp_path / "jobs-estado.json").write_text(json.dumps({"jobs": {"memo_agent": {"runs": [
        {"id": "r1", "eventos": [{"texto": "Agent working in fime"}, {"texto": "PR", "tarea": "1"}]},
        {"id": "r2", "eventos": [{"texto": "Agent working in fime"}]},
        {"id": "r3", "eventos": [{"texto": "x", "tarea": "2"}]}]}}}), encoding="utf-8")
    monkeypatch.setattr(fuentes, "cargar", lambda cfg: SimpleNamespace(lista=[_Fuente()]))
    monkeypatch.setattr(P, "cargar_proyectos", lambda *a, **k: PS)
    a = ajustes.actividad(tmp_path, {"WORKDIR": str(tmp_path)}, tmp_path, scope="all")
    t = {x["id"]: x for x in a["tasks"]}
    assert (t["1"]["owner"], t["1"]["owner_source"]) == (ANA, "assignee") and t["1"]["owner_name"]
    assert (t["2"]["owner"], t["2"]["owner_name"], t["2"]["owner_source"]) == (None, None, "lead")
    r = {x["id"]: x for x in a["runs"]}
    assert (r["r1"]["owner"], r["r1"]["owner_name"]) == (ANA, t["1"]["owner_name"])
    assert r["r2"]["owner"] is None and r["r2"]["owner_name"] is None
    assert r["r3"]["owner"] is None


def test_hilo_guarda_owner_en_la_cabecera(tmp_path):
    from agente.hilos import UNIVERSAL, Hilos
    h = Hilos(tmp_path)
    h.abrir("fime", "t1", "Ana-Dev")
    h.anadir("fime", "t1", "usuario", "hola")
    h.abrir("fime", "t1", "otro")                                    # no pisa la cabecera
    h.anadir("fime", UNIVERSAL, "x", "cierre", "cierre")
    assert [m["texto"] for m in h.leer("fime", "t1")] == ["hola"]
    assert {x["id"]: x["owner"] for x in h.listar("fime")} == {"t1": ANA, UNIVERSAL: None}
