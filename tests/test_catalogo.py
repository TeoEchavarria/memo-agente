import pytest

from agente import catalogo as C


@pytest.fixture
def cat(tmp_path):
    c = C.Catalogo(tmp_path / "vol", tmp_path / "meta.json", tmp_path / "work")
    (tmp_path / "work" / "memoria").mkdir(parents=True)
    (tmp_path / "work" / "memoria" / "n.md").write_text("nota")
    c.sembrar()
    return c


def nombres(c, cat="memo_agente"):
    return {s["name"] for x in c.arbol() if x["name"] == cat for s in x["schemas"]}


def test_arbol_inicial_con_sistema(cat):
    assert nombres(cat) == {"default", "agent"}
    agent = next(s for s in cat.arbol()[0]["schemas"] if s["name"] == "agent")
    assert agent["system"] and [v["name"] for v in agent["volumes"]] == ["memoria", "espacio"]
    assert [f["name"] for f in cat.listar("memo_agente.agent.memoria")] == ["n.md"]
    assert cat.listar("memo_agente.agent.espacio") == []


def test_crud_catalogo_esquema_volumen_y_renombrado_con_tablas(cat):
    cat.crear("catalog", "", "demo", "Demo catalog")
    cat.crear("schema", "demo", "analytics")
    cat.crear("volume", "demo.analytics", "raw")
    cat.escribir("demo.analytics.raw", "a.csv", b"id,costo\n1,2.5\n2,3\n")
    cat.crear("table", "demo.analytics", "costos", source="/Volumes/demo/analytics/raw/a.csv")
    assert cat.filas_tabla("demo.analytics.costos") == [{"id": 1, "costo": 2.5}, {"id": 2, "costo": 3}]
    assert cat.detalle("catalog", "demo")["comment"] == "Demo catalog"
    # renombrar el volumen mueve la carpeta y reapunta la tabla
    assert cat.renombrar("volume", "demo.analytics.raw", "datos") == "demo.analytics.datos"
    assert cat.filas_tabla("demo.analytics.costos")[0]["id"] == 1
    assert cat.renombrar("schema", "demo.analytics", "ventas") == "demo.ventas"
    assert [t["name"] for x in cat.arbol() if x["name"] == "demo" for s in x["schemas"] if s["name"] == "ventas" for t in s["tables"]] == ["costos"]
    assert cat.renombrar("catalog", "demo", "demo2") == "demo2"
    assert cat.filas_tabla("demo2.ventas.costos")[1]["costo"] == 3
    cat.comentario("table", "demo2.ventas.costos", "Costs per day")
    assert cat.detalle("table", "demo2.ventas.costos")["comment"] == "Costs per day"
    # borrar con contenido pide el nombre
    with pytest.raises(C.CatalogoError, match="Type its name"):
        cat.borrar("catalog", "demo2")
    cat.borrar("catalog", "demo2", "demo2")
    assert "demo2" not in {x["name"] for x in cat.arbol()}
    assert cat.tablas() == {}


def test_objetos_de_sistema_y_por_defecto_son_inmutables(cat):
    for kind, full in (("schema", "memo_agente.agent"), ("volume", "memo_agente.agent.memoria"), ("catalog", "memo_agente")):
        with pytest.raises(C.CatalogoError):
            cat.borrar(kind, full)
        with pytest.raises(C.CatalogoError):
            cat.renombrar(kind, full, "otro")
    with pytest.raises(C.CatalogoError):
        cat.crear("volume", "memo_agente.agent", "nuevo")
    with pytest.raises(C.CatalogoError, match="read-only"):
        cat.escribir("memo_agente.agent.memoria", "x.txt", b"x")
    with pytest.raises(C.CatalogoError):
        cat.crear("schema", "memo_agente", "agent")


@pytest.mark.parametrize("nombre", ["", "A", "1x", "con espacio", "x" * 64, "a.b", "../x"])
def test_nombres_invalidos(cat, nombre):
    with pytest.raises(C.CatalogoError):
        cat.crear("catalog", "", nombre)


def test_archivos_rutas_seguras_y_limites(cat, tmp_path):
    cat.crear("volume", "memo_agente.default", "v")
    v = "memo_agente.default.v"
    cat.mkdir(v, "carpeta")
    cat.escribir(v, "carpeta/a.txt", b"hola")
    assert cat.vista_previa(v, "carpeta/a.txt")["content"] == "hola"
    assert [f["type"] for f in cat.listar(v)] == ["directory"]
    for malo in ("../x", "carpeta/../../x", ".oculto", "a/.b", "con\\barra"):
        with pytest.raises(C.CatalogoError):
            cat.escribir(v, malo, b"x")
    with pytest.raises(C.NoExiste):
        cat.escribir(v, "no-existe/a.txt", b"x")
    with pytest.raises(C.CatalogoError, match="10 MB"):
        cat.escribir(v, "grande.bin", b"x" * (C.MAX_ARCHIVO + 1))
    (tmp_path / "vol" / "memo_agente" / "default" / "v" / "enlace").symlink_to("/etc")
    with pytest.raises(C.CatalogoError, match="Links"):
        cat.listar(v, "enlace")
    assert "enlace" not in [f["name"] for f in cat.listar(v)]
    cat.renombrar_archivo(v, "carpeta/a.txt", "b.txt")
    assert cat.leer(v, "carpeta/b.txt") == b"hola"
    cat.borrar_archivo(v, "carpeta")
    assert cat.listar(v) == [] or [f["name"] for f in cat.listar(v)] == []
    cat.escribir(v, "bin.dat", b"\x00\x01")
    assert cat.vista_previa(v, "bin.dat")["binary"] is True


def test_tablas_desde_csv_json_jsonl_y_errores(cat):
    cat.crear("volume", "memo_agente.default", "v")
    v = "memo_agente.default.v"
    cat.escribir(v, "a.jsonl", b'{"x": 1}\n{"x": 2, "y": "z"}\n')
    cat.escribir(v, "b.json", b'[{"k": "v"}]')
    cat.escribir(v, "c.txt", b"nada")
    cat.escribir(v, "d.json", b'{"no": "lista"}')
    cat.crear("table", "memo_agente.default", "t1", source="/Volumes/memo_agente/default/v/a.jsonl")
    cat.crear("table", "memo_agente.default", "t2", source="/Volumes/memo_agente/default/v/b.json")
    assert cat.filas_tabla("memo_agente.default.t1")[1] == {"x": 2, "y": "z"}
    for src in ("/Volumes/memo_agente/default/v/c.txt", "/Volumes/memo_agente/default/v/d.json", "/etc/passwd", "/Volumes/a/b"):
        with pytest.raises(C.CatalogoError):
            cat.crear("table", "memo_agente.default", "mala", source=src)
    with pytest.raises(C.CatalogoError, match="already exists"):
        cat.crear("table", "memo_agente.default", "t1", source="/Volumes/memo_agente/default/v/a.jsonl")
    cat.renombrar("table", "memo_agente.default.t2", "t3")
    cat.borrar("table", "memo_agente.default.t3")
    assert set(cat.tablas()) == {"memo_agente.default.t1"}


def test_csv_solo_con_cabecera_conserva_columnas(cat):
    from agente import consulta
    cat.crear("volume", "memo_agente.default", "v")
    cat.escribir("memo_agente.default.v", "vacio.csv", b"id,nombre\n")
    cat.crear("table", "memo_agente.default", "vacia", source="/Volumes/memo_agente/default/v/vacio.csv")
    r = consulta.consultar("SELECT * FROM memo_agente.default.vacia", cat.tablas())
    assert r["columns"] == ["id", "nombre"] and r["rows"] == []
