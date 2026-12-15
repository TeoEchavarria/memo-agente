"""E1 · proyecto compartido: identidad de la instancia y «es mío» (`docs/fuentes.md`, «Proyecto compartido»)."""
import json

from agente import equipos as E
from agente.config import Config
from agente.fuentes.tablero import FuenteTablero

EQUIPOS = {"personas": [], "equipos": [],
           "agentes": [{"id": "mac", "alias": ["teoechavarria"]}, {"id": "pc-auxiliar", "alias": ["teo-bot"]}]}
M = E.validar(EQUIPOS)


class _Tablero(FuenteTablero):
    tipo = "prueba"

    def __init__(self, cfg, items, **spec):
        super().__init__(cfg, {"id": "pr", **spec}, None)
        self.items, self.movidos = items, []

    def _items(self):
        return self.items

    def _mover(self, tarea, estado):
        self.movidos.append((tarea["id"], estado))

    def _comentar(self, tarea, texto):
        pass


ITEMS = [
    {"key": "1", "titulo": "[p] Uno", "estado": "Ready", "asignados": ["teoechavarria"]},               # mac por assignee
    {"key": "2", "titulo": "[p] Dos", "estado": "Ready", "asignados": [], "etiquetas": ["agente:mac"]},  # mac por etiqueta
    {"key": "3", "titulo": "[p] Tres", "estado": "Ready", "asignados": ["teo-bot"]},                     # la otra instancia
    {"key": "4", "titulo": "[p] Cuatro", "estado": "Ready", "asignados": []},                            # sin asignar
]


def fuente(tmp_path, monkeypatch, **spec):
    monkeypatch.setenv("AGENTE_ID", "mac")
    cfg = Config(memo_url="", workdir=tmp_path / "w", ajustes_dir=tmp_path / "a", config_dir=tmp_path / "c")
    cfg.ajustes_dir.mkdir(parents=True)
    (cfg.ajustes_dir / E.ARCHIVO).write_text(json.dumps(EQUIPOS), encoding="utf-8")
    return _Tablero(cfg, [dict(i) for i in ITEMS], **spec)


def test_agente_id_de_env_o_maquina(monkeypatch):
    assert E.agente_id({"AGENTE_ID": "Mac"}) == "mac"
    monkeypatch.setattr("socket.gethostname", lambda: "PC Auxiliar")
    assert E.agente_id({}) == "pc-auxiliar"


def test_asignacion_pura():
    assert E.asignacion(["teoechavarria"], [], "mac", M) == E.Asignacion(True, "mac")
    assert E.asignacion([], ["agente:mac"], "mac", M) == E.Asignacion(True, "mac")
    assert E.asignacion(["teo-bot"], [], "mac", M) == E.Asignacion(False, "pc-auxiliar")
    assert E.asignacion(["teoechavarria"], ["agente:pc-auxiliar"], "mac", M) == E.Asignacion(False, "pc-auxiliar")
    assert E.asignacion([], [], "mac", M) == E.Asignacion(False, None)
    assert E.asignacion([], [], "mac", M, toma_sin_asignar=True).mio
    assert E.alias_de(E.Modelo(), "mac") == ["mac"]                    # sin equipos.json: el propio id


def test_compartido_solo_devuelve_los_mios(tmp_path, monkeypatch):
    f = fuente(tmp_path, monkeypatch, compartido=True)
    assert sorted(t["titulo"] for t in f.pendientes()) == ["[p] Dos", "[p] Uno"]
    otra, sin = f.almacen.get(f._tid("3")), f.almacen.get(f._tid("4"))
    assert otra["motivo"] == "no_asignado" and otra["de"] == "pc-auxiliar"
    assert sin["motivo"] == "no_asignado" and sin["de"] is None
    assert f.movidos == [] and otra["estado"] == "nueva"               # no se toca la tarjeta


def test_compartido_toma_sin_asignar(tmp_path, monkeypatch):
    f = fuente(tmp_path, monkeypatch, compartido=True, toma_sin_asignar=True)
    assert sorted(t["titulo"] for t in f.pendientes()) == ["[p] Cuatro", "[p] Dos", "[p] Uno"]


def test_no_compartido_como_hoy(tmp_path, monkeypatch):
    f = fuente(tmp_path, monkeypatch)
    assert len(f.pendientes()) == 4
    assert all(not t.get("motivo") for t in f.almacen.tareas().values())


def test_equipos_json_conserva_agentes():
    assert E.validar(E.a_dict(M)).agentes == M.agentes
