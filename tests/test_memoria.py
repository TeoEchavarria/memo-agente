from agente import memoria
from falsos import ApiFalsa


def test_bajar_y_subir_solo_lo_cambiado(tmp_path):
    api = ApiFalsa(memoria={"prefs.md": "responde corto", "contactos/ana.md": "Ana: 300..."})
    assert memoria.bajar(api, tmp_path) == 2
    assert (tmp_path / "contactos" / "ana.md").read_text() == "Ana: 300..."
    assert memoria.subir(api, tmp_path) == {"subidos": [], "conflictos": []}      # nada cambio
    (tmp_path / "prefs.md").write_text("responde corto y con cifras")
    (tmp_path / "nueva.md").write_text("dato nuevo")
    (tmp_path / "binario.exe").write_text("no")
    rep = memoria.subir(api, tmp_path)
    assert sorted(rep["subidos"]) == ["nueva.md", "prefs.md"]
    assert api.mem["prefs.md"]["version"] == 2 and api.mem["nueva.md"]["version"] == 1
    assert "binario.exe" not in api.mem


def test_conflicto_no_pierde_lo_local(tmp_path):
    api = ApiFalsa(memoria={"prefs.md": "v1"})
    memoria.bajar(api, tmp_path)
    api.mem["prefs.md"] = {"version": 2, "contenido": "lo escribio el otro equipo"}     # el otro PC cambio mientras tanto
    (tmp_path / "prefs.md").write_text("mi cambio")
    rep = memoria.subir(api, tmp_path)
    assert rep["subidos"] == [] and len(rep["conflictos"]) == 1
    assert api.mem["prefs.md"]["contenido"] == "lo escribio el otro equipo"            # no se piso
    assert api.mem[rep["conflictos"][0]]["contenido"] == "mi cambio"                    # y lo local quedo guardado


def test_bajar_quita_lo_que_ya_no_existe_en_memo(tmp_path):
    api = ApiFalsa(memoria={"a.md": "1"})
    memoria.bajar(api, tmp_path)
    (tmp_path / "huerfano.md").write_text("x")
    memoria.bajar(api, tmp_path)
    assert not (tmp_path / "huerfano.md").exists()
