import json
from dataclasses import replace

from agente import corrida, observabilidad
from agente.config import Config, Politica
from agente.ejecutor import Salida, interpretar
from falsos import ApiFalsa
from test_corrida import cfg, sustituir, tarea, POL  # noqa: F401  (fixtures y ayudas compartidas)


class MlflowFalso:
    def __init__(self, falla=False):
        self.falla, self.tags, self.metricas, self.runs = falla, {}, {}, []

    def start_run(self, run_name=None):
        if self.falla:
            raise ConnectionError("servidor caido")
        self.runs.append(run_name)
        return self

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def set_tags(self, t):
        self.tags.update(t)

    def set_tag(self, k, v):
        self.tags[k] = v

    def log_metrics(self, m):
        self.metricas.update(m)


def con_mlflow(cfg):
    return replace(cfg, mlflow_uri="http://mlflow:5000")


def test_sin_uri_no_hace_nada(cfg):
    m = MlflowFalso()
    assert observabilidad.registrar(cfg, tarea(), "trabajo", Salida(), cliente=m) is False
    assert m.runs == []


def test_registra_tokens_usd_y_duracion(cfg):
    m = MlflowFalso()
    s = Salida(tokens=1200, tokens_cache_lectura=50, usd=0.31, duracion_ms=4500, turnos=3, sesion="abc")
    assert observabilidad.registrar(con_mlflow(cfg), tarea("Z"), "preparar", s, cliente=m) is True
    assert m.runs == ["preparar: tarea Z"]
    assert m.metricas == {"tokens": 1200, "tokens_cache_lectura": 50, "usd": 0.31, "duracion_s": 4.5, "turnos": 3}
    assert m.tags["tarea_id"] == "Z" and m.tags["resultado"] == "ok" and m.tags["sesion"] == "abc"


def test_un_error_de_la_salida_queda_marcado(cfg):
    m = MlflowFalso()
    observabilidad.registrar(con_mlflow(cfg), tarea(), "ejecutar", Salida(error="claude excedio 900s"), cliente=m)
    assert m.tags["resultado"] == "error" and "900s" in m.tags["error"]


def test_servidor_caido_no_lanza(cfg):
    assert observabilidad.registrar(con_mlflow(cfg), tarea(), "triaje", Salida(), cliente=MlflowFalso(falla=True)) is False


def test_la_corrida_registra_triaje_y_trabajo(cfg, monkeypatch):
    sustituir(monkeypatch)
    vistos = []
    monkeypatch.setattr(observabilidad, "registrar", lambda c, t, modo, s, **k: vistos.append((t["id"], modo)))
    r = corrida.correr(cfg, ApiFalsa(tareas=[tarea("A")]), POL, "programada")
    assert r["estado"] == "ok" and vistos == [("A", "triaje"), ("A", "preparar")]


def test_interpretar_guarda_duracion_turnos_y_sesion():
    d = {"structured_output": {"estado": "hecha"}, "duration_ms": 8200, "num_turns": 4, "session_id": "s-1",
         "total_cost_usd": 0.1, "modelUsage": {"m": {"inputTokens": 10, "outputTokens": 5}}}
    s = interpretar(json.dumps(d))
    assert (s.duracion_ms, s.turnos, s.sesion, s.tokens) == (8200, 4, "s-1", 15)


def test_politica_se_lee_de_agente_yml(tmp_path):
    (tmp_path / "agente.yml").write_text("herramientas: [Read]\nusd_triaje: 0.1\nservidores_mcp:\n  gmail:\n    lectura: [search_threads]\nbash: ['git status:*']\n")
    (tmp_path / "politica.json").write_text('{"herramientas": ["Write"]}')     # el YAML manda
    p = Politica.cargar(Config(memo_url="http://x", config_dir=tmp_path))
    assert p.herramientas == ("Read",) and p.usd_triaje == 0.1
    assert p.servidores_mcp == {"gmail": ("search_threads",)} and p.bash == ("git status:*",)


def test_politica_sigue_leyendo_politica_json_antiguo(tmp_path):
    (tmp_path / "politica.json").write_text('{"herramientas": ["Glob"]}')
    assert Politica.cargar(Config(memo_url="http://x", config_dir=tmp_path)).herramientas == ("Glob",)


def test_la_politica_del_repo_carga():
    p = Politica.cargar(Config(memo_url="http://x"))
    assert "Read" in p.herramientas and "gmail" in p.servidores_mcp and p.bash
