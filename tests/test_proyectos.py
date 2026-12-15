import json

from agente import proyectos as P

CFG = {"proyectos": [
    {"id": "memo", "repo": "TeoEchavarria/memo", "talla": "s", "talla_minima": "s", "max_agentes": 3},
    {"id": "web", "repo": "TeoEchavarria/web"},
    {"id": "malo", "repo": "sin-barra"},
]}


def cargar(tmp_path):
    (tmp_path / "a").mkdir()
    (tmp_path / "a" / "proyectos.json").write_text(json.dumps(CFG))
    return P.cargar_proyectos(tmp_path / "c", tmp_path / "a")


def test_proyectos_invalidos_se_descartan(tmp_path):
    assert set(cargar(tmp_path)) == {"memo", "web"}


def test_tarea_sin_etiqueta_es_directa():
    s = P.resolver("Revisar correo", {})
    assert (s.proyecto, s.talla, s.origen_talla, s.titulo) == (None, "xs", "defecto", "Revisar correo")


def test_proyecto_y_talla_en_la_tarea(tmp_path):
    ps = cargar(tmp_path)
    s = P.resolver("[web] #l Cambiar el footer", ps)
    assert (s.proyecto.id, s.talla, s.origen_talla, s.titulo) == ("web", "l", "tarea", "Cambiar el footer")


def test_talla_por_defecto_del_proyecto(tmp_path):
    s = P.resolver("[memo] arreglar bug", cargar(tmp_path))
    assert (s.talla, s.origen_talla) == ("s", "proyecto")


def test_la_talla_no_baja_del_minimo(tmp_path):
    s = P.resolver("[memo] #xs arreglar bug", cargar(tmp_path))
    assert (s.talla, s.origen_talla) == ("s", "minimo")


def test_proyecto_desconocido(tmp_path):
    s = P.resolver("[nope] hacer algo", cargar(tmp_path))
    assert s.proyecto is None and "nope" in s.error


def test_no_toma_hashtags_ajenos(tmp_path):
    assert P.resolver("Post #linkedin #mas", {}).titulo == "Post #linkedin #mas"


def test_tallas_y_escalado(tmp_path):
    t = P.cargar_tallas(P.RAIZ_CONFIG)
    assert not t["xs"].valorar and t["l"].agentes == 4 and t["m"].revisor
    assert P.subir_talla("xs") == "s" and P.subir_talla("l") == "l"


def test_equipos_ida_y_vuelta(tmp_path):
    ps = cargar(tmp_path)
    assert ps["memo"].equipos == ()                                   # proyectos.json de hoy, sin `equipos`: personal
    p = P.guardar(tmp_path / "c", tmp_path / "a", "fime", {"repo": "TeoEchavarria/fime", "equipos": ["plataforma", "movil"]})
    assert p.equipos == ("plataforma", "movil")
    otra = P.cargar_proyectos(tmp_path / "c", tmp_path / "a")
    assert otra["fime"].equipos == ("plataforma", "movil") and otra["web"].equipos == ()
    assert P._a_dict(otra["fime"])["equipos"] == ["plataforma", "movil"]
    assert otra["fime"].vista(otra["fime"].repos[0]).equipos == ("plataforma", "movil")


def test_equipos_invalidos_en_validar():
    import pytest
    for malo in (["Malo!"], ["a", "a"], "plataforma", [f"e{i}" for i in range(11)]):
        with pytest.raises(ValueError, match="Teams"):
            P.validar("web", {"repo": "a/b", "equipos": malo})
