from datetime import datetime
from zoneinfo import ZoneInfo

from agente import programador as p

TZ = ZoneInfo("America/Bogota")
H = ["08:00", "18:00"]


def d(dia, h, m=0):
    return datetime(2026, 12, dia, h, m, tzinfo=TZ)


def test_ultimo_horario_es_el_mas_reciente_ya_pasado():
    assert p.ultimo_horario(H, d(2, 9)) == d(2, 8)
    assert p.ultimo_horario(H, d(2, 19)) == d(2, 18)
    assert p.ultimo_horario(H, d(2, 7)) == d(1, 18)      # de madrugada: el de ayer


def test_horarios_invalidos_se_ignoran():
    assert p.ultimo_horario(["x", "25:99", "08:00"], d(2, 9)) == d(2, 8)
    assert p.ultimo_horario([], d(2, 9)) is None


def test_corre_una_vez_por_horario():
    assert p.toca_correr(H, d(2, 8, 1), d(1, 18, 5)) == d(2, 8)     # llego el de las 8
    assert p.toca_correr(H, d(2, 8, 4), d(2, 8, 1)) is None         # ya corrio ese horario
    assert p.toca_correr(H, d(2, 17), d(2, 8, 1)) is None           # aun no llega el de las 18


def test_si_estuvo_apagado_recupera_solo_una_vez():
    # apagado desde ayer 18:05 hasta hoy 19:00: se perdieron las 8:00 y 18:00 de hoy -> UNA corrida
    assert p.toca_correr(H, d(2, 19), d(1, 18, 5)) == d(2, 18)
    assert p.toca_correr(H, d(2, 19, 1), d(2, 19)) is None


def test_bucle_no_dispara_en_el_primer_arranque_ni_repite(tmp_path, monkeypatch):
    from agente import corrida
    from agente.config import Config, Politica

    cfg = Config(memo_url="http://x", workdir=tmp_path, poll_segundos=30)
    llamadas = []
    monkeypatch.setattr(corrida, "correr", lambda c, a, pol, disp: llamadas.append(disp) or {"estado": "ok"})

    class Api:
        pedidos = [False, True, False, False]

        def config(self):
            return {"config": {"horarios": ["08:00"]}}

        def pedido(self):
            return self.pedidos.pop(0)

    horas = iter([d(2, 9), d(2, 9, 3), d(2, 9, 6), d(2, 9, 9), d(2, 9, 12)])
    pol = Politica(herramientas=(), servidores_mcp={})
    # primer arranque a las 9:00 (pasado el horario de las 8): NO corre
    p.bucle(cfg, Api(), pol, dormir=lambda s: None, ahora_fn=lambda: next(horas), vueltas=4)
    assert llamadas == ["manual"]            # solo el pedido manual de la vuelta 2


def test_horario_negado_por_tope_se_reintenta(tmp_path, monkeypatch):
    from agente import corrida
    from agente.config import Config, Politica

    cfg = Config(memo_url="http://x", workdir=tmp_path, poll_segundos=30)
    resultados = iter([{"estado": "omitida"}, {"estado": "ok"}, ])
    llamadas = []
    monkeypatch.setattr(corrida, "correr", lambda *a: llamadas.append(a[3]) or next(resultados))

    class Api:
        def config(self):
            return {"config": {"horarios": ["08:00"]}}

        def pedido(self):
            return False

    # arranca antes de las 8; a las 8:01 toca, el tope la niega; a las 8:04 se reintenta y corre; a las 8:07 no repite
    horas = iter([d(2, 7, 50), d(2, 8, 1), d(2, 8, 4), d(2, 8, 7)])
    p.bucle(cfg, Api(), Politica(herramientas=(), servidores_mcp={}), dormir=lambda s: None, ahora_fn=lambda: next(horas), vueltas=3)
    assert llamadas == ["programada", "programada"]
