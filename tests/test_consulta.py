import pytest

from agente import consulta

FUENTES = {
    "agent.job_runs": lambda: [{"run_id": "a", "status": "Succeeded", "tokens": 10, "cost_usd": 0.5, "meta": {"x": 1}},
                               {"run_id": "b", "status": "Failed", "tokens": 30, "cost_usd": 1.5, "meta": None}],
    "memo.tareas": lambda: [{"id": 1, "titulo": "x"}],
}


def q(sql, fuentes=FUENTES):
    return consulta.consultar(sql, fuentes)


def test_select_con_catalogo_y_agregados():
    r = q("SELECT status, SUM(tokens) AS t FROM memo_agente.agent.job_runs GROUP BY status ORDER BY t DESC;")
    assert r["columns"] == ["status", "t"] and r["rows"] == [["Failed", 30], ["Succeeded", 10]] and r["tables"] == ["agent.job_runs"]
    assert q("select * from agent.job_runs where run_id='a'")["rows"][0][4] == '{"x": 1}'      # lo anidado queda como JSON
    assert q("WITH x AS (SELECT * FROM agent.job_runs) SELECT count(*) FROM x")["rows"] == [[2]]


@pytest.mark.parametrize("sql", [
    "DROP TABLE agent__job_runs", "DELETE FROM agent.job_runs", "INSERT INTO agent.job_runs VALUES (1)",
    "UPDATE agent.job_runs SET tokens=0", "PRAGMA table_info(agent__job_runs)", "ATTACH DATABASE '/tmp/x' AS y",
    "SELECT 1; DROP TABLE agent__job_runs", "SELECT * FROM agent.job_runs; SELECT 2", "", "   ;",
])
def test_rechaza_todo_lo_que_no_sea_una_lectura(sql):
    with pytest.raises(consulta.ConsultaError):
        q(sql)


def test_sin_tabla_conocida_o_con_funciones_peligrosas():
    with pytest.raises(consulta.ConsultaError, match="Query one of"):
        q("SELECT 1")
    with pytest.raises(consulta.ConsultaError):
        q("SELECT load_extension('x') FROM agent.job_runs")
    with pytest.raises(consulta.ConsultaError, match="no such column"):
        q("SELECT nada FROM agent.job_runs")


def test_solo_carga_las_tablas_mencionadas():
    llamadas = []
    fuentes = {t: (lambda t=t: llamadas.append(t) or [{"a": 1}]) for t in consulta.TABLAS}
    q("SELECT * FROM memo.tareas", fuentes)
    assert llamadas == ["memo.tareas"]


def test_limites(monkeypatch):
    grande = {"agent.job_runs": lambda: [{"n": i} for i in range(1500)]}
    r = q("SELECT * FROM agent.job_runs", grande)
    assert len(r["rows"]) == 1000 and r["truncated"] is True
    monkeypatch.setattr(consulta, "MAX_SEGUNDOS", 0.2)
    with pytest.raises(consulta.ConsultaError, match="longer than"):
        q("WITH RECURSIVE c(x) AS (SELECT 1 UNION ALL SELECT x+1 FROM c) SELECT count(*) FROM c, agent.job_runs", grande)
