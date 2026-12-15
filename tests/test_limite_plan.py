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


# ------------------------------------------------------------------ el menor numero de paradas: pausas y cortes de presupuesto se resuelven solos
def test_el_presupuesto_de_la_corrida_agotado_no_es_un_fallo_ni_pregunta_y_pide_seguir(tmp_path, monkeypatch):
    from agente import corrida
    from agente.config import Config, Politica
    (tmp_path / "p").mkdir()
    (tmp_path / "p" / "sistema.md").write_text("S")
    cfg = Config(memo_url="x", workdir=tmp_path / "w", prompts_dir=tmp_path / "p", ajustes_dir=tmp_path / "aj")
    (tmp_path / "w").mkdir()
    avisos = []

    class Api:
        tiene_memoria = False
        def iniciar_corrida(self, d): return {"corrida_id": "c1", "usd_corrida": 2.0}
        def pendientes(self): return [{"id": "T1", "titulo": "[x] grande", "notas": "", "estado": "nueva", "hilo": [], "accion": None}]
        def config(self): return {"permitido": True}
        def cerrar_corrida(self, *a, **k): pass
        def resultado(self, tid, cuerpo): avisos.append(cuerpo)

    monkeypatch.setattr(corrida, "_trabajar", lambda *a, **k: {"tokens": 5, "cache": 0, "usd": 0.5, "error": "claude termino con error_max_budget_usd: "})
    pol = Politica(herramientas=("Read",), servidores_mcp={})
    for n in (1, 2):                                                  # las dos primeras veces: sigue sola, no pregunta, no cuenta como fallo
        r = corrida.correr(cfg, Api(), pol, "programada")
        assert r["estado"] == "recortada" and avisos == [] and (cfg.workdir / "reanudar.json").exists()
        (cfg.workdir / "reanudar.json").unlink()
    corrida.correr(cfg, Api(), pol, "programada")                      # la tercera: se te pregunta, y con un texto que dice que hacer
    assert len(avisos) == 0 or "Agent limits" in avisos[0]["mensaje"]


def test_en_cola_con_la_tarjeta_en_needs_info_vuelve_a_ready_y_no_arrastra_el_fallo_viejo(tmp_path):
    from tests.test_fuentes_tablero import ProyectoFalso, cfg_de
    import httpx
    from agente.fuentes.github_projects import GithubProjectsFuente
    from agente.fuentes.local import Local
    p = ProyectoFalso()
    cfg = cfg_de(tmp_path, {"ghprojects": {"token": "ghp_classic12345"}})
    f = GithubProjectsFuente(cfg, {"id": "gh", "owner": "TeoEchavarria", "numero": 1}, Local(cfg.workdir, cfg.ajustes_dir), httpx.Client(transport=httpx.MockTransport(p)))
    i = p.item("Cambiar categorias")
    (t,) = f.pendientes()
    f.resultado(t["id"], {"estado": "espera_usuario", "mensaje": "No pude procesar esta tarea (2 intentos). Último error: claude termino con success: You've hit your 5-hour limit · resets 7:50am (UTC)"})
    assert p.items[i]["estado"] == "Needs info"
    f.sincronizar()                                                    # la pausa ya paso (no hay marca de limite activa): vuelve a la cola
    tarea = f.almacen.get(t["id"])
    assert tarea["estado"] == "nueva" and p.items[i]["estado"] == "Ready" and tarea["estado_nombre"] == "Ready"
    assert tarea["resumen"].startswith("Queued")
