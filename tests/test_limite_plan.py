"""E4 · una suscripcion para dos agentes: el limite del plan se avisa por el tablero y la otra instancia espera al reinicio."""
import json
import subprocess
from datetime import datetime, timedelta, timezone

import pytest

from agente import corrida, ejecutor as ej, limite_plan as L
from agente.config import Config, Politica
from agente.fuentes import tablero as T
from agente.fuentes.tablero import FuenteTablero

POL = Politica(herramientas=("Read",), servidores_mcp={})


class Reloj:
    def __init__(self):
        self.t = datetime(2026, 12, 15, 10, 0, tzinfo=timezone.utc)

    def __call__(self):
        return self.t

    def mas(self, minutos):
        self.t += timedelta(minutes=minutos)


class Tablero(FuenteTablero):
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
    monkeypatch.setattr(L, "_utc", reloj)
    items = [{"key": "e", "titulo": "[p] Epica E", "estado": "Backlog", "hijos": 4, "url": "https://x/issues/9", "comentarios": []},
             {"key": "1", "titulo": "[p] Uno", "estado": "Ready", "asignados": [], "comentarios": []}]

    def instancia(aid):
        cfg = Config(memo_url="", workdir=tmp_path / aid / "w", ajustes_dir=tmp_path / aid / "a", config_dir=tmp_path / aid / "c",
                     prompts_dir=tmp_path)
        cfg.ajustes_dir.mkdir(parents=True)
        cfg.config_dir.mkdir(parents=True)
        return Tablero(cfg, items, aid, monkeypatch, reloj)
    return instancia("pc"), instancia("mac"), items, reloj


def _marcas(items):
    return [c for c in items[0]["comentarios"] if "plan-limit" in c["texto"]]


def test_detectar_el_aviso_y_la_hora_del_reinicio(monkeypatch):
    monkeypatch.setattr(L, "_utc", Reloj())
    assert L.detectar("Claude AI usage limit reached|1797336000") == datetime.fromtimestamp(1797336000, timezone.utc)
    assert L.detectar("claude termino con error: 5-hour limit reached ∙ resets 3pm (UTC)") == datetime(2026, 12, 15, 15, 0, tzinfo=timezone.utc)
    assert L.detectar("You've hit your limit · resets 9am (UTC)") == datetime(2026, 12, 16, 9, 0, tzinfo=timezone.utc)   # ya paso hoy
    assert L.detectar("Usage limit reached") == datetime(2026, 12, 15, 11, 0, tzinfo=timezone.utc)                      # sin hora: 1 h
    assert L.detectar("claude termino con error_max_budget_usd: presupuesto agotado") is None


def test_una_marca_el_limite_y_la_otra_lo_adopta_sin_llamar_a_claude(par):
    pc, mac, items, reloj = par
    hasta = reloj() + timedelta(hours=2)
    pc.soy()
    L.marcar_limite_plan(pc.cfg.workdir, hasta)
    assert L.leer(pc.cfg.workdir)["publicar"] is True
    corrida._publicar_limite(pc.cfg, pc)
    assert len(_marcas(items)) == 1 and "<!-- memo-agente:plan-limit hasta=2026-12-15T12:00:00Z id=pc -->" in _marcas(items)[0]["texto"]
    assert L.leer(pc.cfg.workdir)["publicar"] is False
    assert L.activo(mac.cfg.workdir) is None
    mac.soy().sincronizar()                                     # la Mac lo lee al sincronizar
    lim = L.activo(mac.cfg.workdir)
    assert lim["hasta"] == "2026-12-15T12:00:00Z" and lim["id"] == "pc" and lim["origen"] == "tablero" and not lim["publicar"]
    assert L.estado(mac.cfg.workdir)["label"] == "Paused · plan limit"

    def nunca(*a, **k):
        raise AssertionError("no debe llamar a claude")
    s = ej.ejecutar(mac.cfg, POL, "p", esquema={}, sistema="S", modo="preparar", con_herramientas=False, cwd=mac.cfg.workdir / "t",
                    usd_max=1, timeout=5, correr=nunca)
    assert s.error.startswith("Paused · plan limit")
    reloj.mas(121)                                              # pasado el reinicio, las dos retoman solas
    assert L.activo(mac.cfg.workdir) is None and L.activo(pc.cfg.workdir) is None


def test_el_marcador_caducado_se_ignora(par):
    pc, mac, items, reloj = par
    items[0]["comentarios"].append({"id": "0", "texto": L.marca("2026-12-15T09:00:00Z", "pc"), "creado": "2026-12-15T04:00:00Z"})
    mac.soy().sincronizar()
    assert L.activo(mac.cfg.workdir) is None


def test_dos_instancias_no_se_pisan_al_publicar(par):
    pc, mac, items, reloj = par
    tarde, pronto = reloj() + timedelta(hours=3), reloj() + timedelta(hours=1)
    pc.soy()
    L.marcar_limite_plan(pc.cfg.workdir, tarde)
    mac.soy()
    L.marcar_limite_plan(mac.cfg.workdir, pronto)
    corrida._publicar_limite(pc.cfg, pc.soy())
    corrida._publicar_limite(mac.cfg, mac.soy())            # ya hay una marca vigente mas tardia: no duplica
    assert len(_marcas(items)) == 1 and "id=pc" in _marcas(items)[0]["texto"]
    mac.sincronizar()
    assert L.activo(mac.cfg.workdir)["hasta"] == "2026-12-15T13:00:00Z"     # adopta la mas tardia
    L.marcar_limite_plan(mac.cfg.workdir, pronto)            # un aviso anterior no acorta el limite
    assert L.activo(mac.cfg.workdir)["hasta"] == "2026-12-15T13:00:00Z"


def test_el_ejecutor_marca_el_limite_al_verlo_en_la_salida(par):
    pc, _, _, reloj = par
    pc.soy()
    salida = json.dumps({"is_error": True, "subtype": "error", "result": "Claude AI usage limit reached|1797336000"})
    s = ej.ejecutar(pc.cfg, POL, "p", esquema={}, sistema="S", modo="preparar", con_herramientas=False, cwd=pc.cfg.workdir / "t",
                    usd_max=1, timeout=5, correr=lambda cmd, **k: subprocess.CompletedProcess(cmd, 1, salida, ""))
    assert s.error.startswith("Paused · plan limit")
    assert L.activo(pc.cfg.workdir)["id"] == "pc" and L.leer(pc.cfg.workdir)["publicar"] is True


def test_la_corrida_se_omite_y_se_reintenta_con_el_limite_vigente(par):
    pc, _, items, reloj = par
    pc.soy()
    L.marcar_limite_plan(pc.cfg.workdir, reloj() + timedelta(hours=1))
    r = corrida.correr(pc.cfg, pc, POL, "manual")
    assert r["estado"] == "omitida" and r["motivo"].startswith("Paused · plan limit")
    assert len(_marcas(items)) == 1                         # se publico antes de omitir
