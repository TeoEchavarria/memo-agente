"""El limite del plan de Claude (cupo de 5 h / semanal) no es un fallo de la tarea: el agente se detiene, lo dice y retoma solo al reiniciarse."""
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

from agente import ejecutor, programador
from agente.fuentes import local
from agente.fuentes.local import Local, limite_plan, marcar_limite_plan


def _utc():
    return datetime.now(timezone.utc).replace(tzinfo=None)


def test_detecta_el_mensaje_real_y_la_hora_de_reinicio_en_utc():
    ahora = datetime(2026, 12, 15, 4, 0, 0)
    assert ejecutor.detectar_limite_plan("claude termino con success: You've hit your 5-hour limit · resets 7:50am (UTC)", ahora=ahora) == "2026-12-15T07:52:00"
    assert ejecutor.detectar_limite_plan("You've hit your 5-hour limit · resets 3:00am (UTC)", ahora=ahora) == "2026-12-16T03:02:00"     # ya paso hoy: es manana
    assert ejecutor.detectar_limite_plan("Claude AI usage limit reached|1734300000", ahora=ahora) == "2024-12-15T22:00:00"
    assert ejecutor.detectar_limite_plan("5-hour limit reached ∙ resets 3pm", ahora=ahora).endswith(":02:00")
    assert ejecutor.detectar_limite_plan("claude termino con error_max_budget_usd", ahora=ahora) is None
    assert ejecutor.detectar_limite_plan("no pude abrir el repo", ahora=ahora) is None


def test_hasta_sin_hora_entendible_reintenta_en_media_hora():
    ahora = datetime(2026, 12, 15, 4, 0, 0)
    assert ejecutor.detectar_limite_plan("You've hit your usage limit", ahora=ahora) == "2026-12-15T04:30:00"


def test_la_marca_frena_al_agente_y_se_libera_sola(tmp_path):
    w, a = tmp_path / "work", tmp_path / "ajustes"
    w.mkdir(); a.mkdir()
    marcar_limite_plan(w, (_utc() + timedelta(hours=2)).isoformat(timespec="seconds"), "limit")
    c = Local(w, a).config()
    assert not c["permitido"] and "plan" in c["motivo"] and c["plan"]["hasta"].endswith("+00:00") and c["reanuda"] == c["plan"]["hasta"]
    marcar_limite_plan(w, (_utc() - timedelta(minutes=1)).isoformat(timespec="seconds"), "viejo")       # ya paso: no frena
    assert limite_plan(w) is None and Local(w, a).config()["permitido"]


def test_reanuda_sola_cuando_se_libera_el_tope(tmp_path):
    w, a = tmp_path / "work", tmp_path / "ajustes"
    w.mkdir(); a.mkdir()

    class Cfg:
        workdir, ajustes_dir = w, a

    class Api:
        permitido = False
        def config(self):
            return {"permitido": self.permitido}

    api = Api()
    assert programador.reanudar_si_libre(Cfg, api) is False                                  # no hay nada en cola
    (w / "reanudar.json").write_text(json.dumps({"motivo": "limite del plan"}))
    assert programador.reanudar_si_libre(Cfg, api) is False and (w / "reanudar.json").exists()      # sigue frenado: espera
    api.permitido = True
    assert programador.reanudar_si_libre(Cfg, api) is True                                   # se libero: hay que correr
    assert not (w / "reanudar.json").exists() and programador.reanudar_si_libre(Cfg, api) is False   # y solo una vez


def test_no_escribe_en_ajustes_que_en_el_agente_es_de_solo_lectura(tmp_path):
    from agente.corrida import _marcar_reanudar
    w = tmp_path / "work"
    w.mkdir()

    class Cfg:
        workdir = w

    _marcar_reanudar(Cfg, "autopilot")
    assert json.loads((w / "reanudar.json").read_text())["motivo"] == "autopilot"


def test_marca_de_limite_del_plan_se_ve_como_etiqueta_propia(tmp_path):
    from agente.ajustes import _marcar_detenidas
    w, a = tmp_path / "work", tmp_path / "ajustes"
    w.mkdir(); a.mkdir()
    marcar_limite_plan(w, (_utc() + timedelta(hours=1)).isoformat(timespec="seconds"), "limit")
    out = [{"state": "working", "store_state": "nueva", "native": "Ready"}, {"state": "working", "store_state": "respondida", "native": "Needs info"}, {"state": "done", "store_state": "hecha", "native": "Done"}]
    _marcar_detenidas(a, {"WORKDIR": str(w)}, out)
    assert [r.get("stopped", {}).get("kind") for r in out] == ["plan", "plan", None] and out[0]["stopped"]["label"] == "Paused · plan limit"
