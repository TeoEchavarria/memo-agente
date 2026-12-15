"""E2 · reclamo de un ticket en un tablero compartido: dos instancias sobre el mismo tablero falso (`docs/fuentes.md`, «Reclamo»)."""
from datetime import datetime, timedelta, timezone

import pytest

from agente import corrida
from agente.config import Config
from agente.fuentes import tablero as T
from agente.fuentes.tablero import FuenteTablero


class Reloj:
    def __init__(self):
        self.t = datetime(2026, 12, 15, 10, 0, tzinfo=timezone.utc)

    def __call__(self):
        return self.t

    def mas(self, minutos):
        self.t += timedelta(minutes=minutos)


class Tablero(FuenteTablero):
    """Un tablero en memoria compartido por las dos instancias; cada una con su almacen y su AGENTE_ID."""
    tipo = "prueba"

    def __init__(self, cfg, items, aid, mp, reloj, **spec):
        super().__init__(cfg, {"id": "pr", "compartido": True, "toma_sin_asignar": True, **spec}, None)
        self.items, self.aid, self.mp, self.reloj = items, aid, mp, reloj

    def soy(self):
        self.mp.setenv("AGENTE_ID", self.aid)
        return self

    def _items(self):
        return self.items

    def _mover(self, tarea, estado):
        next(i for i in self.items if i["key"] == tarea["key"])["estado"] = estado

    def _comentar(self, tarea, texto):
        it = next(i for i in self.items if i["key"] == tarea["key"])
        it["comentarios"].append({"id": str(len(it["comentarios"])), "texto": texto, "creado": T._ts(self.reloj())})


@pytest.fixture
def par(tmp_path, monkeypatch):
    reloj = Reloj()
    monkeypatch.setattr(T, "_utc", reloj)
    items = [{"key": "1", "titulo": "[p] Uno", "estado": "Ready", "asignados": [], "comentarios": []}]

    def instancia(aid):
        cfg = Config(memo_url="", workdir=tmp_path / aid / "w", ajustes_dir=tmp_path / aid / "a", config_dir=tmp_path / aid / "c")
        cfg.ajustes_dir.mkdir(parents=True)
        return Tablero(cfg, items, aid, monkeypatch, reloj)
    return instancia("mac"), instancia("pc"), items, reloj


def _tid(f):
    return f._tid("1")


def test_solo_una_trabaja(par):
    a, b, items, _ = par
    assert len(a.soy().pendientes()) == 1 and len(b.soy().pendientes()) == 1
    assert a.soy().iniciar(_tid(a), "c1") == {"ok": True}
    assert items[0]["estado"] == "In progress"
    assert b.soy().iniciar(_tid(b), "c2") == {"ok": False, "ya_iniciado_por": "mac"}
    assert b.almacen.get(_tid(b))["ya_iniciado_por"] == "mac"
    assert "memo-agente:claim id=mac corrida=c1 ts=2026-12-15T10:00:00Z" in items[0]["comentarios"][0]["texto"]


def test_carrera_simultanea_gana_el_mas_antiguo(par):
    a, b, items, reloj = par
    a.soy().pendientes(), b.soy().pendientes()
    res, orig = {}, a._comentar

    def b_se_adelanta(t, texto):                       # los dos leyeron el tablero vacio; B comenta primero, A medio minuto despues
        a._comentar = orig
        res["b"] = b.soy().iniciar(_tid(b), "c2")
        reloj.mas(0.5)
        a.soy()
        orig(t, texto)
    a._comentar = b_se_adelanta
    res["a"] = a.soy().iniciar(_tid(a), "c1")
    assert res["b"] == {"ok": True}
    assert res["a"] == {"ok": False, "ya_iniciado_por": "pc"}   # A relee, ve el reclamo mas antiguo de B y se retira sin gastar
    assert [r["agente"] for r in T.vigentes(items[0]["comentarios"], 15)] == ["pc"]   # el de A quedo cerrado con `claim-fin`


def test_empate_gana_el_id_menor():
    c = [{"texto": "<!-- memo-agente:claim id=pc corrida=x ts=2026-12-15T10:00:00Z -->", "creado": "2026-12-15T10:00:00Z"},
         {"texto": "<!-- memo-agente:claim id=mac corrida=y ts=2026-12-15T10:00:00Z -->", "creado": "2026-12-15T10:00:00Z"}]
    orig = T._utc
    try:
        T._utc = lambda: datetime(2026, 12, 15, 10, 1, tzinfo=timezone.utc)
        assert [r["agente"] for r in T.vigentes(c, 15)] == ["mac", "pc"]
    finally:
        T._utc = orig


def test_reclamo_caducado_se_libera(par):
    a, b, items, reloj = par
    a.soy().pendientes()
    assert a.soy().iniciar(_tid(a), "c1")["ok"]               # A reclama y "muere" sin latido ni resultado
    reloj.mas(10)
    pend = b.soy().pendientes()                                  # B nunca lo vio en Ready: en curso y con reclamo vivo no lo toma
    assert pend == []
    reloj.mas(6)                                                 # 16 min sin latido: caduca
    assert [t["id"] for t in b.soy().pendientes()] == [_tid(b)]
    assert b.soy().iniciar(_tid(b), "c2") == {"ok": True}


def test_latido_lo_mantiene_vivo(par):
    a, b, _, reloj = par
    a.soy().pendientes(), b.soy().pendientes()
    a.soy().iniciar(_tid(a), "c1")
    for _ in range(4):                                           # 20 min trabajando, latido cada 5
        reloj.mas(5)
        a.soy().latido(_tid(a))
    assert b.soy().iniciar(_tid(b), "c2") == {"ok": False, "ya_iniciado_por": "mac"}


def test_resultado_cierra_el_reclamo(par):
    a, b, items, _ = par
    a.soy().pendientes()
    a.soy().iniciar(_tid(a), "c1")
    a.soy().resultado(_tid(a), {"estado": "hecha", "mensaje": "listo"})
    assert items[0]["estado"] == "In review"
    assert T.vigentes(items[0]["comentarios"], 15) == [] and not T.caducado(items[0]["comentarios"], 15)
    assert a.almacen.get(_tid(a)).get("reclamo") is None


def test_soltar_tras_fallo(par):
    a, b, items, _ = par
    a.soy().pendientes(), b.soy().pendientes()
    a.soy().iniciar(_tid(a), "c1")
    a.soy().soltar(_tid(a))
    assert b.soy().iniciar(_tid(b), "c2") == {"ok": True}       # libre al instante, sin esperar 15 min


def test_sin_compartido_no_reclama(tmp_path, monkeypatch):
    cfg = Config(memo_url="", workdir=tmp_path / "w", ajustes_dir=tmp_path / "a", config_dir=tmp_path / "c")
    cfg.ajustes_dir.mkdir(parents=True)
    items = [{"key": "1", "titulo": "[p] Uno", "estado": "Ready", "asignados": [], "comentarios": []}]
    f = Tablero(cfg, items, "mac", monkeypatch, Reloj(), compartido=False)
    f.soy().pendientes()
    assert f.iniciar(f._tid("1"), "c1") == {"ok": True} and items[0]["comentarios"] == []


def test_corrida_salta_lo_reclamado():
    class Api:
        def iniciar(self, tid, cid):
            return {"ok": False, "ya_iniciado_por": "pc"}
    assert corrida._reclamar(Api(), {"id": "x"}, "c") is False
    assert corrida._reclamar(object(), {"id": "x"}, "c") is True     # fuentes sin reclamo (Memo, Google) trabajan como siempre
