"""Puente con la app movil: lista cerrada de ordenes, foto sin datos de mas y ninguna orden dos veces."""
import json
import threading
from pathlib import Path

import httpx
import pytest

from agente import ajustes, puente

CONFIG = Path(__file__).resolve().parents[1] / "config"


class Memo:
    """El relevo de Vercel, en memoria."""

    def __init__(self):
        self.turnos, self.ordenes, self.caido = [], [], False

    def __call__(self, req):
        if self.caido:
            raise httpx.ConnectError("x")
        assert req.url.path == "/api/movil/puente/turno"
        self.turnos.append(json.loads(req.content))
        o, self.ordenes = self.ordenes, []
        return httpx.Response(200, json={"orders": o, "active": True, "has_snapshot": True})


@pytest.fixture
def armado(tmp_path):
    (tmp_path / "work").mkdir()
    s = ajustes.servir(0, tmp_path, {"VOLUMES_DIR": str(tmp_path / "vol"), "WORKDIR": str(tmp_path / "work")}, CONFIG)
    threading.Thread(target=s.serve_forever, daemon=True).start()
    memo = Memo()
    aj = httpx.Client(base_url=f"http://127.0.0.1:{s.server_address[1]}", headers={"X-Requested-With": "memo-agente"}, timeout=5)
    p = puente.Puente(aj, httpx.Client(base_url="https://memo.test", transport=httpx.MockTransport(memo)), tmp_path / "work")
    yield p, memo, tmp_path
    s.shutdown()


@pytest.mark.parametrize("o", [
    {"kind": "merge", "project": "p", "ticket": "t"}, {"kind": "run_job", "job": "../connections"}, {"kind": "run_job", "job": "a\n"}, {"kind": "run_job"},
    {"kind": "reply", "project": "p", "ticket": "t", "action": "close"}, {"kind": "reply", "project": "p", "ticket": "t/merge", "action": "answer"},
    {"kind": "reply", "project": "p", "ticket": "t", "action": "answer", "text": "x" * 1501}, {"kind": "thread", "project": "P", "ticket": "t"}, {}])
def test_lista_cerrada(o):
    with pytest.raises(puente.Rechazada):
        puente.llamada(o)


def test_foto_real_y_solo_si_cambia(armado):
    p, memo, d = armado
    (d / "work" / "jobs-estado.json").write_text(json.dumps({"jobs": {"memo_agent": {"runs": [
        {"id": "r1", "inicio": "2026-01-01T00:00:00+00:00", "estado": "Succeeded", "usd": 0.5, "eventos": [{"t": "x", "texto": "hola"}]}]}}}))
    p.turno()
    foto = memo.turnos[0]["snapshot"]
    assert {"agent", "budget", "projects", "jobs", "runs"} <= set(foto)
    assert foto["runs"][0]["id"] == "r1" and foto["runs"][0]["events"][0]["text"] == "hola"
    assert "spec" not in json.dumps(foto["jobs"])
    p.foto_en = 0.0
    p.turno()
    assert memo.turnos[1]["snapshot"] is None


def test_orden_una_vez_y_resultado_sobrevive_a_un_corte(armado):
    p, memo, _ = armado
    o = {"id": "orden-0001", "kind": "run_job", "job": "memo_agent"}
    memo.ordenes = [o, o]
    assert p.turno() == 0 and len(p.resultados) == 1 and p.resultados[0]["ok"], p.resultados
    memo.caido = True
    with pytest.raises(httpx.HTTPError):
        p.turno()
    assert len(p.resultados) == 1
    memo.caido = False
    p.turno()
    assert memo.turnos[-1]["results"][0]["id"] == "orden-0001" and p.resultados == []


def test_orden_rechazada_devuelve_el_motivo(armado):
    p, memo, _ = armado
    memo.ordenes = [{"id": "orden-0002", "kind": "run_job", "job": "no_existe"}, {"id": "orden-0003", "kind": "borrar"}]
    p.turno()
    assert [r["ok"] for r in p.resultados] == [False, False] and "does not exist" in p.resultados[0]["error"]
