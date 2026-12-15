"""E3: quien tiene cada ticket (claimed_by / assigned_to / mine) y el panel Agents con dos instancias (mac y pc-auxiliar)."""
from pathlib import Path

from agente import ajustes


def _t(id_, **kw):
    return {"id": id_, "title": "T" + id_, "project": "memo", **ajustes._quien(kw, "mac")}


def test_quien_dos_instancias():
    corriendo = ajustes._quien({"compartido": True, "reclamado_por": "pc-auxiliar", "latido": "2026-12-15T10:00:00Z"}, "mac")
    assert corriendo["claimed_by"] == "pc-auxiliar" and corriendo["mine"] is False
    ajeno = ajustes._quien({"compartido": True, "motivo": "no_asignado", "de": "pc-auxiliar"}, "mac")
    assert ajeno == {"shared": True, "claimed_by": None, "heartbeat": None, "assigned_to": "pc-auxiliar", "mine": False}
    mio = ajustes._quien({"compartido": True}, "mac")
    assert mio["mine"] is True and mio["assigned_to"] == "mac"
    assert ajustes._quien({}, "mac")["shared"] is False


def test_panel_agents(monkeypatch):
    tareas = [_t("1", compartido=True, reclamado_por="pc-auxiliar", latido="2026-12-15T10:00:00Z", motivo="no_asignado", de="pc-auxiliar"),
              _t("2", compartido=True, motivo="no_asignado", de="pc-auxiliar"),
              _t("3", compartido=True)]
    monkeypatch.setattr(ajustes, "actividad", lambda *a, **k: {"agent_id": "mac", "tasks": tareas,
                                                               "runs": [{"usd": 0.5, "projects": ["memo"]}]})
    r = ajustes.agentes(Path("."), {}, Path("."), "memo")
    assert [a["id"] for a in r["agents"]] == ["mac", "pc-auxiliar"]
    mac, pc = r["agents"]
    assert mac["usd"] == 0.5 and mac["assigned"] == 1 and mac["current"] is None
    assert pc["heartbeat"] == "2026-12-15T10:00:00Z" and pc["current"]["id"] == "1" and pc["assigned"] == 2 and pc["usd"] is None
