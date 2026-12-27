"""La cola: dos tickets a la vez con presupuesto apartado, y el orden `Depends on #12`. Todo con un agente simulado (sin red ni tokens)."""
import dataclasses
import json
import shutil
import threading
import time
from pathlib import Path

import pytest

from agente import ajustes, corrida, dependencias, entrega, flujo, limite_plan, repos
from agente.config import Config, Politica
from test_fuentes_tablero import ProyectoFalso, gh  # noqa: F401 - el tablero simulado

POL = Politica(herramientas=("Read",), servidores_mcp={})


class Api:
    """Una fuente en memoria: `llega` son tickets que entran al tablero cuando ya hay uno en marcha."""
    tiene_memoria = False

    def __init__(self, tareas, juntos=2, usd=2.0, llega=()):
        self.tareas, self.juntos, self.usd, self.llega = list(tareas), juntos, usd, list(llega)
        self.lecturas, self.cerradas, self.resultados = 0, [], []

    def pendientes(self):
        self.lecturas += 1
        if self.lecturas > 1:
            self.tareas += self.llega
            self.llega = []
        return list(self.tareas)

    def config(self): return {"permitido": True}
    def iniciar_corrida(self, d): return {"corrida_id": "c1", "usd_corrida": self.usd, "tickets_a_la_vez": self.juntos}
    def cerrar_corrida(self, cid, **d): self.cerradas.append(d)
    def resultado(self, tid, cuerpo): self.resultados.append((tid, cuerpo))


@pytest.fixture
def cfg(tmp_path):
    for d in ("p", "aj", "w", "c"):
        (tmp_path / d).mkdir()
    (tmp_path / "p" / "sistema.md").write_text("S")
    shutil.copy(Path(__file__).parents[1] / "config" / "tallas.yml", tmp_path / "c")
    (tmp_path / "aj" / "proyectos.json").write_text(json.dumps({"proyectos": [{"id": "app", "repos": [{"repo": "u/app"}], "talla": "xs"}]}))
    return Config(memo_url="", workdir=tmp_path / "w", prompts_dir=tmp_path / "p", ajustes_dir=tmp_path / "aj", config_dir=tmp_path / "c")


def t(i, titulo=None):
    return {"id": i, "titulo": titulo or f"[app] {i}", "notas": "", "estado": "nueva", "hilo": [], "accion": None}


class Agente:
    """Hace de `_trabajar`: apunta quien estuvo con quien y con que tope."""

    def __init__(self, segundos=0.15, usd=0.1, **por_id):
        self.segundos, self.usd, self.por_id = segundos, usd, por_id
        self.activos, self.maximo, self.juntos, self.topes, self.orden, self.cerrojo = set(), 0, set(), {}, [], threading.Lock()

    def __call__(self, cfg, api, pol, sistema, tarea, cid, usd_max):
        i = tarea["id"]
        with self.cerrojo:
            self.activos.add(i)
            self.orden.append(i)
            self.topes[i] = usd_max
            self.maximo = max(self.maximo, len(self.activos))
            self.juntos |= {frozenset((i, x)) for x in self.activos if x != i}
        propio = self.por_id.get(i, {})
        time.sleep(propio.get("segundos", self.segundos))
        with self.cerrojo:
            self.activos.discard(i)
        if "hacer" in propio:
            propio["hacer"](cfg, tarea)
        return {"tokens": 10, "cache": 0, "usd": propio.get("usd", self.usd), "error": propio.get("error")}


def correr(cfg, api, agente, monkeypatch):
    monkeypatch.setattr(corrida, "_trabajar", agente)
    return corrida.correr(cfg, api, POL, "manual")


# ------------------------------------------------------------------ a la vez
def test_dos_tickets_van_juntos_nunca_tres_y_cada_uno_una_vez(cfg, monkeypatch):
    a, api = Agente(), Api([t(i) for i in "ABCD"])
    r = correr(cfg, api, a, monkeypatch)
    assert a.maximo == 2 and sorted(a.orden) == list("ABCD") and sorted(r["tareas"]) == [f"[app] {i}" for i in "ABCD"]
    assert r["estado"] == "ok" and r["tokens"] == 40 and api.cerradas[0]["usd"] == pytest.approx(0.4)


def test_con_uno_a_la_vez_es_como_siempre(cfg, monkeypatch):
    a, api = Agente(segundos=0.02), Api([t(i) for i in "ABC"], juntos=1, llega=[t("D")])
    correr(cfg, api, a, monkeypatch)
    assert a.maximo == 1 and a.orden == ["A", "B", "C"] and api.lecturas == 1        # la lista se lee una vez
    assert a.topes == {"A": 2.0, "B": pytest.approx(1.9), "C": pytest.approx(1.8)}    # todo lo que queda, sin apartar


def test_un_ticket_que_entra_a_mitad_ocupa_el_lugar_libre_sin_esperar_a_que_acabe_el_otro(cfg, monkeypatch):
    monkeypatch.setattr(corrida, "RELEER_SEGUNDOS", 0.05)
    a = Agente(A={"segundos": 0.6})
    correr(cfg, Api([t("A")], llega=[t("B")]), a, monkeypatch)
    assert frozenset("AB") in a.juntos


def test_las_tareas_sin_proyecto_van_de_una_en_una_porque_comparten_carpeta(cfg, monkeypatch):
    a = Agente()
    correr(cfg, Api([t("A", "comprar pan #xs"), t("B", "llamar #xs"), t("C")], usd=5), a, monkeypatch)
    assert frozenset("AB") not in a.juntos and frozenset("AC") in a.juntos and len(a.orden) == 3


# ------------------------------------------------------------------ presupuesto
def test_cada_ticket_aparta_lo_de_su_talla_y_juntos_no_pasan_el_tope(cfg, monkeypatch):
    a = Agente()
    correr(cfg, Api([t("A", "[app] #s a"), t("B", "[app] #s b")], usd=2.0), a, monkeypatch)
    assert a.maximo == 2 and a.topes == {"A": 1.0, "B": 1.0}


def test_si_no_cabe_entero_espera_a_que_acabe_el_otro_en_vez_de_empezar_a_medias(cfg, monkeypatch):
    a = Agente(usd=0.4)
    r = correr(cfg, Api([t("A", "[app] #m a"), t("B", "[app] #m b")], usd=2.0), a, monkeypatch)
    assert a.maximo == 1 and a.topes == {"A": 2.0, "B": pytest.approx(1.6)} and r["estado"] == "ok"


def test_subir_la_talla_solo_toma_lo_que_nadie_tiene_apartado():
    p = corrida._Presupuesto(2.0)
    p.apartar("A", 0.5)
    p.apartar("B", 1.0)
    assert p.ampliar("A", 3.0) == pytest.approx(1.0) and p.libre() == pytest.approx(0)
    p.cerrar("B", 0.2)
    assert p.ampliar("A", 3.0) == pytest.approx(1.8) and p.ampliar("A", 0.1) == pytest.approx(1.8)      # nunca baja


# ------------------------------------------------------------------ cortes a mitad
def test_el_limite_del_plan_no_deja_empezar_mas_y_no_cuenta_como_fallo(cfg, monkeypatch):
    from datetime import datetime, timedelta, timezone
    hacer = lambda c, tarea: limite_plan.marcar_limite_plan(c.workdir, datetime.now(timezone.utc) + timedelta(hours=1))        # noqa: E731
    a = Agente(A={"segundos": 0.05, "hacer": hacer, "error": f"{limite_plan.ETIQUETA} until x"}, B={"segundos": 0.3})
    r = correr(cfg, Api([t(i) for i in "ABCD"]), a, monkeypatch)
    assert sorted(a.orden) == ["A", "B"] and r["estado"] == "recortada" and (cfg.workdir / "reanudar.json").exists()
    assert json.loads(cfg.estado_path.read_text())["fallos"] == {}


def test_si_uno_revienta_el_otro_termina_y_su_gasto_se_anota(cfg, monkeypatch):
    def boom(c, tarea): raise RuntimeError("boom")
    a, api = Agente(A={"segundos": 0.02, "hacer": boom}, B={"usd": 0.3}), Api([t(i) for i in "ABC"])
    r = correr(cfg, api, a, monkeypatch)
    assert r["estado"] == "error" and "boom" in r["errores"][0] and r["tareas"] == ["[app] B"] and "C" not in a.orden
    assert api.cerradas[0]["usd"] == pytest.approx(0.3)


def test_la_fuente_se_llama_de_a_una_vez(cfg, monkeypatch):
    dentro, choques = [], []

    class Lenta(Api):
        def latido(self, i): pass
        def iniciar(self, i, c): return {"ok": True}
        def soltar(self, i):
            dentro.append(i)
            choques.append(len(dentro))
            time.sleep(0.05)
            dentro.remove(i)
    correr(cfg, Lenta([t(i) for i in "ABCD"]), Agente(segundos=0.01), monkeypatch)
    assert max(choques) == 1


def test_el_mismo_clon_espera_su_turno_y_otro_no(tmp_path):
    from types import SimpleNamespace as N
    a, b = N(carpeta="a", id="a"), N(carpeta="b", id="b")
    assert repos.cerrojo_de(tmp_path, a) is repos.cerrojo_de(tmp_path, a) and repos.cerrojo_de(tmp_path, a) is not repos.cerrojo_de(tmp_path, b)


# ------------------------------------------------------------------ el orden
def test_la_linea_depends_on():
    u = "https://github.com/U/App/issues/20"
    assert dependencias.refs("Texto\n\nDepends on #12, #13 and other/lib#4\n", u) == ["u/app#12", "u/app#13", "other/lib#4"]
    assert dependencias.refs("- depends on: https://github.com/u/app/issues/7", u) == ["u/app#7"]
    assert dependencias.refs("It all depends on #12 being nice. Depends on the weather. #9", u) == []          # solo una linea que empieza asi
    assert dependencias.refs("Depends on #20", u) == [] and dependencias.refs(None, u) == []                   # nunca de si mismo
    assert dependencias.linea(["u/app#12", "u/lib#3"], "U/App") == "Depends on #12, u/lib#3"


@pytest.fixture
def orden(gh, monkeypatch):  # noqa: F811
    p, f = gh
    estados = {}
    monkeypatch.setattr(entrega, "info_pr", lambda url, tk, c=None: {"state": estados.get(url, "open"), "base": "dev", "head": "claude/x", "sha": "", "conflicts": False})
    monkeypatch.setattr(flujo, "_token", lambda cfg, p: "tk")
    a = p.item("Primero")
    b = p.item("Segundo", cuerpo="Hazlo.\n\nDepends on #1")
    return p, f, estados, f._tid(a), f._tid(b), a, b


PR = "https://github.com/u/fime/pull/9"


def test_el_que_depende_espera_a_que_el_otro_termine_y_se_fusione_su_pr(orden):
    p, f, estados, ta, tb, a, b = orden
    assert [x["id"] for x in f.pendientes()] == [ta]
    assert f.almacen.get(tb)["espera"] == {"por": ["#1"], "motivo": "#1 is not finished yet.", "problema": False}
    f.resultado(ta, {"estado": "hecha", "mensaje": "ok", "prs": [PR]})
    assert f.pendientes() == [] and "Merge its pull request #9" in f.almacen.get(tb)["espera"]["motivo"]
    estados[PR] = "merged"
    f.sincronizar()
    assert f.vigilar_dependencias() == [tb] and (f.cfg.workdir / "reanudar.json").exists()               # se fusiono: pide una corrida sola
    assert [x["id"] for x in f.pendientes()] == [tb] and f._fila(f.almacen.get(tb))["espera"] is None


@pytest.mark.parametrize("como, dice", [("pr_cerrado", "closed without merging"), ("pregunta", "waiting for your answer"), ("fallo", "failed"), ("descartado", "not planned")])
def test_si_el_primero_no_sale_adelante_el_segundo_espera_y_dice_por_que(orden, como, dice):
    p, f, estados, ta, tb, a, b = orden
    f.pendientes()
    if como == "pr_cerrado":
        f.resultado(ta, {"estado": "hecha", "mensaje": "ok", "prs": [PR]})
        estados[PR] = "closed"
    elif como == "descartado":
        p.items[a]["content"].update(state="CLOSED", stateReason="NOT_PLANNED")
        p.items[a]["estado"] = "Done"
    else:
        f.resultado(ta, {"estado": "espera_usuario", "mensaje": "No pude procesar esta tarea (2 intentos)." if como == "fallo" else "¿Cual?"})
    assert [x["id"] for x in f.pendientes()] == []
    e = f.almacen.get(tb)["espera"]
    assert dice in e["motivo"] and e["problema"] is True


def test_si_lo_termino_una_persona_basta_con_la_tarjeta_en_done(orden):
    p, f, estados, ta, tb, a, b = orden
    p.items[a]["estado"] = "Done"
    assert [x["id"] for x in f.pendientes()] == [tb]


def test_quitar_la_linea_en_github_lo_libera_y_uno_que_no_existe_se_dice(orden):
    p, f, estados, ta, tb, a, b = orden
    p.items[b]["content"]["body"] = "Depends on #99"
    f.pendientes()
    assert f.almacen.get(tb)["espera"]["motivo"] == "#99 is not on this board."
    p.items[b]["content"]["body"] = "Ya no depende de nadie"
    assert [x["id"] for x in f.pendientes()] == [ta, tb]


def test_un_circulo_hecho_en_github_se_dice_y_ninguno_corre(orden):
    p, f, estados, ta, tb, a, b = orden
    p.items[a]["content"]["body"] = "Depends on #2"
    assert f.pendientes() == [] and "Circular order: #1 → #2 → #1" in f.almacen.get(ta)["espera"]["motivo"]


def test_uno_que_ya_empezo_no_vuelve_a_esperar(orden):
    p, f, estados, ta, tb, a, b = orden
    p.items[a]["estado"] = "Done"
    f.pendientes()
    f.resultado(tb, {"estado": "espera_usuario", "mensaje": "¿Cual?"})
    p.items[a]["estado"] = "In progress"
    p.comentar(b, "Ese", t="2027-01-01T00:00:00Z")
    assert tb in [x["id"] for x in f.pendientes()]


# ------------------------------------------------------------------ crear y editar con orden
def test_after_se_resuelve_contra_el_tablero_del_proyecto(orden):
    from agente import proyectos
    p, f, estados, ta, tb, a, b = orden
    p.item("De otro proyecto", repo="u/ajeno")
    p.item("Del backend", repo="u/fime-backend")
    pr = proyectos.cargar_proyectos(f.cfg.config_dir, f.cfg.ajustes_dir)["fime"]
    pedir = lambda xs, repo="u/fime": ajustes._refs_despues(xs, f, pr, repo)        # noqa: E731
    assert pedir([1, "#1", ta]) == ["u/fime#1"] and pedir(["#4"]) == ["u/fime-backend#4"] and pedir(None) == []
    for malo in (["#3"], ["#77"], ["nada"], "1"):
        with pytest.raises(ValueError):
            pedir(malo)


def test_editar_no_deja_cerrar_un_circulo(orden):
    p, f, estados, ta, tb, a, b = orden
    f.pendientes()
    ajustes._sin_ciclo(f, tb, "Depends on #1")
    with pytest.raises(ValueError, match="#1 → #2 → #1"):
        ajustes._sin_ciclo(f, ta, "Depends on #2")


def test_el_tope_de_tickets_juntos_se_guarda_y_se_valida(tmp_path):
    (tmp_path / "aj").mkdir()
    env = {"WORKDIR": str(tmp_path / "w")}
    assert ajustes.limites_agente(tmp_path / "aj", env)["config"]["tickets_a_la_vez"] == 2
    assert ajustes.fijar_limites(tmp_path / "aj", env, tmp_path, {"tickets_a_la_vez": "3"})["config"]["tickets_a_la_vez"] == 3
    for malo in (0, 5, "x"):
        with pytest.raises(ValueError):
            ajustes.fijar_limites(tmp_path / "aj", env, tmp_path, {"tickets_a_la_vez": malo})


def test_la_pantalla_dice_a_quien_espera(tmp_path):
    fila = {"state": "working", "store_state": "nueva", "after": ["#1"], "waiting": {"por": ["#1"], "motivo": "#1 is not finished yet.", "problema": False}, "updated": "x"}
    nuevo = {"state": "working", "store_state": "nueva", "after": ["#1"], "waiting": None, "updated": None}      # recien creado: el agente aun no lo leyo
    libre = {"state": "working", "store_state": "nueva", "after": ["#1"], "waiting": None, "updated": "x"}
    ajustes._marcar_detenidas(tmp_path, {"WORKDIR": str(tmp_path / "w")}, [fila, nuevo, libre])
    assert fila["stopped"] == {"kind": "waiting", "label": "Waiting for #1", "reason": "#1 is not finished yet.", "problem": False}
    assert nuevo["stopped"]["label"] == "Waiting for #1" and "stopped" not in libre


def test_con_el_tablero_real_la_corrida_respeta_el_orden(orden, tmp_path, monkeypatch):
    """La misma corrida toma el segundo en cuanto el primero se fusiona (auto-merge), sin esperar a otra."""
    p, f, estados, ta, tb, a, b = orden
    (tmp_path / "p").mkdir()
    (tmp_path / "p" / "sistema.md").write_text("S")
    f.cfg = dataclasses.replace(f.cfg, prompts_dir=tmp_path / "p")
    orden_ = []

    def trabajar(cfg, api, pol, sistema, tarea, cid, usd_max):
        orden_.append(tarea["id"])
        api.resultado(tarea["id"], {"estado": "hecha", "mensaje": "ok", "prs": [f"https://github.com/u/fime/pull/{len(orden_)}"]})
        estados[f"https://github.com/u/fime/pull/{len(orden_)}"] = "merged"
        return {"tokens": 1, "cache": 0, "usd": 0.1, "error": None}
    monkeypatch.setattr(corrida, "_trabajar", trabajar)
    r = corrida.correr(f.cfg, f, POL, "manual")
    assert orden_ == [ta, tb] and r["estado"] == "ok" and len(r["tareas"]) == 2
