from datetime import date

from agente.avance import SIN_ITERACION, activos

HOY = date(2026, 12, 15)
ACTUAL = {"titulo": "Sprint 5", "inicio": "2026-12-10", "dias": 14}
SIGUIENTE = {"titulo": "Sprint 6", "inicio": "2026-12-24", "dias": 14}


def fila(i, clave="en_curso", **kw):
    return {"id": i, "titulo": f"T {i}", "clave": clave, **kw}


def items(grupos):
    return {i["id"]: i for g in grupos for i in g["items"]}


def test_porcentajes_0_parcial_y_100_con_owners_unicos():
    fs = [fila("e1"), fila("a", "listo", padre="e1", owner="ana"), fila("b", "hecho", padre="e1", owner="ana"),
          fila("c", "en_curso", padre="e1", owner="luis"), fila("d", "hecho", padre="e1"),
          fila("e0"), fila("x", "listo", padre="e0"),
          fila("e2", hijos=14, hijos_hechos=14)]
    r = items(activos(fs, HOY))
    assert (r["e1"]["done"], r["e1"]["total"], r["e1"]["progress"]) == (2, 4, 0.5)
    assert r["e1"]["owners"] == ["ana", "luis"] and r["e1"]["kind"] == "epic"
    assert r["e0"]["progress"] == 0 and r["e2"]["progress"] == 1
    assert "a" not in r                                        # los hijos van dentro de su epica


def test_ticket_sin_hijos_sin_porcentaje_y_sin_dueno():
    r = items(activos([fila("t", "revision", estado_tablero="In review")], HOY))
    assert r["t"]["kind"] == "ticket" and "progress" not in r["t"] and r["t"]["owners"] == [] and r["t"]["owner"] is None


def test_inactivos_fuera_y_epica_activa_por_un_hijo():
    fs = [fila("h", "hecho"), fila("e", "hecho"), fila("k", "listo", padre="e")]
    assert set(items(activos(fs, HOY))) == {"e"}


def test_reparto_por_iteracion_actual_siguiente_y_sin_iteracion():
    fs = [fila("n"), fila("s", iteracion=SIGUIENTE), fila("a", iteracion=ACTUAL)]
    g = activos(fs, HOY)
    assert [x["iteration"] for x in g] == ["Sprint 5", "Sprint 6", SIN_ITERACION] and g[0]["current"]


def test_tablero_sin_iteracion():
    g = activos([fila("a"), fila("b", "pregunta")], HOY)
    assert len(g) == 1 and g[0]["iteration"] == SIN_ITERACION and len(g[0]["items"]) == 2
