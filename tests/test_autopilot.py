"""Modo autonomo por epica: el estado se deriva de las tareas; apagado por defecto; para ante pregunta, fallo, entrega sin validar y tope."""
import json

import pytest

from agente import autopilot as ap

ON = {"activo": True, "tope_usd": 5.0}


def _pidio(cfg, consumir=True):
    """La corrida encadenada es una marca en /work (el agente no escribe en /ajustes): como lo hace el bucle, se lee y se consume."""
    m = cfg.workdir / "reanudar.json"
    hay = m.is_file()
    if hay and consumir:
        m.unlink()
    return hay


def h(i, estado="fuera", num=None, gasto=0.0, awaiting=None, fallos=0):
    return {"id": i, "estado": estado, "awaiting": awaiting, "fallos": fallos, "gasto": gasto, "num": num or int(i[1:]), "fuera": estado == "fuera"}


def test_apagada_por_defecto_no_hace_nada():
    assert ap.estado_epica([h("t1")], None)["status"] == "idle"
    r = ap.estado_epica([h("t1")], {"activo": False, "tope_usd": 5})
    assert r["status"] == "idle" and not r["libre"] and r["siguiente"] is None


def test_suelta_la_siguiente_tarea_en_orden_de_numero_de_issue_una_a_la_vez():
    hijas = [h("t12"), h("t10"), h("t11")]
    r = ap.estado_epica(hijas, ON)
    assert r["status"] == "running" and r["libre"] and r["siguiente"] == "t10"                    # la de menor numero, no la primera de la lista
    hijas[1]["estado"], hijas[1]["fuera"] = "nueva", False                                          # ya hay una en marcha: no se suelta otra
    r = ap.estado_epica(hijas, ON)
    assert r["status"] == "running" and not r["libre"] and r["siguiente"] is None


def test_cuando_todas_estan_hechas_termina():
    r = ap.estado_epica([h("t1", "hecha"), h("t2", "ya_esta")], ON)
    assert r["status"] == "done" and not r["libre"]
    assert ap.estado_epica([h("t1", "hecha"), h("t2", "hecha", awaiting=None)], ON)["status"] == "done"


@pytest.mark.parametrize("hijas,motivo", [
    ([h("t1", "espera_usuario"), h("t2")], "waiting for your answer"),
    ([h("t1", "necesita_ok"), h("t2")], "waiting for your answer"),
    ([h("t1", "hecha", awaiting="validacion"), h("t2")], "waiting for you to validate"),
    ([h("t1", "nueva", fallos=2), h("t2")], "failed more than once"),
])
def test_se_pausa_ante_pregunta_entrega_sin_validar_o_fallo(hijas, motivo):
    r = ap.estado_epica(hijas, ON, max_fallos=2)
    assert r["status"] == "paused" and motivo in r["reason"] and not r["libre"] and r["siguiente"] is None


def test_el_tope_de_gasto_para_la_epica_aunque_queden_tareas():
    hijas = [h("t1", "hecha", gasto=3.0), h("t2", "hecha", gasto=2.5), h("t3")]
    r = ap.estado_epica(hijas, ON)
    assert r["status"] == "capped" and r["spent"] == 5.5 and not r["libre"] and "Reached the cap" in r["reason"]
    assert ap.estado_epica(hijas, {"activo": True, "tope_usd": 10})["libre"] is True                   # subir el tope la reanuda
    assert ap.estado_epica([h("t1", "hecha", gasto=4.99), h("t2")], ON)["libre"] is True               # por debajo del tope sigue


def test_numero_de_issue_ordena_y_lo_que_no_tiene_va_al_final():
    assert ap.numero("https://github.com/u/r/issues/12") == 12 and ap.numero("https://github.com/u/r/pull/3") == 3
    assert ap.numero("") > 10 ** 6 and ap.numero(None) > 10 ** 6


def test_guardar_y_cargar_con_validacion_del_tope(tmp_path):
    assert ap.cargar(tmp_path) == {}
    assert ap.guardar(tmp_path, "I_epica", True, 5, "memo-agente") == {"activo": True, "tope_usd": 5.0, "proyecto": "memo-agente"}
    ap.guardar(tmp_path, "I_otra", False, 12.5)
    assert ap.cargar(tmp_path)["I_epica"]["activo"] is True and ap.cargar(tmp_path)["I_otra"]["tope_usd"] == 12.5
    for malo in (0, -1, 101, "mucho", None):
        with pytest.raises(ValueError, match="cap"):
            ap.guardar(tmp_path, "I_epica", True, malo)
    assert ap.cargar(tmp_path)["I_epica"]["tope_usd"] == 5.0                                              # un valor malo no pisa el bueno
    (tmp_path / ap.ARCHIVO).write_text("no es json")
    assert ap.cargar(tmp_path) == {}                                                                       # archivo roto: apagado, no revienta
    (tmp_path / ap.ARCHIVO).write_text(json.dumps({"I_x": {"activo": True, "tope_usd": 9999}, "I_y": "raro"}))
    assert ap.cargar(tmp_path) == {"I_x": {"activo": True, "tope_usd": 100.0, "proyecto": ""}}            # el tope se acota al maximo


# ------------------------------------------------------------------ encadenar corridas
def _cfg(tmp_path):
    from agente.config import Config
    (tmp_path / "w").mkdir()
    return Config(memo_url="", workdir=tmp_path / "w", ajustes_dir=tmp_path / "aj")


def test_si_queda_trabajo_pide_otra_corrida_y_cuenta_la_tanda(tmp_path):
    from agente import corrida, declaracion

    class Api:
        def autopilot_pendiente(self):
            return True
    cfg = _cfg(tmp_path)
    corrida._encadenar(cfg, Api())
    assert _pidio(cfg)                                                                             # deja la marca: el bucle lanza la siguiente corrida
    assert json.loads((cfg.workdir / "autopilot-cadena.json").read_text()) == {"n": 1}
    corrida._encadenar(cfg, Api())
    assert _pidio(cfg) and json.loads((cfg.workdir / "autopilot-cadena.json").read_text()) == {"n": 2}


def test_no_encadena_si_no_queda_nada_y_reinicia_la_tanda(tmp_path):
    from agente import corrida, declaracion

    class Hay:
        def autopilot_pendiente(self):
            return True

    class NoHay:
        def autopilot_pendiente(self):
            return False
    cfg = _cfg(tmp_path)
    corrida._encadenar(cfg, Hay())
    corrida._encadenar(cfg, NoHay())
    assert _pidio(cfg) and not (cfg.workdir / "autopilot-cadena.json").exists()
    corrida._encadenar(cfg, object())                                                             # una fuente sin autopilot (Google, Memo): nada
    assert not _pidio(cfg)


def test_el_maximo_de_corridas_seguidas_corta_la_tanda(tmp_path):
    from agente import corrida, declaracion

    class Api:
        def autopilot_pendiente(self):
            return True
    cfg = _cfg(tmp_path)
    (cfg.workdir / "autopilot-cadena.json").write_text(json.dumps({"n": ap.MAX_ENCADENADAS}))
    corrida._encadenar(cfg, Api())
    assert not _pidio(cfg) and not (cfg.workdir / "autopilot-cadena.json").exists()          # se detiene hasta la proxima corrida normal


def test_corrida_anota_el_gasto_de_cada_tarea_y_encadena_al_terminar_bien(tmp_path, monkeypatch):
    from agente import corrida, declaracion
    from agente.config import Config, Politica
    from falsos import ApiFalsa

    class Api(ApiFalsa):
        anotado, quedan = [], True

        def anotar_gasto(self, tid, usd):
            self.anotado.append((tid, usd))

        def autopilot_pendiente(self):
            return self.quedan
    (tmp_path / "p").mkdir()
    (tmp_path / "p" / "sistema.md").write_text("S")
    cfg = Config(memo_url="x", workdir=tmp_path / "w", prompts_dir=tmp_path / "p", ajustes_dir=tmp_path / "aj")
    monkeypatch.setattr(corrida, "_trabajar", lambda cfg, api, pol, sistema, t, cid, usd_max: {"tokens": 10, "cache": 0, "usd": 0.42, "error": None})
    api = Api(tareas=[{"id": "T1", "titulo": "[x] hola", "notas": "", "estado": "nueva", "hilo": [], "accion": None}])
    r = corrida.correr(cfg, api, Politica(herramientas=("Read",), servidores_mcp={}), "programada")
    assert api.anotado == [("T1", 0.42)] and r["estado"] == "ok" and _pidio(cfg)
    api.quedan = False
    monkeypatch.setattr(corrida, "_trabajar", lambda *a, **k: {"tokens": 0, "cache": 0, "usd": 0, "error": "boom"})
    corrida.correr(cfg, api, Politica(herramientas=("Read",), servidores_mcp={}), "programada")
    assert not _pidio(cfg)                                                                          # con un error en la corrida no encadena


# ------------------------------------------------------------------ el bucle completo con un agente falso (sin gastar)
from test_fuentes_tablero import _epica_con_hijas, _tid, cfg_de, gh, ProyectoFalso  # noqa: E402,F401 - fixtures y ayudas del tablero simulado


def _correr_hasta_que_pare(tmp_path, gh, usd_por_tarea, entregadas, maximo=10):
    """Corre como lo hace el agente: una corrida, y mientras pida otra (corrida encadenada) otra mas."""
    import dataclasses
    from agente import corrida, declaracion
    from agente.config import Politica
    p, f = gh
    (tmp_path / "p").mkdir(exist_ok=True)
    (tmp_path / "p" / "sistema.md").write_text("S")
    f.cfg = dataclasses.replace(f.cfg, prompts_dir=tmp_path / "p")
    f.al_validar = lambda t: entregadas.append(("validada", t["titulo"]))

    def trabajar(cfg, api, pol, sistema, t, cid, usd_max):
        entregadas.append(("entregada", t["titulo"]))
        api.resultado(t["id"], {"estado": "hecha", "mensaje": "Listo", "avance": True, "prs": ["https://github.com/u/fime/pull/9"], "auto_validar": True})
        return {"tokens": 1, "cache": 0, "usd": usd_por_tarea, "error": None}
    import agente.corrida as c
    original = c._trabajar
    c._trabajar = trabajar
    try:
        corridas = 0
        for _ in range(maximo):
            corrida.correr(f.cfg, f, Politica(herramientas=("Read",), servidores_mcp={}), "programada")
            corridas += 1
            if not _pidio(f.cfg):                                                            # no pidio otra: la tanda termino
                break
    finally:
        c._trabajar = original
    return corridas


def test_el_agente_recorre_la_epica_en_orden_valida_cada_entrega_y_termina(tmp_path, gh):
    p, f = gh
    epica, hijas = _epica_con_hijas(p, f, n=3, tope=5.0)
    entregadas = []
    corridas = _correr_hasta_que_pare(tmp_path, gh, 0.5, entregadas)
    assert [x for x in entregadas if x[0] == "entregada"] == [("entregada", f"[fime] Tarea {k}") for k in (1, 2, 3)]               # en orden, de una en una
    assert [x[1] for x in entregadas if x[0] == "validada"] == [f"[fime] Tarea {k}" for k in (1, 2, 3)]
    assert all(p.items[h]["estado"] == "Done" for h in hijas) and corridas == 1 and p.items[epica]["estado"] == "Backlog"   # la epica misma no se toca
    assert not (f.cfg.workdir / "autopilot-cadena.json").exists()                                                             # tanda terminada: sin contador colgado


def test_con_un_ticket_a_la_vez_la_epica_va_una_tarea_por_corrida(tmp_path, gh):
    p, f = gh
    _, hijas = _epica_con_hijas(p, f, n=3, tope=5.0)
    (f.cfg.ajustes_dir / "agente-config.json").write_text(json.dumps({"tickets_a_la_vez": 1}))
    assert _correr_hasta_que_pare(tmp_path, gh, 0.5, []) == 3 and all(p.items[h]["estado"] == "Done" for h in hijas)


def test_el_agente_se_detiene_al_llegar_al_tope_de_la_epica_y_lo_deja_dicho(tmp_path, gh):
    p, f = gh
    epica, hijas = _epica_con_hijas(p, f, n=4, tope=5.0)
    entregadas = []
    _correr_hasta_que_pare(tmp_path, gh, 3.0, entregadas)                                                                      # US$3 por tarea, tope US$5
    assert [x[1] for x in entregadas if x[0] == "entregada"] == ["[fime] Tarea 1", "[fime] Tarea 2"]                           # la 2 lo pasa (US$6): no empieza la 3
    assert [p.items[h]["estado"] for h in hijas] == ["Done", "Done", "Backlog", "Backlog"]
    f.pendientes()                                                                                                             # la siguiente lectura deja el aviso en la epica
    assert sum("Autopilot paused" in c["body"] for c in p.items[epica]["content"]["comments"]["nodes"]) == 1
