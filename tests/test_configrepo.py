"""`.memo-agente.yml`: la configuracion del proyecto como codigo (docs/ambientes.md)."""
import base64
import json

import httpx
import pytest

from agente import configrepo, proyectos, validacion

YML = """
version: 1
proyecto:
  talla_minima: s
flujo:
  - ambiente: dev
    rama: dev
    auto_merge: true
    auto_validate: true
    validar: ["ruff check ."]
    pipelines:
      - workflow: ci.yml
        al: promover
  - ambiente: pruebas
    rama: {web: develop, api: staging}
    auto_merge: true
  - ambiente: prod
    rama: main
    auto_merge: true
repos:
  web:
    validar: ["npm test"]
validaciones:
  max_lineas: 800
  archivos_prohibidos: ["migrations/*"]
"""
ALIASES = ("web", "api")


def _proyecto_json(**extra):
    return {"id": "fime", "repos": [{"alias": "web", "repo": "u/web", "ramas": [{"rama": "main", "auto_merge": False}], "validar": ["old cmd"]},
                                    {"alias": "api", "repo": "u/api", "rama_base": "main"}], "talla": "xs", "max_agentes": 2,
            "config": {"repo": "web", "path": ".memo-agente.yml"}, **extra}


def _montar(tmp_path, texto=YML, **extra):
    aj, w = tmp_path / "aj", tmp_path / "w"
    aj.mkdir()
    (aj / "proyectos.json").write_text(json.dumps({"proyectos": [_proyecto_json(**extra)]}))
    res = configrepo.parsear(texto, ALIASES)
    configrepo.escribir_cache(w, "fime", {"estado": "ok", "datos": res.datos, "leido": "2026-12-15T00:00:00Z"})
    return aj, w, res


def test_un_yaml_valido_se_normaliza_por_repo_y_marca_lo_que_manda():
    r = configrepo.parsear(YML, ALIASES)
    assert r.ok and not r.errores
    web = r.datos["repos"]["web"]["ramas"]
    api = r.datos["repos"]["api"]["ramas"]
    assert [x["rama"] for x in web] == ["dev", "develop", "main"] and [x["rama"] for x in api] == ["dev", "staging", "main"]     # `rama` por repo
    assert web[0]["auto_validate"] is True and web[0]["pipelines"][0] == {"workflow": "ci.yml", "al": "promover", "requerido": True, "inputs": {}, "ref": ""}
    assert web[-1]["autorizacion"] == "persona" and web[-1]["auto_merge"] is False                                            # produccion: siempre una persona
    assert any("production never merges" in a for a in r.avisos) and any("authorization" in a for a in r.avisos)
    assert r.datos["auto_validate"] is True and r.datos["proyecto"] == {"talla_minima": "s"} and r.datos["validaciones"]["max_lineas"] == 800
    assert set(r.datos["origen"]) >= {"flujo", "validar", "validaciones", "talla_minima", "auto_validate"}


@pytest.mark.parametrize("texto,motivo", [
    ("flujo: [", "line"),                                                         # YAML roto: con linea y columna
    ("- a\n- b", "must be a mapping"),
    ("version: 2", "only version 1"),
    ("flujo: []", "list of environments"),
    ("flujo:\n  - ambiente: dev\n    rama: ../x", "invalid branch"),
    ("flujo:\n  - {ambiente: dev, rama: a}\n  - {ambiente: dev, rama: b}", "repeated"),
    ("flujo:\n  - {rama: a}\n  - {rama: a}", "repeats a branch"),
    ("flujo:\n  - {ambiente: dev, rama: a, pipelines: [{workflow: 'x; rm'}]}", "workflow file"),
    ("flujo:\n  - {ambiente: dev, rama: a, pipelines: [{workflow: ci.yml, al: nunca}]}", "must be one of"),
    ("validaciones:\n  max_lineas: 5", "50 to 20000"),
    ("proyecto:\n  talla: xl", "xs, s, m or l"),
])
def test_errores_con_la_ruta_del_campo(texto, motivo):
    r = configrepo.parsear(texto, ALIASES)
    assert not r.ok and any(motivo in e for e in r.errores), r.errores


def test_claves_desconocidas_son_aviso_no_error():
    r = configrepo.parsear("version: 1\nfoo: 1\nflujo:\n  - {rama: dev, ambiente: dev, color: red}", ALIASES)
    assert r.ok and any("foo" in a for a in r.avisos) and any("color" in a for a in r.avisos)


def test_el_yaml_manda_por_campo_y_lo_que_no_define_sigue_en_los_ajustes(tmp_path):
    aj, w, _ = _montar(tmp_path)
    ps = proyectos.cargar_proyectos(tmp_path / "cfg", aj, w)
    p = ps["fime"]
    web, api = p.repos
    assert [b.nombre for b in web.cadena] == ["dev", "develop", "main"] and [b.nombre for b in api.cadena] == ["dev", "staging", "main"]
    assert web.cadena[0].auto_merge and web.cadena[0].ambiente == "dev" and web.cadena[-1].autorizacion == "persona"
    assert web.validar == ("npm test", "ruff check .")                                         # los del repo + los de entrada del primer ambiente
    assert api.validar == ("ruff check .",)                                                    # el YAML no define `validar` de api, pero los de entrada del primer ambiente le aplican
    assert p.auto_validate is True and p.talla_minima == "s" and p.max_agentes == 2             # max_agentes no lo define el YAML: queda el de los ajustes
    assert p.max_lineas == 800 and p.prohibidos_extra == ("migrations/*",) and "flujo" in p.origen
    assert (p.config_repo, p.config_path) == ("web", ".memo-agente.yml")
    crudo = proyectos.cargar_proyectos(tmp_path / "cfg", aj, w, sin_yaml=True)["fime"]          # los ajustes tal cual, sin lo del YAML
    assert [b.nombre for b in crudo.repos[0].cadena] == ["main"] and crudo.origen == ()


def test_sin_cache_o_sin_puntero_no_hay_superposicion(tmp_path):
    aj, w, _ = _montar(tmp_path)
    configrepo.ruta_cache(w, "fime").unlink()
    assert proyectos.cargar_proyectos(tmp_path / "cfg", aj, w)["fime"].origen == ()
    (aj / "proyectos.json").write_text(json.dumps({"proyectos": [{k: v for k, v in _proyecto_json().items() if k != "config"}]}))
    configrepo.escribir_cache(w, "fime", {"estado": "ok", "datos": configrepo.parsear(YML, ALIASES).datos})
    assert proyectos.cargar_proyectos(tmp_path / "cfg", aj, w)["fime"].origen == ()             # sin puntero, el archivo no se usa


def test_guardar_no_hornea_lo_del_yaml_en_los_ajustes(tmp_path, monkeypatch):
    aj, w, _ = _montar(tmp_path)
    p = proyectos.cargar_proyectos(tmp_path / "cfg", aj, w)["fime"]
    monkeypatch.setenv("WORKDIR", str(w))
    proyectos.guardar(tmp_path / "cfg", aj, "fime", {**proyectos._a_dict(p), "max_agentes": 3})
    guardado = json.loads((aj / "proyectos.json").read_text())["proyectos"][0]
    assert guardado["max_agentes"] == 3 and guardado["repos"][0]["ramas"] == [{"rama": "main", "auto_merge": False}] and "origen" not in guardado    # el JSON sigue siendo lo suyo
    assert guardado["repos"][0]["validar"] == ["old cmd"] and guardado["auto_validate"] is False and guardado["talla_minima"] == "xs"


def test_la_interfaz_no_puede_cambiar_lo_que_manda_el_yaml(tmp_path):
    aj, w, _ = _montar(tmp_path)
    p = proyectos.cargar_proyectos(tmp_path / "cfg", aj, w)["fime"]
    igual = proyectos._a_dict(p)
    assert proyectos.choca_con_yaml(tmp_path / "cfg", aj, "fime", igual, w) == []                # lo mismo que ya hay: no choca
    cambiado = json.loads(json.dumps(igual))
    cambiado["repos"][0]["ramas"][0]["auto_merge"] = False
    cambiado["auto_validate"] = False
    assert proyectos.choca_con_yaml(tmp_path / "cfg", aj, "fime", cambiado, w) == ["flujo", "auto_validate"]
    libre = json.loads(json.dumps(igual))
    libre["max_agentes"] = 5                                                                     # un campo que el YAML no posee se puede cambiar
    assert proyectos.choca_con_yaml(tmp_path / "cfg", aj, "fime", libre, w) == []


# ------------------------------------------------------------------ lectura desde GitHub
def _gh(estado=200, texto=YML, etag='"e1"', capturar=None):
    def h(req):
        if capturar is not None:
            capturar.append((str(req.url), req.headers.get("if-none-match")))
        if estado == 200:
            return httpx.Response(200, json={"type": "file", "sha": "abcdef1234", "content": base64.b64encode(texto.encode()).decode()}, headers={"etag": etag})
        return httpx.Response(estado, json={})
    return httpx.Client(transport=httpx.MockTransport(h))


def test_bajar_lee_de_la_rama_de_entrada_valida_y_guarda_la_cache(tmp_path):
    vistos = []
    c = configrepo.bajar(tmp_path, "fime", "u/web", "dev", ".memo-agente.yml", ALIASES, "tk", _gh(capturar=vistos))
    assert c["estado"] == "ok" and c["sha"] == "abcdef1234" and c["datos"]["origen"] and "ref=dev" in vistos[0][0] and "/u/web/contents/.memo-agente.yml" in vistos[0][0]
    assert configrepo.leer_cache(tmp_path, "fime")["texto"] == YML
    configrepo.bajar(tmp_path, "fime", "u/web", "dev", ".memo-agente.yml", ALIASES, "tk", _gh(capturar=vistos))
    assert vistos[1][1] == '"e1"'                                                                # la segunda vez pregunta con el ETag


def test_si_el_archivo_se_rompe_se_conserva_la_ultima_version_buena(tmp_path):
    configrepo.bajar(tmp_path, "fime", "u/web", "dev", ".memo-agente.yml", ALIASES, "tk", _gh())
    c = configrepo.bajar(tmp_path, "fime", "u/web", "dev", ".memo-agente.yml", ALIASES, "tk", _gh(texto="flujo: [", etag='"e2"'))
    assert c["estado"] == "invalid" and c["errores"] and c["datos"]["repos"]["web"]["ramas"]      # los datos buenos siguen ahi


@pytest.mark.parametrize("codigo,estado", [(404, "missing"), (403, "error"), (500, "error")])
def test_bajar_distingue_sin_archivo_de_errores(tmp_path, codigo, estado):
    c = configrepo.bajar(tmp_path, "fime", "u/web", "dev", ".memo-agente.yml", ALIASES, "tk", _gh(codigo))
    assert c["estado"] == estado
    assert configrepo.bajar(tmp_path, "x", "u/web", "dev", ".memo-agente.yml", ALIASES, "", _gh())["estado"] == "error"        # sin token: dice por que


def test_un_ruta_con_trucos_no_se_lee(tmp_path):
    c = configrepo.bajar(tmp_path, "fime", "u/web", "dev", "../../etc/passwd", ALIASES, "tk", _gh())
    assert c["estado"] == "error"


# ------------------------------------------------------------------ el agente no edita sus propias reglas
def test_el_archivo_de_configuracion_y_los_patrones_del_yaml_son_archivos_prohibidos():
    assert validacion.archivos_prohibidos(["src/a.py", ".memo-agente.yml"]) == [".memo-agente.yml"]
    assert validacion.archivos_prohibidos(["a/b/.memo-agente.yml"]) == ["a/b/.memo-agente.yml"]
    assert validacion.archivos_prohibidos(["migrations/001.sql", "src/a.py"], ("migrations/*",)) == ["migrations/001.sql"]       # se SUMAN
    assert validacion.archivos_prohibidos([".env"], ("migrations/*",)) == [".env"]                                              # y no quitan los de siempre


def test_sincronizar_recorre_los_proyectos_que_usan_el_archivo(tmp_path):
    aj, w, _ = _montar(tmp_path)
    ps = proyectos.cargar_proyectos(tmp_path / "cfg", aj, w, sin_yaml=True)
    visto = []
    out = configrepo.sincronizar(w, ps, lambda p: visto.append(p.id) or "tk", _gh())
    assert list(out) == ["fime"] and out["fime"]["estado"] == "ok" and visto == ["fime"]
    ps2 = {"otro": proyectos._proyecto({"id": "otro", "repo": "u/otro"})}
    assert configrepo.sincronizar(w, ps2, lambda p: "tk", _gh()) == {}                          # sin puntero no se lee nada


# ------------------------------------------------------------------ editor: plantilla, validacion y PR propuesto
def test_la_plantilla_desde_los_ajustes_es_un_yaml_valido_y_equivalente(tmp_path):
    aj, w, _ = _montar(tmp_path)
    crudo = proyectos.cargar_proyectos(tmp_path / "cfg", aj, w, sin_yaml=True)["fime"]
    texto = configrepo.plantilla_desde(crudo)
    r = configrepo.parsear(texto, ALIASES)
    assert r.ok, (r.errores, texto)
    assert r.datos["repos"]["web"]["ramas"][0]["rama"] == "main" and "memo-agente" in texto.splitlines()[0]
    una = proyectos._proyecto({"id": "x", "repo": "u/x", "ramas": [{"rama": "dev", "auto_merge": True}, {"rama": "main"}], "auto_validate": True, "validar": ["pytest"]})
    t2 = configrepo.plantilla_desde(una)
    r2 = configrepo.parsear(t2, ("x",))
    assert r2.ok and [b["rama"] for b in r2.datos["repos"]["x"]["ramas"]] == ["dev", "main"] and r2.datos["auto_validate"] is True


def test_proponer_pr_crea_rama_escribe_el_archivo_y_abre_el_pull_request(tmp_path):
    visto = []

    def h(req):
        visto.append((req.method, req.url.path, json.loads(req.content) if req.content else None))
        if req.method == "GET" and "/git/ref/heads/dev" in req.url.path:
            return httpx.Response(200, json={"object": {"sha": "base123"}})
        if req.method == "POST" and req.url.path.endswith("/git/refs"):
            return httpx.Response(201, json={})
        if req.method == "GET" and "/contents/" in req.url.path:
            return httpx.Response(404, json={})
        if req.method == "PUT":
            return httpx.Response(201, json={})
        if req.url.path.endswith("/pulls"):
            return httpx.Response(201, json={"html_url": "https://github.com/u/web/pull/7", "number": 7})
        return httpx.Response(500, json={})
    r = configrepo.proponer_pr("u/web", "dev", ".memo-agente.yml", "version: 1\n", "tk", "", httpx.Client(transport=httpx.MockTransport(h)))
    assert r["number"] == 7 and r["branch"].startswith("memo-config/")
    metodos = [(m, p.split("/", 3)[-1] if "/repos/" in p else p) for m, p, _ in visto]
    assert visto[1][2]["sha"] == "base123" and visto[1][2]["ref"].startswith("refs/heads/memo-config/")
    put = next(b for m, _, b in visto if m == "PUT")
    assert base64.b64decode(put["content"]).decode() == "version: 1\n" and "sha" not in put and put["branch"] == r["branch"]       # archivo nuevo: sin sha
    pull = visto[-1][2]
    assert pull["base"] == "dev" and pull["head"] == r["branch"] and "never merged automatically" in pull["body"]
    assert not any(m == "PUT" and "/heads/dev" in p for m, p, _ in visto)                                                          # jamas escribe directo en la rama de entrada


def test_proponer_pr_sin_permiso_dice_por_que(tmp_path):
    from agente import repos
    def h(req):
        if req.method == "GET":
            return httpx.Response(200, json={"object": {"sha": "b"}})
        return httpx.Response(403, json={})
    with pytest.raises(repos.ErrorGit, match="write access"):
        configrepo.proponer_pr("u/web", "dev", ".memo-agente.yml", "version: 1\n", "tk", "", httpx.Client(transport=httpx.MockTransport(h)))
    with pytest.raises(repos.ErrorGit, match="no GitHub token|There is no GitHub token"):
        configrepo.proponer_pr("u/web", "dev", ".memo-agente.yml", "version: 1\n", "")
