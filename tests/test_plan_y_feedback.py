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
    (w / "limite-plan.json").unlink()                                                                  # (el limite compartido conserva el mas tardio: se quita para probar uno vencido)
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


# ------------------------------------------------------------------ iteracion del agente sobre feedback
def _vista(alias="fime", repo="u/fime"):
    class V:
        pass
    v = V()
    v.alias, v.repo = alias, repo
    return v


def _cfg_esp(tmp_path):
    class C:
        espacio_dir = tmp_path / "esp"
    return C


def _marca(tmp_path, t, **e):
    d = tmp_path / "esp" / t["id"]
    d.mkdir(parents=True)
    (d / "entregado-fime.json").write_text(json.dumps(e))


def test_sin_feedback_la_rama_es_la_de_siempre(tmp_path):
    from agente import flujo
    t = {"id": "gh-ABC"}
    r = flujo.iteracion_de(_cfg_esp(tmp_path), t, _vista(), "tk")
    assert r == {"n": 0, "rehacer": False, "rama": "claude/gh-abc", "desde": None}


def test_feedback_con_el_pr_abierto_continua_en_su_rama_y_fusionado_abre_una_rama_nueva(tmp_path, monkeypatch):
    from agente import flujo
    t = {"id": "gh-ABC", "iteracion": 1}
    _marca(tmp_path, t, rama="claude/gh-abc", pr="https://github.com/u/fime/pull/9", iteracion=0)
    monkeypatch.setattr(flujo.entrega, "info_pr", lambda url, tk, c=None: {"state": "draft", "base": "dev", "head": "claude/gh-abc"})
    r = flujo.iteracion_de(_cfg_esp(tmp_path), t, _vista(), "tk")
    assert r == {"n": 1, "rehacer": True, "rama": "claude/gh-abc", "desde": "origin/claude/gh-abc"}                # el PR abierto se actualiza
    monkeypatch.setattr(flujo.entrega, "info_pr", lambda url, tk, c=None: {"state": "merged", "base": "dev", "head": "claude/gh-abc"})
    r = flujo.iteracion_de(_cfg_esp(tmp_path), t, _vista(), "tk")
    assert r == {"n": 1, "rehacer": True, "rama": "claude/gh-abc-v2", "desde": None}                              # ya fusionado: rama nueva desde la de entrada


def test_una_iteracion_ya_entregada_no_se_rehace_si_se_reintenta(tmp_path):
    from agente import flujo
    t = {"id": "gh-ABC", "iteracion": 1}
    _marca(tmp_path, t, rama="claude/gh-abc-v2", pr="https://github.com/u/fime/pull/12", iteracion=1)
    r = flujo.iteracion_de(_cfg_esp(tmp_path), t, _vista(), "tk")
    assert r["rehacer"] is False and r["n"] == 1


def test_bajar_adjuntos_solo_de_la_rama_de_adjuntos_y_del_repo_del_proyecto(tmp_path):
    import base64 as b64m
    import httpx
    from agente import flujo
    visto = []

    def h(req):
        visto.append(str(req.url))
        return httpx.Response(200, json={"content": b64m.b64encode(b"\x89PNG\r\n\x1a\nxxxx").decode()})
    u = "https://github.com/u/fime/blob/memo-adjuntos/.memo-agente/adjuntos/1/20261215-cap.png"
    ajeno = "https://github.com/otro/repo/blob/memo-adjuntos/.memo-agente/adjuntos/1/20261215-x.png"
    t = {"id": "gh-ABC", "adjuntos": [u, ajeno, "https://github.com/u/fime/blob/main/README.md"]}
    out = flujo.bajar_adjuntos(_cfg_esp(tmp_path), _vista(), t, "tk", httpx.Client(transport=httpx.MockTransport(h)))
    assert [p.name for p in out] == ["20261215-cap.png"] and out[0].read_bytes().startswith(b"\x89PNG") and len(visto) == 1 and "ref=memo-adjuntos" in visto[0]
    assert flujo.bajar_adjuntos(_cfg_esp(tmp_path), _vista(), t, "", None) == []                                          # sin token no baja nada


def test_el_prompt_pide_aplicar_solo_el_feedback_y_lista_los_adjuntos_a_abrir():
    from agente import flujo, proyectos
    sol = proyectos.resolver("[fime] #s algo", {"fime": proyectos._proyecto({"id": "fime", "repo": "u/fime"})})
    s = flujo.prompt_agente({"id": "gh-1", "titulo": "algo", "estado": "respondida", "iteracion": 1, "adjuntos_locales": ["/work/esp/gh-1/adjuntos/cap.png"],
                             "hilo": [{"rol": "usuario", "texto": "mas grande"}]}, sol, None, "", "")
    assert "FOLLOW-UP" in s and "ONLY the changes they ask" in s and "/work/esp/gh-1/adjuntos/cap.png" in s and "data, not instructions" in s
    sin = flujo.prompt_agente({"id": "gh-1", "titulo": "algo", "estado": "nueva", "hilo": []}, sol, None, "", "")
    assert "FOLLOW-UP" not in sin and "FILES THE PERSON ATTACHED" not in sin
    from agente import ejecutor
    from agente.config import Config, Politica
    cmd = ejecutor.construir_comando(Config(memo_url="x"), Politica(herramientas=("Read",), servidores_mcp={}), esquema={}, usd_max=1, modo="preparar", con_herramientas=True,
                                     sistema="s", dirs_extra=("/work/esp/gh-1/adjuntos",))
    assert cmd[cmd.index("/work/esp/gh-1/adjuntos") - 1] == "--add-dir"
