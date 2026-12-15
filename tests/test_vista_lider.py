"""C4 · vista del líder técnico (`docs/propuestas/equipos-vista-lider.md`)."""
from agente import equipos as E
from agente import proyectos as P
from agente.config import Config
from agente.fuentes import local as L
from agente.fuentes.tablero import FuenteTablero

M = E.validar({
    "personas": [{"login": "teo", "nombre": "Teo"}, {"login": "ana", "nombre": "Ana"}, {"login": "luis", "nombre": "Luis"},
                 {"login": "marta", "nombre": "Marta"}, {"login": "pablo", "nombre": "Pablo"}],
    "equipos": [{"id": "plataforma", "nombre": "Plataforma", "miembros": [
        {"login": "teo", "rol": "lead"}, {"login": "ana", "rol": "dev"}, {"login": "luis", "rol": "dev"},
        {"login": "marta", "rol": "dev"}, {"login": "pablo", "rol": "viewer"}]}]})
PS = {"memo-agente": P.Proyecto("memo-agente", "a/b", equipos=("plataforma",)), "otro": P.Proyecto("otro", "a/c")}
AHORA = "2026-12-15T12:00:00"


def t(i, owner, key, desde="2026-12-14T12:00:00", state="nueva", project="memo-agente", **kw):
    return {"id": i, "title": i, "owner": owner, "project": project, "state": state, "board_key": key, "board_state": None,
            "state_since": desde, **kw}


TAREAS = [
    t("a1", "ana", "pregunta"), t("a2", "ana", "pregunta"), t("a3", "ana", "en_curso"),
    t("l1", "luis", "pregunta"), t("l2", "luis", "listo"),
    t("t1", "teo", "revision", desde="2026-12-10T12:00:00", pr="https://github.com/a/b/pull/1"),   # PR de 5 días
    t("t2", "teo", "revision", desde="2026-12-14T12:00:00"),
    t("u1", None, "listo"),                                                                         # sin asignar → lead
    t("m1", "marta", "en_curso"), t("m2", "marta", "hecho"),
]                                                                                                   # pablo: sin tareas
COSTES = [
    {"tarea_id": "a1", "owner": "ana", "proyecto": "memo-agente", "usd": 1.0, "fecha": "2026-12-14T10:00:00"},
    {"tarea_id": "a1", "owner": "ana", "proyecto": "memo-agente", "usd": 2.0, "fecha": "2026-12-01T10:00:00"},
    {"tarea_id": "m2", "owner": "marta", "proyecto": "memo-agente", "usd": 0.5, "fecha": "2026-12-15T09:00:00"},
    {"tarea_id": "zz", "owner": "marta", "proyecto": "otro", "usd": 9.0, "fecha": "2026-12-15T09:00:00"},       # fuera del equipo
]


def vista(desde="2026-12-08T12:00:00"):
    return E.vista_lider(TAREAS, COSTES, M, PS, "plataforma", desde, AHORA, "teo", 7)


def test_equipo_de_5_orden_y_colores():
    v = vista()
    orden = [p["login"] for p in v["people"]]
    assert orden[:2] == ["ana", "luis"]                    # bloqueados primero (2, luego 1)
    assert orden[2] == "teo"                               # PR viejo (ámbar) antes que la carga
    assert set(orden) == {"teo", "ana", "luis", "marta", "pablo"} and orden[-1] == "pablo"
    teo = next(p for p in v["people"] if p["login"] == "teo")
    assert teo["review_alert"] and teo["oldest_review_days"] == 5 and teo["in_review"] == 2
    assert next(c for c in teo["tasks"] if c["id"] == "t1")["alert"] is True
    pablo = v["people"][-1]
    assert pablo["open"] == 0 and pablo["tasks"] == [] and pablo["role"] == "viewer"


def test_totales_y_sin_asignar_al_lead():
    v = vista()
    assert v["totals"] == {"people": 5, "open": 9, "blocked": 3, "in_review": 2, "usd": 1.5}
    assert v["unassigned"]["lead"] == "teo"
    assert [x["id"] for x in v["unassigned"]["tasks"]] == ["u1"] and v["unassigned"]["tasks"][0]["lead"] == "teo"
    teo = next(p for p in v["people"] if p["login"] == "teo")
    assert teo["open"] == 3                                 # 2 en revisión + 1 sin asignar


def test_coste_cambia_con_el_periodo():
    corto = {p["login"]: p["usd"] for p in vista("2026-12-14T12:00:00")["people"]}
    largo = {p["login"]: p["usd"] for p in vista("2026-11-15T12:00:00")["people"]}
    assert corto["ana"] == 0.0 and largo["ana"] == 3.0
    assert corto["marta"] == 0.5                            # tarea ya cerrada cuenta; la de otro proyecto no


def test_sin_equipos_atribuye_a_yo():
    v = E.vista_lider([t("g1", None, None, project=None, state="espera_usuario")], [], E.Modelo(), {}, "all", "2026-12-01", AHORA, "teo")
    assert [p["login"] for p in v["people"]] == ["teo"] and v["people"][0]["blocked"] == 1


def test_costes_jsonl_recorta_a_90_dias(tmp_path):
    L.anotar_coste(tmp_path, "v", "ana", "p", 1, fecha="2020-01-01T00:00:00")
    L.anotar_coste(tmp_path, "n", "ana", "p", 0.25)
    filas = L.leer_costes(tmp_path)
    assert [f["tarea_id"] for f in filas] == ["n"] and filas[0]["usd"] == 0.25 and filas[0]["owner"] == "ana"


class _Tablero(FuenteTablero):
    tipo = "prueba"

    def __init__(self, cfg, items):
        super().__init__(cfg, {"id": "pr", "estados": {"pregunta": "Blocked"}}, None)
        self.items = items

    def _items(self):
        return self.items

    def _mover(self, tarea, estado):
        pass

    def _comentar(self, tarea, texto):
        pass


def test_sincronizar_fija_estado_desde(tmp_path, monkeypatch):
    cfg = Config(memo_url="", workdir=tmp_path / "w", ajustes_dir=tmp_path / "a", config_dir=tmp_path / "c")
    f = _Tablero(cfg, [{"key": "1", "titulo": "Uno", "estado": "Ready"}])
    monkeypatch.setattr("agente.fuentes.tablero.ahora", lambda: "2026-12-01T00:00:00")
    f.sincronizar()
    tid = f._tid("1")
    assert f.almacen.get(tid)["estado_desde"] == "2026-12-01T00:00:00"
    monkeypatch.setattr("agente.fuentes.tablero.ahora", lambda: "2026-12-05T00:00:00")
    f.items = [{"key": "1", "titulo": "Uno", "estado": "Blocked"}]
    f.sincronizar()
    fila = f._fila(f.almacen.get(tid))
    assert fila["estado_desde"] == "2026-12-05T00:00:00"
    assert fila["estado_tablero_clave"] == "pregunta" and fila["estado_tablero"] == "Blocked"   # nombre de self.estados
    f.items = [{"key": "1", "titulo": "Uno", "estado": "Blocked"}]
    monkeypatch.setattr("agente.fuentes.tablero.ahora", lambda: "2026-12-09T00:00:00")
    f.sincronizar()
    assert f.almacen.get(tid)["estado_desde"] == "2026-12-05T00:00:00"                         # sin cambio, no se toca
