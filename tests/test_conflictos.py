"""Merge conflicts de un PR ya entregado: el agente los detecta al sincronizar y los resuelve en la MISMA rama (conflictos.py + flujo._fusionar_base)."""
import json
import subprocess

from agente import conflictos, entrega, flujo
from agente.ejecutor import Salida
from agente.esquemas import ESQUEMA_SUBTAREA
from test_fuentes_tablero import gh  # noqa: F401 - fixture del tablero simulado
from test_multirepo import mundo, sh, tarea  # noqa: F401 - mundo de git real
from falsos import ApiFalsa
from agente import corrida
from test_multirepo import POL

PR = "https://github.com/u/fime/pull/9"


# ------------------------------------------------------------------ deteccion (en la sincronizacion)
def _entregado_abierto(p, f, titulo="[fime] Hecha", pr=PR):
    """Un ticket entregado (PR abierto) que aun no se cierra ni se mergea."""
    i = p.item(titulo, estado="Ready")
    f.sincronizar()
    tid = next(k for k, v in f.almacen.tareas().items() if v["titulo"] == titulo)
    f.resultado(tid, {"estado": "hecha", "mensaje": "Listo", "avance": True, "prs": [pr], "hilo_resumen": "notas internas", "hilo_titular": "Titular"})
    f.sincronizar()
    return i, tid


def _info(monkeypatch, **kw):
    datos = {"state": "open", "base": "dev", "head": "claude/gh-1", "sha": "abc", "conflicts": True, **kw}
    monkeypatch.setattr(entrega, "info_pr", lambda url, tk, c=None: datos)
    monkeypatch.setattr(flujo, "_token", lambda cfg, p: "tk")
    return datos


def test_un_pr_entregado_con_conflicto_vuelve_a_la_cola_como_iteracion_en_su_rama(gh, monkeypatch):
    p, f = gh
    i, tid = _entregado_abierto(p, f)
    _info(monkeypatch)
    assert f.vigilar_conflictos() == [tid]
    t = f.almacen.get(tid)
    assert t["estado"] == "respondida" and t["feedback_n"] == 1 and t["conflicto"] == {"pr": PR, "base": "dev", "rama": "claude/gh-1", "sha": "abc"}
    assert p.items[i]["estado"] == "Ready"                                                  # la tarjeta y el agente coinciden
    com = p.items[i]["content"]["comments"]["nodes"][-1]["body"]
    assert "<!-- memo-agente -->" in com and "Merge conflicts detected" in com and "`dev`" in com   # lo dice el agente: no cuenta como feedback tuyo
    assert (f.cfg.workdir / "reanudar.json").is_file()                                          # el bucle pide una corrida solo
    (pend,) = f.pendientes()
    assert pend["conflicto"]["base"] == "dev" and pend["prs"] == [PR] and pend["iteracion"] == 1
    f.vigilar_conflictos()
    assert f.almacen.get(tid)["feedback_n"] == 1                                                # ya esta en cola: no se duplica
    f.resultado(tid, {"estado": "hecha", "mensaje": "resuelto", "avance": True, "prs": [PR]})
    t = f.almacen.get(tid)
    assert t["conflicto"] is None and t["entrega"]["resumen"] == "notas internas" and t["entrega"]["titular"] == "Titular"        # la descripcion de la entrega se conserva


def test_un_pr_limpio_o_de_una_rama_ajena_o_ya_fusionado_no_se_toca(gh, monkeypatch):
    p, f = gh
    i, tid = _entregado_abierto(p, f)
    _info(monkeypatch, conflicts=False)
    assert f.vigilar_conflictos() == [] and f.almacen.get(tid)["estado"] == "hecha"
    _info(monkeypatch, head="feature/mia")                                                      # el agente solo empuja a claude/*
    assert f.vigilar_conflictos() == [] and f.almacen.get(tid)["estado"] == "hecha"
    _info(monkeypatch, state="merged", conflicts=False)
    assert f.vigilar_conflictos() == [] and f.almacen.get(tid)["prs_terminal"] is True          # ya no se vigila mas


def test_tras_los_intentos_se_avisa_una_vez_y_se_deja_de_gastar(gh, monkeypatch):
    p, f = gh
    i, tid = _entregado_abierto(p, f)
    _info(monkeypatch)
    f.almacen.poner(tid, conflicto_intentos=conflictos.MAX_INTENTOS)
    assert f.vigilar_conflictos() == [] and f.vigilar_conflictos() == []
    avisos = [c for c in p.items[i]["content"]["comments"]["nodes"] if "keeps conflicting" in c["body"]]
    assert len(avisos) == 1 and f.almacen.get(tid)["estado"] == "hecha"


def test_un_pr_limpio_un_buen_rato_da_los_intentos_de_nuevo(gh, monkeypatch):
    p, f = gh
    i, tid = _entregado_abierto(p, f)
    f.almacen.poner(tid, conflicto_intentos=2, conflicto_en="2020-01-01T00:00:00", conflicto_agotado=True)
    _info(monkeypatch, conflicts=False)
    f.vigilar_conflictos()
    t = f.almacen.get(tid)
    assert t["conflicto_intentos"] == 0 and t["conflicto_agotado"] is False


def test_un_ticket_cerrado_o_sin_pr_no_se_vigila(gh, monkeypatch):
    p, f = gh
    i, tid = _entregado_abierto(p, f)
    _info(monkeypatch)
    f.almacen.poner(tid, cerrado=True)
    assert f.vigilar_conflictos() == []


# ------------------------------------------------------------------ resolucion (flujo con git real)
def _remoto_con_conflicto(mundo, mismo_archivo=True):
    r = mundo["remotos"]["u/fime"]
    sh(["checkout", "-b", "claude/t9"], r)
    (r / "README.md").write_text("app\nlinea de la funcion\n")
    sh(["commit", "-am", "funcion"], r)
    sh(["checkout", "main"], r)
    if mismo_archivo:
        (r / "README.md").write_text("app\nlinea de la base\n")
        sh(["commit", "-am", "cambio en la base"], r)
    else:
        (r / "OTRO.md").write_text("otro\n")
        sh(["add", "."], r)
        sh(["commit", "-m", "otro archivo en la base"], r)
    return r


def _leer(r, ref):
    return subprocess.run(["git", "show", ref], cwd=r, capture_output=True, text=True, check=True).stdout


def _tarea_conflicto(**kw):
    return tarea("[fime] #s Cambiar categorias", estado="respondida", iteracion=1, prs=["https://github.com/u/fime/pull/5"],
                 conflicto={"pr": "https://github.com/u/fime/pull/5", "base": "main", "rama": "claude/t9", "sha": ""}, **kw)


def _correr(mundo, monkeypatch, t, agente, estado_pr="draft"):
    monkeypatch.setattr(entrega, "info_pr", lambda url, tk, c=None: {"state": estado_pr, "base": "main", "head": "claude/t9", "sha": "", "conflicts": True})
    monkeypatch.setattr(flujo, "agente", agente)
    api = ApiFalsa(tareas=[t])
    corrida.correr(mundo["cfg"], api, POL, "programada")
    return api


def test_el_conflicto_se_resuelve_en_la_misma_rama_y_no_toca_la_base(mundo, monkeypatch):
    r = _remoto_con_conflicto(mundo)
    base_antes = _leer(r, "main:README.md")
    vistos = []

    def resolutor(cfg, pol, prompt, *, esquema, sistema, cwd, usd_max, timeout, env=None, mcp=None, herramientas=True, modo="preparar", skills_texto="", dirs=()):
        vistos.append({"esquema": esquema, "prompt": prompt, "cwd": str(cwd)})
        (cwd / "README.md").write_text("app\nlinea de la base\nlinea de la funcion\n")                  # conserva las dos intenciones
        return Salida(datos={"estado": "hecha", "resumen": "ok"}, usd=0.05)

    api = _correr(mundo, monkeypatch, _tarea_conflicto(), resolutor)
    (_, res), = api.resultados
    assert res["estado"] == "hecha" and res["prs"] == ["https://github.com/u/fime/pull/5"]             # el MISMO PR, no uno nuevo
    assert "Resolved the merge conflicts with `main`" in res["mensaje"] and "README.md" in res["mensaje"]
    assert len(vistos) == 1 and vistos[0]["esquema"] is ESQUEMA_SUBTAREA and "README.md" in vistos[0]["prompt"] and "Keep the intent of the feature AND" in vistos[0]["prompt"]
    assert vistos[0]["cwd"].endswith("/repo")
    arreglado = _leer(r, "claude/t9:README.md")
    assert "<<<<<<<" not in arreglado and "linea de la base" in arreglado and "linea de la funcion" in arreglado     # empujado a la rama del PR
    assert _leer(r, "main:README.md") == base_antes                                                       # nunca a la base
    assert len(mundo["prs"]) == 1 and not mundo["cuerpos"]                                      # sin enlazar PR ni reescribir descripciones


def test_sin_conflicto_real_la_fusion_se_hace_sin_agente(mundo, monkeypatch):
    r = _remoto_con_conflicto(mundo, mismo_archivo=False)
    llamadas = []
    api = _correr(mundo, monkeypatch, _tarea_conflicto(), lambda *a, **k: llamadas.append(1))
    (_, res), = api.resultados
    assert res["estado"] == "hecha" and "no conflicting changes" in res["mensaje"] and llamadas == []     # git lo une solo: no se gasta
    assert "otro" in _leer(r, "claude/t9:OTRO.md")


def test_si_no_se_puede_resolver_se_dice_que_archivos_y_la_rama_queda_intacta(mundo, monkeypatch):
    r = _remoto_con_conflicto(mundo)
    antes = _leer(r, "claude/t9:README.md")

    def no_puede(cfg, pol, prompt, *, esquema, sistema, cwd, usd_max, timeout, env=None, mcp=None, herramientas=True, modo="preparar", skills_texto="", dirs=()):
        return Salida(datos={"estado": "bloqueada", "resumen": "no se"}, usd=0.02)

    api = _correr(mundo, monkeypatch, _tarea_conflicto(), no_puede)
    (_, res), = api.resultados
    assert res["estado"] == "espera_usuario" and "README.md" in res["mensaje"] and "which side should win" in res["mensaje"]
    assert _leer(r, "claude/t9:README.md") == antes


def test_si_el_pr_ya_se_fusiono_no_hay_nada_que_resolver_ni_se_gasta(mundo, monkeypatch):
    _remoto_con_conflicto(mundo)
    llamadas = []
    api = _correr(mundo, monkeypatch, _tarea_conflicto(), lambda *a, **k: llamadas.append(1), estado_pr="merged")
    (_, res), = api.resultados
    assert res["estado"] == "hecha" and "no longer open" in res["mensaje"] and llamadas == []


def test_la_iteracion_encuentra_el_pr_abierto_aunque_las_marcas_se_hayan_borrado(tmp_path, monkeypatch):
    from agente.config import Config
    from agente.proyectos import Proyecto
    cfg = Config(memo_url="", workdir=tmp_path / "w", ajustes_dir=tmp_path / "aj", config_dir=tmp_path / "c")
    v = Proyecto(id="fime", repo="u/fime")
    monkeypatch.setattr(entrega, "info_pr", lambda url, tk, c=None: {"state": "open", "base": "dev", "head": "claude/gh-abc", "sha": "", "conflicts": False})
    t = {"id": "gh-ABC", "iteracion": 1, "prs": ["https://github.com/u/fime/pull/9"]}                       # sin `entregado-*.json`: se borran al entregar
    r = flujo.iteracion_de(cfg, t, v, "tk")
    assert r["rama"] == "claude/gh-abc" and r["desde"] == "origin/claude/gh-abc"                           # antes: siempre rama nueva `-v2`
