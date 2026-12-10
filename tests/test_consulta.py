import pytest

from agente import consulta

FUENTES = {
    "memo_agente.demo.runs": lambda: [{"run_id": "a", "status": "Succeeded", "tokens": 10, "cost_usd": 0.5, "meta": {"x": 1}},
                               {"run_id": "b", "status": "Failed", "tokens": 30, "cost_usd": 1.5, "meta": None}],
    "memo_agente.demo.tareas": lambda: [{"id": 1, "titulo": "x"}],
}


def q(sql, fuentes=FUENTES):
    return consulta.consultar(sql, fuentes)


def test_select_con_catalogo_y_agregados():
    r = q("SELECT status, SUM(tokens) AS t FROM memo_agente.demo.runs GROUP BY status ORDER BY t DESC;")
    assert r["columns"] == ["status", "t"] and r["rows"] == [["Failed", 30], ["Succeeded", 10]] and r["tables"] == ["memo_agente.demo.runs"]
    assert q("select * from memo_agente.demo.runs where run_id='a'")["rows"][0][4] == '{"x": 1}'      # lo anidado queda como JSON
    assert q("WITH x AS (SELECT * FROM memo_agente.demo.runs) SELECT count(*) FROM x")["rows"] == [[2]]


@pytest.mark.parametrize("sql", [
    "DROP TABLE memo_agente__demo__runs", "DELETE FROM memo_agente.demo.runs", "INSERT INTO memo_agente.demo.runs VALUES (1)",
    "UPDATE memo_agente.demo.runs SET tokens=0", "PRAGMA table_info(memo_agente__demo__runs)", "ATTACH DATABASE '/tmp/x' AS y",
    "SELECT 1; DROP TABLE memo_agente__demo__runs", "SELECT * FROM memo_agente.demo.runs; SELECT 2", "", "   ;",
])
def test_rechaza_todo_lo_que_no_sea_una_lectura(sql):
    with pytest.raises(consulta.ConsultaError):
        q(sql)


def test_sin_tabla_conocida_o_con_funciones_peligrosas():
    with pytest.raises(consulta.ConsultaError, match="full name"):
        q("SELECT 1")
    with pytest.raises(consulta.ConsultaError):
        q("SELECT load_extension('x') FROM memo_agente.demo.runs")
    with pytest.raises(consulta.ConsultaError, match="no such column"):
        q("SELECT nada FROM memo_agente.demo.runs")


def test_solo_carga_las_tablas_mencionadas():
    llamadas = []
    fuentes = {t: (lambda t=t: llamadas.append(t) or [{"a": 1}]) for t in ("c.s.uno", "c.s.dos", "d.s.dos")}
    q("SELECT * FROM c.s.uno", fuentes)
    assert llamadas == ["c.s.uno"]
    q("SELECT * FROM s.uno", fuentes)                                   # dos partes si no es ambiguo
    with pytest.raises(consulta.ConsultaError):
        q("SELECT * FROM s.dos", fuentes)                              # ambiguo entre c.s.dos y d.s.dos


def test_limites(monkeypatch):
    grande = {"memo_agente.demo.runs": lambda: [{"n": i} for i in range(1500)]}
    r = q("SELECT * FROM memo_agente.demo.runs", grande)
    assert len(r["rows"]) == 1000 and r["truncated"] is True
    monkeypatch.setattr(consulta, "MAX_SEGUNDOS", 0.2)
    with pytest.raises(consulta.ConsultaError, match="longer than"):
        q("WITH RECURSIVE c(x) AS (SELECT 1 UNION ALL SELECT x+1 FROM c) SELECT count(*) FROM c, memo_agente.demo.runs", grande)
