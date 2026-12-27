"""El mapa del programa (Flows): modelo puro, actualizacion tras una entrega con git de verdad, y lo que ve y pide la interfaz."""
import json
import threading
from pathlib import Path

import httpx
import pytest

from agente import ajustes, cartografo as C, declaracion, flujo, mapa as M, programador, proyectos, repos
from agente.api import TopeAgotado
from agente.ejecutor import Salida
from agente.esquemas import ESQUEMA_MAPA_OPS, ESQUEMA_PLAN, ESQUEMA_RESULTADO
from test_flujo import POL, correr, mundo, sh, tarea  # noqa: F401 - `mundo` es el fixture

H = {"X-Requested-With": "memo-agente"}


def paso(i, kind="step", *anclas, name=None):
    return {"id": i, "name": name or i.title(), "kind": kind, "note": "", "anchors": [{"repo": "web", "file": f, "symbol": s, "line": 0} for f, s in anclas]}


def ejemplo():
    return {"steps": [paso("start", "start"), paso("scraping", "step", ("scraper.py", "leer")), paso("cleaning", "step", ("limpieza.py", "limpiar")),
                      paso("valid", "decision", ("limpieza.py", "valido")), paso("db", "data", ("db.py", "")), paso("mail", "external", ("correo/", ""))],
            "edges": [{"from": a, "to": b, "label": l} for a, b, l in (("start", "scraping", ""), ("scraping", "cleaning", ""), ("cleaning", "valid", ""),
                                                                      ("valid", "db", "Yes"), ("valid", "scraping", "No"), ("db", "mail", ""))],
            "detail": {"cleaning": {"steps": [paso("cleaning.dedupe", "step", ("limpieza.py", "sin_repetidos")), paso("cleaning.format", "step", ("limpieza.py", "limpiar"))],
                                    "edges": [{"from": "cleaning.dedupe", "to": "cleaning.format", "label": ""}]}}}


# ---------------------------------------------------------------- modelo
def test_las_operaciones_cambian_solo_lo_que_nombran_y_conservan_los_ids():
    m = ejemplo()
    n = M.aplicar(m, [{"op": "step", "id": "alert", "name": "Alert", "kind": "external"}, {"op": "edge", "from": "db", "to": "alert"}, {"op": "remove_edge", "from": "db", "to": "mail"},
                      {"op": "step", "id": "scraping", "name": "Read the page"}, {"op": "step", "id": "cleaning.trim", "in": "cleaning", "name": "Trim"}])
    assert [s["id"] for s in n["steps"]] == [s["id"] for s in m["steps"]] + ["alert"]
    assert M.nombre(n, "scraping") == "Read the page" and M.buscar(n, "scraping")[2]["anchors"] == m["steps"][1]["anchors"]
    assert len(n["detail"]["cleaning"]["steps"]) == 3 and M.nombre(m, "scraping") == "Scraping"           # el original no se toca
    q = M.aplicar(m, [{"op": "remove_step", "id": "cleaning"}])
    assert "cleaning" not in q["detail"] and not any("cleaning" in (e["from"], e["to"]) for e in q["edges"])


@pytest.mark.parametrize("op", [{"op": "edge", "from": "db", "to": "nada"}, {"op": "edge", "from": "db", "to": "cleaning.dedupe"}, {"op": "edge", "from": "db", "to": "db"}, {"op": "volar"},
                                {"op": "remove_step", "id": "nada"}, {"op": "remove_edge", "from": "db", "to": "start"}, {"op": "step", "id": "nuevo"}, {"op": "step", "id": "X Y", "name": "x"},
                                {"op": "step", "id": "db.x", "in": "db", "name": "x"}, "texto"])
def test_una_operacion_invalida_se_rechaza_o_se_salta(op):
    with pytest.raises(M.ErrorMapa):
        M.aplicar(ejemplo(), [op])
    assert M.aplicar(ejemplo(), [op], estricto=False) == ejemplo()


def test_lo_que_propone_el_modelo_se_filtra_y_el_mapa_no_crece_sin_limite():
    ops = [{"op": "step", "id": f"extra {i}", "name": f"Extra {i}"} for i in range(6)] + [{"op": "edge", "from": "db", "to": "nada"}, {"op": "step", "id": "db", "name": "Db"}]
    buenas = M.filtrar_ops(ejemplo(), ops)
    assert [o["id"] for o in buenas] == ["extra-0", "extra-1", "extra-2"]                       # 6 + 3 = TOPE; ni la flecha rota ni el cambio que no cambia nada
    assert M.filtrar_ops(ejemplo(), "x") == []


def test_un_mapa_del_modelo_se_sanea_y_uno_enorme_se_rechaza():
    g = M.limpiar_grafo({"steps": [{"id": "A!", "name": "Uno", "kind": "raro", "anchors": [{"repo": "web", "file": "../../etc/passwd"}, {"repo": "web", "file": "a/b.py", "symbol": "f()"}]},
                                   {"id": "b", "name": "Dos"}, {"id": "c", "name": ""}], "edges": [{"from": "A!", "to": "b"}, {"from": "A!", "to": "b"}, {"from": "b", "to": "c"}, {"from": "b", "to": "b"}]})
    assert [s["id"] for s in g["steps"]] == ["a", "b"] and g["steps"][0]["kind"] == "step" and g["edges"] == [{"from": "a", "to": "b", "label": ""}]
    assert g["steps"][0]["anchors"] == [{"repo": "web", "file": "a/b.py", "symbol": "f", "line": 0}]
    assert M.limpiar_grafo({"steps": [{"id": "x", "name": "X"}, {"id": "p.y", "name": "Y"}], "edges": []}, "p")["steps"][1]["id"] == "p.y"
    with pytest.raises(M.ErrorMapa):
        M.limpiar_grafo({"steps": [{"id": str(i), "name": str(i)} for i in range(20)], "edges": []})
    with pytest.raises(M.ErrorMapa):
        M.limpiar_grafo({})


LIMPIEZA = "import re\n\n\ndef limpiar(x):\n    y = x\n\n    return y\n\n\ndef valido(x):\n    return bool(x)\n\n\ndef sin_repetidos(xs):\n    return set(xs)\n\n\nOTRO = 1\n"


def test_el_diff_decide_los_pasos_por_archivo_y_por_simbolo():
    m, texto = ejemplo(), lambda a, f: LIMPIEZA
    toca = lambda f, *r: M.pasos_tocados(m, {"web": {f: list(r)}}, texto)  # noqa: E731
    assert toca("scraper.py", (90, 91)) == (["scraping"], [])                       # archivo de un solo paso: vale entero
    assert toca("limpieza.py", (5, 5)) == (["cleaning", "cleaning.format"], [])      # dentro de `limpiar`: ese paso y su desglose, no la decision
    assert toca("limpieza.py", (11, 11)) == (["valid"], [])
    assert toca("limpieza.py", (18, 18)) == ([], ["limpieza.py"])                    # de varios pasos y de ninguna funcion: se dice, no se adivina
    assert toca("limpieza.py")[0] == ["cleaning", "valid", "cleaning.dedupe", "cleaning.format"]   # borrado: todos
    assert toca("correo/plantilla.py", (1, 1)) == (["mail"], [])
    assert toca("nuevo.py", (1, 1)) == ([], ["nuevo.py"]) and toca("README.md", (1, 1)) == ([], []) and toca("tests/test_x.py", (1, 1)) == ([], [])
    assert M.pasos_tocados(m, {"otro": {"scraper.py": [(1, 1)]}}) == ([], ["scraper.py"])        # el mismo nombre en otro repo no cuenta


def test_camino_siguientes_y_ciclos():
    m = ejemplo()
    assert M.orden(m) == ["start", "scraping", "cleaning", "valid", "db", "mail"]
    assert M.camino(m, ["cleaning", "scraping"]) == "Scraping → Cleaning" and M.siguientes(m, ["cleaning"]) == ["valid"]


def test_mermaid_con_subgrafo_formas_y_texto_escapado():
    m = ejemplo()
    m["steps"][1]["name"] = 'Read "x" [y]'
    t = M.a_mermaid(m, ["db"])
    assert 'subgraph n_cleaning["Cleaning"]' in t and 'n_valid -->|"Yes"| n_db' in t and 'n_valid{"Valid"}' in t and 'n_db[("Db")]' in t
    assert "Read 'x' 'y'" in t and "class n_db touched" in t


# ---------------------------------------------------------------- con git de verdad
def cartografo_falso(monkeypatch, mapa=None, ops=None, escribe=None, usd=0.05, falla=False):
    """El agente de trabajo escribe; el que dibuja devuelve `mapa` u `ops`. Devuelve las llamadas del que dibuja."""
    dibujos = []

    def a(cfg, pol, prompt, *, esquema, sistema, cwd, usd_max, timeout, herramientas=True, **k):
        if sistema is C.SISTEMA:
            dibujos.append({"prompt": prompt, "ops": esquema is ESQUEMA_MAPA_OPS, "usd": usd_max, "pol": pol, "cwd": Path(cwd), "ve": sorted(x.name for x in Path(cwd).iterdir())})
            if falla:
                raise RuntimeError("se rompio el cartografo")
            datos = ops if esquema is ESQUEMA_MAPA_OPS else mapa
            return Salida(datos=datos, usd=usd, tokens=5, error=None if datos else "no answer")
        if esquema is ESQUEMA_PLAN:
            return Salida(datos={"decision": "simple", "resumen": "x"}, usd=0.0)
        assert esquema is ESQUEMA_RESULTADO
        (escribe or (lambda c: (c / "limpieza.py").write_text(LIMPIEZA.replace("y = x", "y = x.strip()"))))(cwd)
        return Salida(datos={"estado": "hecha", "mensaje": "hecho", "avance": True}, usd=0.1, tokens=10)
    monkeypatch.setattr(flujo, "agente", a)
    return dibujos


@pytest.fixture
def programa(mundo):  # noqa: F811
    r = mundo["remoto"]
    (r / "limpieza.py").write_text(LIMPIEZA)
    (r / "scraper.py").write_text("def leer():\n    pass\n")
    (r / "db.py").write_text("x = 1\n")
    (r / "correo").mkdir()
    (r / "correo" / "enviar.py").write_text("def enviar():\n    pass\n")
    sh(["add", "."], r)
    sh(["commit", "-m", "programa"], r)
    return mundo


def guardar(mundo, m=None, **k):  # noqa: F811
    m = m or ejemplo()
    C._modificar(mundo["cfg"].workdir, "web", lambda d: d.update(m, **k))


def mapa_de(mundo):  # noqa: F811
    return C.leer(mundo["cfg"].workdir, "web")


OPS = {"summary": "Now it trims the text.", "ops": [{"op": "step", "id": "cleaning", "note": "Trims and formats"}, {"op": "step", "id": "alert", "name": "Alert", "kind": "external", "note": "", "anchors": []},
                                                  {"op": "edge", "from": "db", "to": "alert"}]}


def test_la_primera_entrega_dibuja_el_mapa_y_luego_lo_actualiza(programa, monkeypatch):
    crudo = {"steps": [{"id": "a", "name": "Leer", "kind": "step", "note": "", "anchors": [{"repo": "web", "file": "scraper.py", "symbol": "leer"}, {"repo": "web", "file": "no-existe.py"}]},
                       {"id": "b", "name": "Limpiar", "kind": "step", "note": "", "anchors": [{"repo": "web", "file": "limpieza.py", "symbol": "limpiar"}]}], "edges": [{"from": "a", "to": "b"}]}
    dib = cartografo_falso(monkeypatch, mapa=crudo, ops={"summary": "Quita espacios", "ops": []})
    api = correr(programa, tarea("[web] #s Limpiar espacios"))
    d = mapa_de(programa)
    assert api.resultados[0][1]["estado"] == "hecha" and [x["ops"] for x in dib] == [False, True]
    assert d["steps"][0]["anchors"] == [{"repo": "web", "file": "scraper.py", "symbol": "leer", "line": 1}]             # el archivo inventado se cae; el simbolo trae su linea
    it = d["runs"][0]
    assert it["touched"] == ["b"] and it["state"] == "open" and it["summary"] == "Quita espacios" and it["prs"][0]["url"].endswith("/pull/1")
    assert dib[0]["pol"].herramientas == C.SOLO_LECTURA and dib[0]["pol"].bash == () and dib[0]["pol"].servidores_mcp == {}
    assert dib[0]["usd"] <= C.USD_CREAR and dib[1]["usd"] <= C.USD_ACTUALIZAR and "Limpiar espacios" in dib[0]["prompt"]
    assert not dib[0]["cwd"].exists() and not dib[1]["cwd"].exists()                                                  # los worktrees de lectura no quedan tirados


def test_el_cambio_de_un_pr_queda_pendiente_se_aplica_al_fusionar_y_se_descarta_al_cerrar(programa, monkeypatch):
    p = proyectos.cargar_proyectos(programa["cfg"].config_dir, programa["cfg"].ajustes_dir)["web"]
    for fin, queda in (("merged", True), ("closed", False)):
        guardar(programa, runs=[], stale=["cleaning"])
        cartografo_falso(monkeypatch, ops=OPS)
        correr(programa, tarea("[web] #s Limpiar", i=f"T-{fin}"))
        d = mapa_de(programa)
        assert d["steps"] == ejemplo()["steps"] and len(d["runs"][0]["ops"]) == 3 and d["runs"][0]["touched"] == ["cleaning", "cleaning.format"]
        assert C.consolidar(programa["cfg"], p, "t", lambda u, tk: {"state": "draft"}) is False
        assert C.consolidar(programa["cfg"], p, "t", lambda u, tk: {"state": fin}) is True
        d = mapa_de(programa)
        assert (M.buscar(d, "alert") is not None) is queda and d["runs"][0]["state"] == fin
        assert d["stale"] == ([] if queda else ["cleaning"])


def test_un_fallo_del_cartografo_no_afecta_la_entrega(programa, monkeypatch):
    guardar(programa)
    cartografo_falso(monkeypatch, falla=True)
    api = correr(programa, tarea("[web] #s Limpiar"))
    assert len(api.resultados) == 1 and api.resultados[0][1]["estado"] == "hecha" and len(programa["prs"]) == 1
    assert mapa_de(programa)["steps"] == ejemplo()["steps"]


def test_sin_respuesta_o_sin_presupuesto_los_pasos_quedan_marcados(programa, monkeypatch):
    guardar(programa)
    cartografo_falso(monkeypatch, ops=None)
    correr(programa, tarea("[web] #s Limpiar"))
    it = mapa_de(programa)["runs"][0]
    assert it["touched"] == ["cleaning", "cleaning.format"] and it["updated"] is False and it["reason"]
    p = proyectos.cargar_proyectos(programa["cfg"].config_dir, programa["cfg"].ajustes_dir)["web"]
    C.consolidar(programa["cfg"], p, "t", lambda u, tk: {"state": "merged"})
    assert mapa_de(programa)["stale"] == ["cleaning", "cleaning.format"]                              # se fusiono algo que el mapa no cuenta


def test_si_solo_cambian_documentos_no_se_llama_al_agente(programa, monkeypatch):
    guardar(programa)
    dib = cartografo_falso(monkeypatch, ops=OPS, escribe=lambda c: (c / "README.md").write_text("otra cosa\n"))
    correr(programa, tarea("[web] #s Documentar"))
    assert dib == [] and mapa_de(programa)["runs"][0]["touched"] == [] and mapa_de(programa)["runs"][0]["updated"] is True


def test_si_fallan_las_comprobaciones_los_pasos_quedan_en_rojo_sin_gastar(programa, monkeypatch):
    guardar(programa)
    aj = programa["cfg"].ajustes_dir / "proyectos.json"
    aj.write_text(json.dumps({"proyectos": [{"id": "web", "repo": "u/web", "validar": ["false"]}]}))
    dib = cartografo_falso(monkeypatch, ops=OPS)
    api = correr(programa, tarea("[web] #xs Limpiar"))
    it = mapa_de(programa)["runs"][0]
    assert api.resultados[0][1]["estado"] == "espera_usuario" and dib == []
    assert it["state"] == "failed" and it["touched"] == ["cleaning", "cleaning.format"] and it["prs"] == []


def test_lo_que_cambia_por_fuera_queda_como_posiblemente_desactualizado(programa):
    cfg, r = programa["cfg"], programa["remoto"]
    p = proyectos.cargar_proyectos(cfg.config_dir, cfg.ajustes_dir)["web"]
    clon = repos.asegurar_clon(cfg.repos_dir, p)
    guardar(programa, commits={"web": repos.git(["rev-parse", "origin/main"], clon)},
            runs=[{"task": "T9", "state": "merged", "prs": [{"url": "https://github.com/u/web/pull/7", "repo": "web", "state": "merged"}], "touched": [], "ops": []}])
    traer = lambda v: repos.asegurar_clon(cfg.repos_dir, v)  # noqa: E731
    assert C.deriva(cfg, p, traer) is False
    for f, asunto in (("db.py", "Del agente (#7)"), ("scraper.py", "A mano (#8)")):
        (r / f).write_text("x = 2\n")
        sh(["commit", "-am", asunto], r)
    assert C.deriva(cfg, p, traer) is True and mapa_de(programa)["stale"] == ["scraping"]
    assert C.deriva(cfg, p, traer) is False


def test_el_historial_sale_de_git_sin_duplicar_lo_del_agente(programa):
    cfg, r = programa["cfg"], programa["remoto"]
    p = proyectos.cargar_proyectos(cfg.config_dir, cfg.ajustes_dir)["web"]
    sh(["checkout", "-b", "claude/t1"], r)
    (r / "db.py").write_text("x = 3\n")
    sh(["commit", "-am", "guardar"], r)
    sh(["checkout", "main"], r)
    sh(["merge", "--no-ff", "claude/t1", "-m", "Merge pull request #4 from u/claude/t1", "-m", "Guardar mejor"], r)
    for f, asunto in (("scraper.py", "claude: [web] #s Leer mejor (#5)"), ("limpieza.py", "Limpiar (#6)"), ("nuevo.py", "Directo a la rama"), ("README.md", "solo documentos")):
        (r / f).write_text("def leer():\n    return 1\n")
        sh(["add", "."], r)
        sh(["commit", "-m", asunto], r)
    repos.asegurar_clon(cfg.repos_dir, p)
    guardar(programa, runs=[{"id": "T9", "task": "T9", "title": "Limpiar", "date": "2026-01-01T00:00:00", "state": "merged", "touched": ["cleaning"], "outside": [], "ops": [], "updated": True,
                             "prs": [{"url": "https://github.com/u/web/pull/6", "repo": "web", "state": "merged"}]}])
    assert C.historial(cfg, p) is True and C.historial(cfg, p) is False                       # sin commits nuevos no se rehace
    h = {x["title"]: x for x in mapa_de(programa)["history"]["runs"]}
    assert h["Guardar mejor"]["touched"] == ["db"] and h["Guardar mejor"]["by"] == "agent" and h["Guardar mejor"]["prs"][0]["url"].endswith("/pull/4")
    assert h["Leer mejor"]["touched"] == ["scraping"] and h["Leer mejor"]["by"] == "agent" and h["Limpiar"]["by"] == "hand"
    assert h["Directo a la rama"]["outside"] == ["nuevo.py"] and "solo documentos" not in h
    from agente import mapa_api
    v = mapa_api.vista(cfg.ajustes_dir, cfg.workdir, p)
    assert [x["title"] for x in v["runs"]].count("Limpiar") == 1 and v["runs"][0]["task"] == "T9" and next(x for x in v["runs"] if x["title"] == "Leer mejor")["path"] == "Scraping"


def test_la_correccion_de_una_persona_sobrevive_a_redibujar(programa, monkeypatch):
    cfg = programa["cfg"]
    p = proyectos.cargar_proyectos(cfg.config_dir, cfg.ajustes_dir)["web"]
    guardar(programa, stale=["db"])
    from agente import mapa_api
    mapa_api.corregir(cfg.ajustes_dir, cfg.workdir, p, {"ops": [{"op": "remove_edge", "from": "valid", "to": "scraping"}, {"op": "step", "id": "db", "name": "Warehouse"}]}, "teo")
    crudo = {"steps": [{"id": s["id"], "name": s["name"], "kind": s["kind"], "note": "", "anchors": s["anchors"]} for s in ejemplo()["steps"]], "edges": ejemplo()["edges"]}
    dib = cartografo_falso(monkeypatch, mapa=crudo)
    s, d = C.crear(cfg, POL, p, flujo.agente, 0.6)
    assert "Warehouse" in dib[0]["prompt"] and d["stale"] == [] and "cleaning" in d["detail"]                     # el desglose de un paso que sigue igual no se pierde
    v = mapa_api.vista(cfg.ajustes_dir, cfg.workdir, p)
    assert M.nombre(v, "db") == "Warehouse" and not any(e["from"] == "valid" and e["to"] == "scraping" for e in v["edges"])
    assert v["corrections"][0]["changes"] == ["Disconnect “Valid” → “Scraping”", "Rename “Db” to “Warehouse”"] and v["corrections"][0]["by"] == "teo"
    mapa_api.corregir(cfg.ajustes_dir, cfg.workdir, p, {"undo": True}, "teo")
    assert M.nombre(mapa_api.vista(cfg.ajustes_dir, cfg.workdir, p), "db") == "Db"


# ---------------------------------------------------------------- pedidos de la interfaz
class ApiCorrida:
    def __init__(self, tope=False):
        self.tope, self.cierres = tope, []

    def iniciar_corrida(self, disparador):
        if self.tope:
            raise TopeAgotado("tope de tokens por dia alcanzado")
        return {"corrida_id": "c1", "usd_corrida": 1.0}

    def cerrar_corrida(self, cid, **k):
        self.cierres.append(k)


def test_desmenuzar_un_paso_suma_al_gasto_y_solo_toca_ese(programa, monkeypatch):
    guardar(programa)
    det = {"steps": [{"id": "open", "name": "Abrir", "kind": "step", "note": "", "anchors": [{"repo": "", "file": "scraper.py", "symbol": "leer"}]}, {"id": "parse", "name": "Leer", "kind": "step", "note": "", "anchors": []}],
           "edges": [{"from": "open", "to": "parse"}]}
    cartografo_falso(monkeypatch, mapa=det)
    api = ApiCorrida()
    C.atender(programa["cfg"], api, POL, "p1", {"flow": "expand", "project": "web", "step": "scraping"})
    d = mapa_de(programa)
    assert [s["id"] for s in d["detail"]["scraping"]["steps"]] == ["scraping.open", "scraping.parse"] and d["steps"] == ejemplo()["steps"]
    assert d["job"]["state"] == "done" and api.cierres[0]["usd"] == 0.05 and api.cierres[0]["estado"] == "ok"
    C.atender(programa["cfg"], api, POL, "p2", {"flow": "expand", "project": "web", "step": "nada"})
    assert mapa_de(programa)["job"]["state"] == "error" and "general map" in mapa_de(programa)["job"]["error"]
    C.atender(programa["cfg"], ApiCorrida(tope=True), POL, "p3", {"flow": "build", "project": "web"})
    assert "limit" in mapa_de(programa)["job"]["error"]


def test_el_programador_atiende_el_pedido_una_sola_vez(programa, monkeypatch):
    vistos = []
    monkeypatch.setattr(C, "atender", lambda cfg, api, pol, pid, ped: vistos.append((pid, ped["flow"], ped["project"])))
    pid = declaracion.pedir_mapa(programa["cfg"].ajustes_dir, "build", "web")

    class Api:
        def config(self): return {"config": {"horarios": []}, "permitido": True}
        def pedido(self): return False
    programador.bucle_jobs(programa["cfg"], Api(), POL, dormir=lambda s: None, vueltas=2)
    assert vistos == [(pid, "build", "web")]


@pytest.fixture
def srv(tmp_path):
    aj = tmp_path / "aj"
    aj.mkdir()
    (aj / "proyectos.json").write_text(json.dumps({"proyectos": [{"id": "web", "repo": "u/web"}]}))
    escribir = C._modificar(tmp_path / "work", "web", lambda d: d.update(ejemplo(), runs=[C._iteracion({"id": "T1", "titulo": "[web] #s Trim"}, "open", ["cleaning"], ["x.py"], ops=OPS["ops"])]))
    assert escribir
    s = ajustes.servir(0, aj, {"VOLUMES_DIR": str(tmp_path / "vol"), "WORKDIR": str(tmp_path / "work")}, Path(__file__).resolve().parents[1] / "config")
    threading.Thread(target=s.serve_forever, daemon=True).start()
    yield httpx.Client(base_url=f"http://127.0.0.1:{s.server_address[1]}", timeout=5), aj, tmp_path / "work"
    s.shutdown()


def test_la_vista_marca_lo_pendiente_y_resume_la_iteracion(srv):
    c, _, _ = srv
    v = c.get("/projects/web/flow").json()
    por = {s["id"]: s for s in v["steps"]}
    assert v["exists"] and por["alert"]["change"] == "new" and por["cleaning"]["change"] == "changed" and "change" not in por["db"]
    it = v["runs"][0]
    assert it["title"] == "Trim" and it["path"] == "Cleaning" and it["next"] == ["valid"] and it["outside"] == ["x.py"] and "Add the step “Alert”" in it["changes"]
    assert v["repos"] == {"web": {"repo": "u/web", "ref": "main"}} and v["job"] is None and v["blocked"] is None
    assert c.get("/projects/nada/flow").status_code == 404


def test_pedir_dibujo_uno_a_la_vez_y_con_el_motivo_si_esta_bloqueado(srv):
    c, aj, work = srv
    assert c.post("/projects/web/flow/build", json={}).status_code == 403                               # exige la cabecera
    assert c.post("/projects/web/flow/expand", json={"step": "nada"}, headers=H).status_code == 400
    assert c.post("/projects/web/flow/expand", json={"step": "db"}, headers=H).status_code == 200
    j = c.get("/projects/web/flow").json()["job"]
    assert j["state"] == "queued" and j["step"] == "db"
    assert "already" in c.post("/projects/web/flow/build", json={}, headers=H).json()["detail"]
    (work / "jobs-estado.json").write_text(json.dumps({"atendidos": [j["id"]]}))
    C._modificar(work, "web", lambda d: d.update(job={"id": j["id"], "state": "running", "start": "2020-01-01T00:00:00"}))
    assert c.get("/projects/web/flow").json()["job"]["state"] == "error"                                # se corto a medias
    (aj / "agente-config.json").write_text(json.dumps({"activo": False}))
    assert c.get("/projects/web/flow").json()["blocked"]["reason"] == "The agent is paused."
    assert "paused" in c.post("/projects/web/flow/build", json={}, headers=H).json()["detail"]


def test_corregir_valida_y_no_toca_el_archivo_del_agente(srv):
    c, aj, work = srv
    antes = C.ruta(work, "web").read_text()
    for cuerpo in ({}, {"ops": []}, {"ops": [{"op": "edge", "from": "db", "to": "nada"}]}, {"undo": True}):
        assert c.post("/projects/web/flow/correct", json=cuerpo, headers=H).status_code == 400, cuerpo
    assert c.post("/projects/web/flow/correct", json={"ops": [{"op": "edge", "from": "start", "to": "db"}]}, headers=H).json()["corrections"] == 1
    assert any(e["from"] == "start" and e["to"] == "db" for e in c.get("/projects/web/flow").json()["edges"]) and C.ruta(work, "web").read_text() == antes


def test_pedir_el_cambio_crea_un_ticket_ubicado_en_el_codigo(srv, monkeypatch):
    c, _, _ = srv
    tickets = []
    monkeypatch.setattr(ajustes, "crear_solicitud", lambda d, env, s, p, cuerpo: tickets.append(cuerpo) or {"ok": True, "id": "T2"})
    assert c.post("/projects/web/flow/request", json={"step": "cleaning", "text": ""}, headers=H).status_code == 400
    assert c.post("/projects/web/flow/request", json={"step": "cleaning.format", "text": "It drops accents"}, headers=H).status_code == 200
    t = tickets[0]
    assert t["title"] == "Cleaning.Format: It drops accents" and "`limpieza.py` · `limpiar`" in t["text"] and "inside “Cleaning”" in t["text"] and t["state"] == "backlog" and t["repo"] == "web"
    ops = [{"op": "remove_edge", "from": "db", "to": "mail"}, {"op": "edge", "from": "valid", "to": "mail", "label": "Yes"}]
    assert c.post("/projects/web/flow/request", json={"ops": ops, "text": "Mail first", "state": "ready"}, headers=H).status_code == 200
    t = tickets[1]
    assert "- Connect “Valid” → “Mail” (Yes)" in t["text"] and len(t["text"]) <= 1500 and len(t["title"]) <= 140 and t["state"] == "ready"
    assert "Mail first" in t["text"]


def test_el_ticket_lleva_el_antes_y_el_despues_si_cabe(srv):
    from agente import mapa_api
    _, aj, work = srv
    p = proyectos.Proyecto("web", "u/web")
    t = mapa_api.ticket(aj, work, p, {"ops": [{"op": "edge", "from": "start", "to": "db"}]}, 6000)["text"]
    assert t.index("**Before**") < t.index("**After**") and t.count("```mermaid") == 2
    assert mapa_api.ticket(aj, work, p, {"ops": [{"op": "edge", "from": "start", "to": "db"}]}, 1500)["text"].count("```") % 2 == 0


def test_cada_paso_tiene_encargado_del_equipo_y_sobrevive_a_corregir(srv):
    c, aj, work = srv
    def poner(paso, quien):
        return c.post("/projects/web/flow/owner", json={"step": paso, "owner": quien}, headers=H)
    assert c.get("/projects/web/flow").json()["people"] == [] and poner("db", "ana").status_code == 400       # sin equipo no hay a quien poner
    (aj / "proyectos.json").write_text(json.dumps({"proyectos": [{"id": "web", "repo": "u/web", "equipos": ["datos"]}]}))
    (aj / "equipos.json").write_text(json.dumps({"yo": "ana", "personas": [{"login": x, "nombre": x.title()} for x in ("ana", "bruno", "vera")],
        "equipos": [{"id": "datos", "nombre": "Datos", "miembros": [{"login": "ana", "rol": "lead"}, {"login": "bruno", "rol": "dev"}, {"login": "vera", "rol": "viewer"}]}]}))
    assert [x["login"] for x in c.get("/projects/web/flow").json()["people"]] == ["ana", "bruno"]
    assert poner("nada", "ana").status_code == 400 and poner("db", "vera").status_code == 400
    assert poner("db", "ana").status_code == 200 and poner("cleaning", "Bruno").status_code == 200
    assert c.post("/projects/web/flow/correct", json={"ops": [{"op": "edge", "from": "start", "to": "db"}]}, headers=H).status_code == 200
    v = c.get("/projects/web/flow").json()["owners"]
    assert v["db"] == "ana" and v["cleaning"] == v["cleaning.dedupe"] == "bruno" and "start" not in v          # lo de adentro hereda
    por = {x["login"]: [s["step"] for s in x["steps"]] for x in c.get("/team?scope=datos").json()["people"]}
    assert por["ana"] == ["db"] and por["bruno"] == ["cleaning"]
    assert poner("db", "").status_code == 200 and "db" not in c.get("/projects/web/flow").json()["owners"]


def test_los_hilos_dicen_de_quien_son(srv):
    """Sin `owner`, «Only my threads» escondia todos los tickets cuando hay equipos."""
    c, aj, work = srv
    (aj / "proyectos.json").write_text(json.dumps({"proyectos": [{"id": "web", "repo": "u/web", "equipos": ["datos"]}]}))
    (aj / "equipos.json").write_text(json.dumps({"yo": "ana", "personas": [{"login": "ana", "nombre": "Ana"}], "equipos": [{"id": "datos", "nombre": "Datos", "miembros": [{"login": "ana", "rol": "lead"}]}]}))
    (aj / "fuentes.json").write_text(json.dumps({"fuentes": [{"id": "gh", "tipo": "github_projects", "owner": "u", "numero": 1}]}))
    (work / "fuentes").mkdir()
    (work / "fuentes" / "gh.json").write_text(json.dumps({"tareas": {"gh-1": {"id": "gh-1", "titulo": "[web] Trim", "estado": "nueva", "estado_nombre": "Ready", "estado_tablero": "ready", "creado": "2026-01-01T00:00:00",
        "actualizado": "2026-01-01T00:00:00", "url": "https://github.com/u/web/issues/1", "owner": "ana", "asignados": ["ana"]}}, "mensajes": {}}))
    r = c.get("/projects/web/requests").json()["requests"]
    assert [(x["owner"], x["owner_name"]) for x in r] == [("ana", "Ana")]


def _con_areas(n=2, por=3):
    pasos = [{"id": f"a{i}-{k}", "area": f"a{i}", "name": f"Paso {i}.{k}", "kind": "step", "note": "", "anchors": []} for i in range(n) for k in range(por)]
    return {"areas": [{"id": f"a{i}", "name": f"Area {i}", "note": ""} for i in range(n)], "steps": pasos, "edges": [{"from": "a0-0", "to": "a0-1", "label": ""}, {"from": "a0-1", "to": "a1-0", "label": ""}], "detail": {}}


def test_con_areas_el_tope_es_por_area():
    M.validar(_con_areas(12, M.TOPE))                                      # 108 pasos en total, ninguna area pasada
    with pytest.raises(M.ErrorMapa):
        M.validar(_con_areas(2, M.TOPE + 1))
    with pytest.raises(M.ErrorMapa):
        M.validar(_con_areas(M.TOPE_AREAS + 1, 1))


def test_un_paso_nuevo_dice_su_area_y_las_areas_no_se_pierden():
    m = _con_areas()
    n = M.aplicar(m, [{"op": "step", "id": "nuevo", "area": "a1", "name": "Nuevo"}])
    assert n["areas"] == m["areas"] and n["steps"][-1]["area"] == "a1"
    assert M.describir(m, [{"op": "step", "id": "nuevo", "area": "a1", "name": "Nuevo"}]) == ["Add the step “Nuevo” in Area 1"]
    for mala in ({}, {"area": "otra"}):
        with pytest.raises(M.ErrorMapa):
            M.aplicar(m, [{"op": "step", "id": "x", "name": "X", **mala}])


def test_el_ticket_solo_lleva_el_dibujo_de_las_areas_que_toca():
    m = _con_areas(6, 5)
    r = M.recortar(m, ["a0-1"])
    assert {p["area"] for p in r["steps"]} == {"a0"} and r["edges"] == [{"from": "a0-0", "to": "a0-1", "label": ""}]
    sin = {k: v for k, v in m.items() if k != "areas"}
    assert M.recortar(sin, ["a0-1"]) is sin


def test_el_proyecto_enorme_de_ejemplo_es_un_mapa_valido():
    from datetime import datetime, timezone

    from agente import demo_grande
    m, duenos = demo_grande.mapa(datetime.now(timezone.utc))
    M.validar(m)
    ids = {p["id"] for p in m["steps"]}
    assert len(m["areas"]) == 16 and len(ids) > 100 and set(duenos) == ids and len({a["repo"] for p in m["steps"] for a in p["anchors"]}) <= 8
    M.validar(M.aplicar(m, m["runs"][0]["ops"]), M.TOPE_PERSONA, M.TOPE_PERSONA)
