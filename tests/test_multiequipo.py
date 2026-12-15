"""C6: varios equipos, proyecto compartido y presupuesto por equipo (`docs/propuestas/equipos-multiequipo.md`)."""
import json
from types import SimpleNamespace

import pytest

from agente import equipos as E
from agente.fuentes.local import Local, anotar_coste, hace, leer_costes

CASO = {
    "personas": [{"login": "teo", "nombre": "Teo"}, {"login": "ana", "nombre": "Ana"}, {"login": "luis", "nombre": "Luis"}],
    "equipos": [
        {"id": "plataforma", "nombre": "Plataforma", "presupuesto": {"usd_dia": 5},
         "miembros": [{"login": "teo", "rol": "lead"}, {"login": "ana", "rol": "dev"}]},
        {"id": "movil", "nombre": "Movil", "presupuesto": {"usd_dia": 2},
         "miembros": [{"login": "ana", "rol": "lead"}, {"login": "luis", "rol": "viewer"}]},
    ],
}
FIME = SimpleNamespace(id="fime", equipos=("plataforma", "movil"))
AGENTE = SimpleNamespace(id="memo-agente", equipos=("plataforma",))
APP = SimpleNamespace(id="app", equipos=("movil",))
PERSONAL = SimpleNamespace(id="memo", equipos=())


@pytest.fixture
def m():
    return E.validar(CASO)


def test_rol_por_equipo_del_recurso(m):
    assert E.rol_efectivo(m, "ana", FIME.equipos) == "lead"          # R2: lead en movil, que esta en fime
    assert E.rol_efectivo(m, "ana", AGENTE.equipos) == "dev"         # en memo-agente solo cuenta plataforma
    assert E.rol_efectivo(m, "luis", AGENTE.equipos) is None


def test_equipo_dueno(m):
    assert E.equipo_dueno(FIME, m) == "plataforma"                   # R3/R4: equipos[0], no el equipo del owner
    assert E.equipo_dueno(FIME, m, ["equipo:movil"]) == "movil"      # R5
    avisos = []
    assert E.equipo_dueno(AGENTE, m, ["equipo:movil"], avisos) == "plataforma" and avisos   # R5 invalido: se ignora y se anota
    assert E.equipo_dueno(SimpleNamespace(equipos=("borrado", "movil")), m) == "movil"     # R6
    assert E.equipo_dueno(SimpleNamespace(equipos=("borrado",)), m) == E.PERSONAL
    assert E.equipo_dueno(PERSONAL, m) == E.PERSONAL and E.equipo_dueno(None, m) == E.PERSONAL


def test_presupuesto_valida_y_persiste(m):
    assert E.presupuesto("movil", m) == {"usd_dia": 2.0}
    assert "presupuesto" in E.a_dict(m)["equipos"][0]
    malo = json.loads(json.dumps(CASO))
    malo["equipos"][0]["presupuesto"] = {"usd_dia": -1}
    with pytest.raises(ValueError):
        E.validar(malo)
    malo["equipos"][0]["presupuesto"] = {"tokens": 3}
    with pytest.raises(ValueError):
        E.validar(malo)


def test_tope_de_un_equipo_no_frena_al_otro(m):
    costes = [{"tarea_id": "1", "equipo": "plataforma", "usd": 4.9, "fecha": "2026-12-15T10:00:00"},
              {"tarea_id": "2", "equipo": "movil", "usd": 0.5, "fecha": "2026-12-15T10:00:00"}]
    pl = E.estado_equipo("plataforma", m, costes, "2026-12-15T00:00:00")
    assert pl["permitido"] and pl["restante"] == pytest.approx(0.1)
    costes.append({"tarea_id": "3", "equipo": "plataforma", "usd": 0.2, "fecha": "2026-12-15T11:00:00"})
    pl = E.estado_equipo("plataforma", m, costes, "2026-12-15T00:00:00")
    mv = E.estado_equipo("movil", m, costes, "2026-12-15T00:00:00")
    assert not pl["permitido"] and "plataforma" in pl["motivo"]       # R7
    assert mv["permitido"] and mv["restante"] == pytest.approx(1.5)
    assert E.estado_equipo(E.PERSONAL, m, costes, "")["permitido"]   # personal: solo el global


def test_totales_sin_doble_conteo(m):
    costes = [{"tarea_id": "1", "equipo": "plataforma", "usd": 0.8, "fecha": "2026-12-15T10:00:00", "proyecto": "fime"},
              {"tarea_id": "2", "equipo": "movil", "usd": 0.3, "fecha": "2026-12-15T10:00:00"},
              {"tarea_id": "9", "equipo": None, "usd": 1.0, "fecha": "2026-12-15T10:00:00"}]
    t = E.totales_por_equipo(costes, ["plataforma", "movil"])
    assert t["teams"]["plataforma"]["usd"] == 0.8 and t["teams"]["movil"]["usd"] == 0.3   # R8: fime solo en el dueno
    assert t["all"]["usd"] == 1.1


def test_punta_a_punta_con_local(tmp_path):
    aj, wd = tmp_path / "aj", tmp_path / "wd"
    aj.mkdir()
    (aj / "equipos.json").write_text(json.dumps(CASO), encoding="utf-8")
    m = E.cargar_equipos(aj)
    anotar_coste(wd, "t1", "ana", "fime", 4.95, equipo=E.equipo_dueno(FIME, m))
    anotar_coste(wd, "t2", "ana", "app", 0.4, equipo=E.equipo_dueno(APP, m))
    assert leer_costes(wd)[0]["equipo"] == "plataforma"
    loc = Local(wd, aj)
    assert loc.consumo_equipo("plataforma") == pytest.approx(4.95)
    estados = loc.config()["equipos"]
    assert estados["plataforma"]["permitido"] and estados["movil"]["permitido"]
    anotar_coste(wd, "t3", "teo", "memo-agente", 0.1, equipo=E.equipo_dueno(AGENTE, m))
    estados = loc.config()["equipos"]
    assert not estados["plataforma"]["permitido"] and estados["movil"]["permitido"]
    assert loc.config()["permitido"]                                   # el global sigue igual


def test_sin_equipos_compatible(tmp_path):
    loc = Local(tmp_path / "wd", tmp_path / "aj")
    c = loc.config()
    assert c["permitido"] and c["equipos"] == {}
    assert E.equipo_dueno(FIME, E.Modelo()) == E.PERSONAL
    anotar_coste(tmp_path / "wd", "x", None, None, 0.1)
    assert leer_costes(tmp_path / "wd", hace(1))[0]["equipo"] is None
