from agente import equipos as E

G = {"tokens_hora": 1000, "tokens_dia": 5000, "usd_por_corrida": 2}


def test_techo_global():
    ef = E.topes_efectivos(G, {"tokens_hora": 9999}, {"tokens_dia": 99999})
    assert ef["tokens_hora"] == {"valor": 1000, "origen": "global"}
    assert ef["tokens_dia"] == {"valor": 5000, "origen": "global"}


def test_sin_topes_propios_como_hoy():
    assert all(v["origen"] == "global" for v in E.topes_efectivos(G, None, None).values())


def test_tope_miembro_frena_solo_a_ese_miembro():
    costes = [{"fecha": "2026-12-15T10:00", "owner": "ana", "equipo": "p", "tokens": 300}]
    ana = E.comprobar_topes(G, None, {"tokens_hora": 200}, "p", "ana", costes, "2026-12-15T10", "2026-12-15")
    bob = E.comprobar_topes(G, None, {"tokens_hora": 200}, "p", "bob", costes, "2026-12-15T10", "2026-12-15")
    assert not ana["permitido"] and ana["etiqueta"] == "Paused · your limit"
    assert bob["permitido"]
