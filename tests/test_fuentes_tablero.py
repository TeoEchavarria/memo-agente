"""GitHub Projects y Azure DevOps como fuentes, contra APIs simuladas (Azure solo se prueba asi: no hay organizacion real)."""
import base64
import json
import re

import httpx
import pytest

from agente import proyectos
from agente.config import Config
from agente.fuentes.azure_devops import AzureDevopsFuente
from agente.fuentes.base import ErrorFuente
from agente.fuentes.github_projects import GithubProjectsFuente
from agente.fuentes.local import Local


def cfg_de(tmp_path, conexiones):
    aj = tmp_path / "aj"
    aj.mkdir(parents=True)
    (aj / "conexiones.json").write_text(json.dumps(conexiones))
    (aj / "proyectos.json").write_text(json.dumps({"proyectos": [{"id": "fime", "repos": [{"repo": "u/fime"}, {"repo": "u/fime-backend", "alias": "backend"}]}]}))
    return Config(memo_url="", workdir=tmp_path / "w", ajustes_dir=aj, config_dir=tmp_path / "cfgvacio")


# ------------------------------------------------------------------ GitHub Projects
class ProyectoFalso:
    def __init__(self):
        self.items = {}
        self.n = 0
        self.reloj = 0
        self.llamadas = []
        self.rest_llamadas = []
        self.ramas = {"main"}
        self.ramas_creadas = []
        self.archivos = {}
        self.opciones = {"Ready": "o1", "In progress": "o2", "Needs info": "o3", "In review": "o4", "Done": "o5"}

    def item(self, titulo, repo="u/fime", estado="Ready", cuerpo="", tipo="Issue"):
        self.n += 1
        i = f"PVTI_{self.n}"
        self.items[i] = {"id": i, "estado": estado, "content": {"__typename": tipo, "id": f"I_{self.n}", "title": titulo, "body": cuerpo, "url": f"https://github.com/{repo}/issues/{self.n}",
                                                              "repository": {"nameWithOwner": repo}, "comments": {"nodes": []}, "state": "OPEN", "stateReason": None}}
        return i

    def tick(self):
        self.reloj += 1
        return f"2026-12-11T10:{self.reloj // 60:02d}:{self.reloj % 60:02d}Z"

    def comentar(self, i, texto, autor="teo", t=None):
        self.items[i]["content"]["comments"]["nodes"].append({"id": "c", "body": texto, "createdAt": t or self.tick(), "author": {"login": autor}})

    def rest(self, req):
        """La parte REST del fake (cerrar/reabrir issues...): {metodo, ruta, cuerpo} queda en `self.rest_llamadas`."""
        cuerpo = json.loads(req.content) if req.content else {}
        self.rest_llamadas.append((req.method, req.url.path, cuerpo))
        m = re.fullmatch(r"/repos/([^/]+/[^/]+)/issues/(\d+)", req.url.path)
        if m and req.method == "PATCH":
            i = next((i for i, x in self.items.items() if x["content"]["url"].endswith(f"/{m.group(1)}/issues/{m.group(2)}")), None)
            if i is None:
                return httpx.Response(404, json={})
            self.items[i]["content"]["state"] = "CLOSED" if cuerpo.get("state") == "closed" else "OPEN"
            self.items[i]["content"]["stateReason"] = (cuerpo.get("state_reason") or "").upper() or None
            return httpx.Response(200, json={"number": int(m.group(2))})
        if req.method == "GET" and re.fullmatch(r"/repos/[^/]+/[^/]+", req.url.path):
            return httpx.Response(200, json={"default_branch": "main", "private": getattr(self, "privado", False)})
        if req.method == "GET" and "/git/ref/heads/" in req.url.path:
            rama = req.url.path.rsplit("/", 1)[-1]
            return httpx.Response(200, json={"object": {"sha": "sha-" + rama}}) if rama in self.ramas else httpx.Response(404, json={})
        if req.method == "POST" and req.url.path.endswith("/git/refs"):
            self.ramas.add(cuerpo["ref"].rsplit("/", 1)[-1])
            self.ramas_creadas.append((cuerpo["ref"], cuerpo["sha"]))
            return httpx.Response(201, json={})
        if req.method == "PUT" and "/contents/" in req.url.path:
            self.archivos[req.url.path] = (cuerpo["branch"], base64.b64decode(cuerpo["content"]))
            return httpx.Response(201, json={})
        return httpx.Response(404, json={})

    def __call__(self, req):
        self.llamadas.append(req.headers["authorization"])
        if req.url.host == "api.github.com" and req.url.path.startswith("/repos/"):
            return self.rest(req)
        d = json.loads(req.content)
        q, v = d["query"], d["variables"]
        if "updateProjectV2ItemFieldValue" in q:
            nombre = next(k for k, o in self.opciones.items() if o == v["opcion"])
            self.items[v["item"]]["estado"] = nombre
            return httpx.Response(200, json={"data": {"updateProjectV2ItemFieldValue": {}}})
        if "addComment" in q:
            i = next(i for i, x in self.items.items() if x["content"]["id"] == v["id"])
            self.comentar(i, v["texto"], autor="teo")
            return httpx.Response(200, json={"data": {"addComment": {}}})
        nodos = [{"id": i, "fieldValueByName": {"name": x["estado"]}, "content": x["content"]} for i, x in self.items.items()]
        return httpx.Response(200, json={"data": {"user": {"projectV2": {"id": "P1", "fields": {"nodes": [{"id": "F1", "name": "Status", "options": [{"id": o, "name": n} for n, o in self.opciones.items()]}, {}]},
                                                                      "items": {"pageInfo": {"hasNextPage": False, "endCursor": None}, "nodes": nodos}}}}})


@pytest.fixture
def gh(tmp_path):
    p = ProyectoFalso()
    cfg = cfg_de(tmp_path, {"ghprojects": {"token": "ghp_classic12345"}})
    f = GithubProjectsFuente(cfg, {"id": "gh", "owner": "TeoEchavarria", "numero": 1}, Local(cfg.workdir, cfg.ajustes_dir), httpx.Client(transport=httpx.MockTransport(p)))
    return p, f


def test_github_solo_toma_lo_que_esta_en_listo_y_etiqueta_el_proyecto_y_el_repo(gh):
    p, f = gh
    a = p.item("Agregar endpoint", repo="u/fime-backend")
    b = p.item("Cambiar categorias", repo="u/fime")
    p.item("En curso de otro", estado="In progress")
    p.item("Repo no registrado", repo="u/otra-app")
    p.item("Ya lleva etiqueta", repo="u/fime", cuerpo="x").__class__
    pend = f.pendientes()
    assert [x["titulo"] for x in pend] == ["[fime][backend] Agregar endpoint", "[fime] Cambiar categorias", "[otra-app] Repo no registrado", "[fime] Ya lleva etiqueta"]
    assert all(x["id"].startswith("gh-PVTI_") and x["estado"] == "nueva" for x in pend) and set(p.llamadas) == {"Bearer ghp_classic12345"}


def test_github_resultado_comenta_y_mueve_la_tarjeta(gh):
    p, f = gh
    i = p.item("Cambiar categorias")
    (t,) = f.pendientes()
    f.resultado(t["id"], {"estado": "hecha", "mensaje": "Listo, PR abierto", "avance": True})
    assert p.items[i]["estado"] == "In review" and "[hecha]" in p.items[i]["content"]["comments"]["nodes"][-1]["body"] and "<!-- memo-agente -->" in p.items[i]["content"]["comments"]["nodes"][-1]["body"]
    assert f.pendientes() == []
    p.items[i]["estado"] = "Done"
    f.sincronizar()
    assert f.almacen.get(t["id"])["estado"] == "hecha"
    p.items[i]["estado"] = "Ready"                                           # lo devuelves a Ready: se reabre
    assert [x["id"] for x in f.pendientes()] == [t["id"]]


def test_al_empezar_a_trabajar_la_tarjeta_pasa_a_in_progress_tambien_si_ya_habias_contestado(gh):
    p, f = gh
    i = p.item("Cambiar categorias")
    (t,) = f.pendientes()
    f.iniciar(t["id"])
    assert p.items[i]["estado"] == "In progress" and f.almacen.get(t["id"])["estado_nombre"] == "In progress"
    f.resultado(t["id"], {"estado": "espera_usuario", "mensaje": "¿Que archivo?"})
    assert p.items[i]["estado"] == "Needs info"
    p.comentar(i, "Categorias.kt")
    (n,) = f.pendientes()
    f.iniciar(n["id"])                                                       # contestaste y el agente retoma: ya no dice «Needs info»
    assert p.items[i]["estado"] == "In progress"
    assert f.pendientes() == [] or f.pendientes()[0]["id"] == n["id"]          # moverla no se toma como un movimiento tuyo (no se reabre otra vez)
    f.iniciar(n["id"])                                                       # idempotente: ya esta en In progress, no vuelve a escribir
    p.items[i]["estado"] = "Done"; f.sincronizar()
    assert f.almacen.get(n["id"])["estado"] == "hecha"


def test_github_pregunta_se_responde_con_un_comentario_y_una_aprobacion_dudosa_no_aprueba(gh):
    p, f = gh
    i = p.item("Cambiar categorias")
    (t,) = f.pendientes()
    f.resultado(t["id"], {"estado": "espera_usuario", "mensaje": "¿Que archivo?"})
    assert p.items[i]["estado"] == "Needs info"
    assert f.pendientes() == []                                              # sin respuesta sigue esperando
    p.comentar(i, "Categorias.kt")                 # tu respuesta, despues del comentario del agente
    (n,) = f.pendientes()
    assert n["estado"] == "respondida" and n["hilo"][-1] == {"rol": "usuario", "texto": "Categorias.kt"}
    f.resultado(n["id"], {"estado": "necesita_ok", "mensaje": "Enviar?", "accion": {"tipo": "x", "resumen": "r", "detalle": {}}})
    p.comentar(i, "mmm no se")
    assert f.pendientes() == [] and "did not understand" in p.items[i]["content"]["comments"]["nodes"][-1]["body"]
    p.comentar(i, "SI dale")
    (m,) = f.pendientes()
    assert m["estado"] == "aprobada" and m["hilo"][-1]["texto"].startswith("Aprobado.")


def test_github_draft_solo_cambia_de_estado_y_errores_claros(gh, tmp_path):
    p, f = gh
    i = p.item("Borrador", tipo="DraftIssue")
    (t,) = f.pendientes()
    f.resultado(t["id"], {"estado": "hecha", "mensaje": "ok"})
    assert p.items[i]["estado"] == "In review" and p.items[i]["content"]["comments"]["nodes"] == []
    sin = cfg_de(tmp_path / "x", {})
    f2 = GithubProjectsFuente(sin, {"id": "gh", "owner": "u", "numero": 1}, Local(sin.workdir, sin.ajustes_dir), httpx.Client(transport=httpx.MockTransport(p)))
    assert f2.estado()["connected"] is False and "project" in f2.estado()["error"]
    mal = GithubProjectsFuente(cfg_de(tmp_path / "y", {"ghprojects": {"token": "x" * 12}}), {"id": "gh", "owner": "u", "numero": 1}, Local(tmp_path, tmp_path),
                               httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(200, json={"errors": [{"message": "Your token has not been granted the required scopes"}]}))))
    with pytest.raises(ErrorFuente, match="`project` scope"):
        mal.sincronizar()


# ------------------------------------------------------------------ Azure DevOps (simulado)
class AzureFalso:
    def __init__(self):
        self.items = {}
        self.comentarios = {}
        self.n = 100
        self.patch = []

    def item(self, titulo, estado="To Do", tags=""):
        self.n += 1
        self.items[self.n] = {"id": self.n, "fields": {"System.Title": titulo, "System.State": estado, "System.Tags": tags, "System.Description": "<div>Hola <b>mundo</b></div>"}}
        self.comentarios[self.n] = []
        return self.n

    def __call__(self, req):
        assert req.headers["authorization"] == "Basic " + base64.b64encode(b":pat-azure-12345").decode()
        ruta, m = req.url.path, req.method
        if ruta.endswith("/wit/wiql"):
            q = json.loads(req.content)["query"]
            assert "'To Do'" in q and "'Done'" in q and "@project" in q
            return httpx.Response(200, json={"workItems": [{"id": i} for i in self.items]})
        if ruta.endswith("/wit/workitems") and m == "GET":
            ids = [int(x) for x in req.url.params["ids"].split(",")]
            return httpx.Response(200, json={"value": [self.items[i] for i in ids]})
        mc = re.search(r"/wit/workItems/(\d+)/comments$", ruta)
        if mc and m == "GET":
            assert req.url.params["api-version"] == "7.1-preview.4"
            return httpx.Response(200, json={"comments": self.comentarios[int(mc.group(1))]})
        if mc:
            self.comentarios[int(mc.group(1))].append({"id": len(self.comentarios[int(mc.group(1))]) + 1, "text": f"<div>{json.loads(req.content)['text']}</div>",
                                                       "createdBy": {"uniqueName": "teo@x"}, "createdDate": f"2026-12-11T1{len(self.comentarios[int(mc.group(1))])}:00:00Z"})
            return httpx.Response(200, json={})
        mw = re.search(r"/wit/workitems/(\d+)$", ruta)
        assert m == "PATCH" and req.headers["content-type"] == "application/json-patch+json"
        op = json.loads(req.content)[0]
        self.patch.append((int(mw.group(1)), op["value"]))
        self.items[int(mw.group(1))]["fields"]["System.State"] = op["value"]
        return httpx.Response(200, json={})


@pytest.fixture
def ado(tmp_path):
    a = AzureFalso()
    cfg = cfg_de(tmp_path, {"azure": {"token": "pat-azure-12345"}})
    f = AzureDevopsFuente(cfg, {"id": "ado", "organizacion": "org", "proyecto": "Fime", "proyecto_agente": "fime"}, Local(cfg.workdir, cfg.ajustes_dir), httpx.Client(transport=httpx.MockTransport(a)))
    return a, f


def test_azure_lee_work_items_listos_con_proyecto_y_repo_por_etiqueta(ado):
    a, f = ado
    x = a.item("Nuevo endpoint", tags="api; repo:backend")
    a.item("Sin repo")
    a.item("En curso", estado="Doing")
    pend = f.pendientes()
    assert [(p["titulo"], p["notas"]) for p in pend] == [("[fime][backend] Nuevo endpoint", "Hola mundo"), ("[fime] Sin repo", "Hola mundo")]
    assert pend[0]["id"] == f"ado-{x}"


def test_azure_sin_estados_de_pregunta_comenta_sin_mover_y_no_reabre_lo_que_no_movio(ado):
    a, f = ado
    i = a.item("Tarea")
    (t,) = f.pendientes()
    f.resultado(t["id"], {"estado": "hecha", "mensaje": "Hecho y PR abierto"})
    assert a.patch == [] and "[memo-agente]" in a.comentarios[i][-1]["text"] and a.items[i]["fields"]["System.State"] == "To Do"     # pregunta/revision vacios: solo comenta
    assert f.pendientes() == []                                              # sigue en To Do pero no se reabre solo
    a.items[i]["fields"]["System.State"] = "Done"
    f.sincronizar()
    assert f.almacen.get(t["id"])["estado"] == "hecha"
    a.items[i]["fields"]["System.State"] = "To Do"                           # tu lo devuelves a To Do: ahora si se reabre
    assert [p["id"] for p in f.pendientes()] == [t["id"]]


def test_azure_pregunta_y_respuesta_por_comentario_con_estados_configurados(tmp_path):
    a = AzureFalso()
    cfg = cfg_de(tmp_path, {"azure": {"token": "pat-azure-12345"}})
    f = AzureDevopsFuente(cfg, {"id": "ado", "organizacion": "org", "proyecto": "Fime", "estados": {"pregunta": "Active"}}, Local(cfg.workdir, cfg.ajustes_dir),
                          httpx.Client(transport=httpx.MockTransport(a)))
    i = a.item("Tarea")
    (t,) = f.pendientes()
    f.resultado(t["id"], {"estado": "espera_usuario", "mensaje": "¿Cual?"})
    assert a.patch == [(i, "Active")] and "¿Cual?" in a.comentarios[i][-1]["text"]
    a.comentarios[i].append({"id": 9, "text": "<p>La segunda</p>", "createdBy": {"uniqueName": "teo@x"}, "createdDate": "2026-12-11T19:00:00Z"})
    (n,) = f.pendientes()
    assert n["estado"] == "respondida" and n["hilo"][-1]["texto"] == "La segunda"


def test_azure_errores_de_permiso_son_claros(tmp_path):
    cfg = cfg_de(tmp_path, {"azure": {"token": "pat-azure-12345"}})
    f = AzureDevopsFuente(cfg, {"id": "ado", "organizacion": "org", "proyecto": "P"}, Local(cfg.workdir, cfg.ajustes_dir), httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(401, text="no"))))
    with pytest.raises(ErrorFuente, match="rejected the token"):
        f.sincronizar()
    assert f.estado()["error"].startswith("Azure DevOps rejected")
    vacio = AzureDevopsFuente(cfg_de(tmp_path / "z", {}), {"id": "ado", "organizacion": "org", "proyecto": "P"}, Local(tmp_path, tmp_path))
    assert vacio.estado() == {"connected": False, "error": "Add an Azure DevOps personal access token in Connections."}


def test_un_item_que_deja_de_aparecer_no_se_borra_ni_se_trabaja(gh):
    p, f = gh
    a = p.item("Pregunta pendiente")
    b = p.item("Nueva sin tocar")
    ts = {t["titulo"]: t["id"] for t in f.pendientes()}
    f.resultado(ts["[fime] Pregunta pendiente"], {"estado": "espera_usuario", "mensaje": "¿Cual?"})
    del p.items[a]                                                                # p. ej. un WIQL/resultado truncado: el item ya no sale
    del p.items[b]
    f.sincronizar()
    guardadas = f.almacen.tareas()
    assert set(guardadas) == set(ts.values())                                      # NO se borra nada: su hilo y su pregunta siguen ahi
    assert f.almacen.mensajes(ts["[fime] Pregunta pendiente"])[0]["texto"] == "¿Cual?"
    assert f.pendientes() == []                                                    # y lo que no salio en esta lectura no se trabaja
    p.items[b] = {"id": b, "estado": "Ready", "content": {"__typename": "Issue", "id": "I_b", "title": "Nueva sin tocar", "body": "", "url": "u",
                                                         "repository": {"nameWithOwner": "u/fime"}, "comments": {"nodes": []}}}
    assert [x["titulo"] for x in f.pendientes()] == ["[fime] Nueva sin tocar"]     # si vuelve, se retoma


# ------------------------------------------------------------------ todo el tablero, con los estados propios de la fuente
def _con_backlog(p):
    p.opciones = {"Backlog": "o0", **p.opciones}                      # el campo de estado del proyecto tambien tiene Backlog


def test_todo_el_tablero_se_guarda_con_su_estado_nativo_y_solo_lo_listo_lo_trabaja_el_agente(gh):
    p, f = gh
    _con_backlog(p)
    p.item("[fime] Ya en la bandeja", estado="Ready")
    p.item("[fime] Idea para luego", estado="Backlog")
    p.item("[fime] Se esta trabajando", estado="In progress")
    p.item("[fime] Viejo", estado="Done")                                 # lo hecho que el agente nunca conocio no se importa
    assert f.sincronizar()["nuevas"] == 1
    ts = {t["titulo"]: t for t in f.almacen.tareas().values()}
    assert {k: v["estado"] for k, v in ts.items()} == {"[fime] Ya en la bandeja": "nueva", "[fime] Idea para luego": "fuera", "[fime] Se esta trabajando": "fuera"}
    assert [x["titulo"] for x in f.pendientes()] == ["[fime] Ya en la bandeja"]                   # el Backlog se ve, no se trabaja
    res = f.tareas()
    assert {i["titulo"]: i["nativo"] for i in res["items"]} == {"[fime] Ya en la bandeja": "Ready", "[fime] Idea para luego": "Backlog", "[fime] Se esta trabajando": "In progress"}
    assert res["estados"] == ["Backlog", "Ready", "In progress", "Needs info", "In review", "Done"]    # los estados reales del tablero, en su orden


def test_mover_un_item_a_listo_en_el_tablero_lo_pasa_al_agente_en_la_siguiente_lectura(gh):
    p, f = gh
    _con_backlog(p)
    i = p.item("[fime] Idea", estado="Backlog")
    f.sincronizar()
    assert f.pendientes() == []
    p.items[i]["estado"] = "Ready"                                       # lo arrastras en GitHub
    assert [x["titulo"] for x in f.pendientes()] == ["[fime] Idea"]


def test_mandar_un_item_al_agente_desde_la_interfaz_lo_mueve_a_listo(gh):
    p, f = gh
    _con_backlog(p)
    i = p.item("[fime] Idea", estado="Backlog")
    f.sincronizar()
    tid = next(iter(f.almacen.tareas()))
    assert f.responder(tid, "start") == {"ok": True} and p.items[i]["estado"] == "Ready"              # se movio de verdad en el tablero
    assert f.almacen.get(tid)["estado"] == "nueva" and f.tareas()["items"][0]["nativo"] == "Ready"
    with pytest.raises(ValueError, match="not been started"):
        f.responder(tid, "start")                                        # ya no esta fuera: no se manda dos veces


def test_la_vista_en_vivo_de_la_interfaz_tambien_trae_todo_el_tablero(gh, monkeypatch):
    p, f = gh
    _con_backlog(p)
    p.item("[fime] Idea", estado="Backlog")
    p.item("[fime] Lista", estado="Ready")
    p.item("[fime] Vieja", estado="Done")
    monkeypatch.setattr(type(f.almacen), "modificar", lambda self, fn: (_ for _ in ()).throw(PermissionError("ro")))
    res = f.tareas(sincronizar=True)
    assert {i["titulo"]: (i["estado"], i["nativo"]) for i in res["items"]} == {"[fime] Idea": ("fuera", "Backlog"), "[fime] Lista": ("nueva", "Ready")}
    assert res["estados"][0] == "Backlog"


def test_tras_un_refresh_la_lectura_automatica_no_vuelve_a_lo_viejo_mientras_el_agente_no_sincroniza(gh, monkeypatch):
    p, f = gh
    _con_backlog(p)
    p.item("[fime] Vieja", estado="Backlog")
    f.sincronizar()                                                       # el almacen del agente conoce solo una
    p.item("[fime] Nueva", estado="Backlog")                              # aparece en GitHub despues (el agente esta ocupado en una corrida y no sincroniza)
    assert [i["titulo"] for i in f.tareas()["items"]] == ["[fime] Vieja"]
    with monkeypatch.context() as m:
        m.setattr(type(f.almacen), "modificar", lambda self, fn: (_ for _ in ()).throw(PermissionError("ro")))
        assert {i["titulo"] for i in f.tareas(sincronizar=True)["items"]} == {"[fime] Vieja", "[fime] Nueva"}      # Refresh: lectura en vivo
        assert {i["titulo"] for i in f.tareas()["items"]} == {"[fime] Vieja", "[fime] Nueva"}                      # la de los 15 s siguientes NO la pierde
    import time
    time.sleep(1.1)                                                       # `ahora()` tiene precision de segundos
    f.sincronizar()                                                       # cuando el agente sincroniza, manda su almacen otra vez
    assert {i["titulo"] for i in f.tareas()["items"]} == {"[fime] Vieja", "[fime] Nueva"}
    from agente.fuentes import local
    assert local.vivo_vigente(f.id, f.almacen.meta()) is None


def test_la_lectura_en_vivo_recordada_caduca(gh, monkeypatch):
    p, f = gh
    _con_backlog(p)
    p.item("[fime] Vieja", estado="Backlog")
    f.sincronizar()
    p.item("[fime] Nueva", estado="Backlog")
    from agente.fuentes import local
    with monkeypatch.context() as m:
        m.setattr(type(f.almacen), "modificar", lambda self, fn: (_ for _ in ()).throw(PermissionError("ro")))
        f.tareas(sincronizar=True)
    monkeypatch.setattr(local, "VIVO_MAX", -1)                            # pasado el limite se vuelve a lo guardado
    assert [i["titulo"] for i in f.tareas()["items"]] == ["[fime] Vieja"]


def test_las_epicas_y_sus_tareas_se_guardan_con_su_jerarquia(gh):
    p, f = gh
    _con_backlog(p)
    epica = p.item("[fime] Epica", estado="Backlog")
    a = p.item("[fime] Tarea A", estado="Backlog")
    b = p.item("[fime] Tarea B", estado="Ready")
    p.items[epica]["content"]["subIssuesSummary"] = {"total": 3, "completed": 1}                      # una tercera ya esta hecha y no se importa
    for hijo in (a, b):
        p.items[hijo]["content"]["parent"] = {"id": p.items[epica]["content"]["id"]}
    f.sincronizar()
    filas = {t["titulo"]: t for t in f.tareas()["items"]}
    e, ta = filas["[fime] Epica"], filas["[fime] Tarea A"]
    assert e["contenido"] == p.items[epica]["content"]["id"] and e["hijos"] == 3 and e["hijos_hechos"] == 1 and e["padre"] == ""
    assert ta["padre"] == e["contenido"] and ta["hijos"] == 0                                           # el hijo apunta al id del contenido de la epica
    assert [x["titulo"] for x in f.pendientes()] == ["[fime] Tarea B"]                                  # la epica en Backlog no se trabaja


def test_con_auto_validar_la_tarjeta_va_directa_a_done_y_se_cierra_el_hilo(gh):
    p, f = gh
    cerradas = []
    f.al_validar = lambda t: cerradas.append(t)
    i = p.item("[fime] Hacer algo", estado="Ready")
    f.sincronizar()
    tid = next(iter(f.almacen.tareas()))
    pr = "https://github.com/u/fime/pull/9"
    f.resultado(tid, {"estado": "hecha", "mensaje": "Listo", "avance": True, "prs": [pr], "auto_validar": True})
    assert p.items[i]["estado"] == "Done"                                          # sin pasar por In review: nadie tiene que validar
    t = f.almacen.get(tid)
    assert t["auto_validada"] is True and t["validada"] and len(cerradas) == 1
    assert [c["body"] for c in p.items[i]["content"]["comments"]["nodes"]][0].startswith("<!-- memo-agente -->")        # el resultado queda comentado
    # sin auto_validar (o sin PR) todo sigue como antes: In review
    j = p.item("[fime] Otra", estado="Ready")
    f.sincronizar()
    otra = next(k for k, v in f.almacen.tareas().items() if v["titulo"] == "[fime] Otra")
    f.resultado(otra, {"estado": "hecha", "mensaje": "Listo", "avance": True, "prs": [pr]})
    assert p.items[j]["estado"] == "In review" and not f.almacen.get(otra).get("auto_validada") and len(cerradas) == 1


def test_validar_o_enviar_desde_la_interfaz_no_revienta_con_el_volumen_de_solo_lectura(gh, monkeypatch):
    p, f = gh
    _con_backlog(p)
    i = p.item("[fime] Idea", estado="Backlog")
    j = p.item("[fime] Entregada", estado="Ready")
    f.sincronizar()
    ids = {v["titulo"]: k for k, v in f.almacen.tareas().items()}
    f.resultado(ids["[fime] Entregada"], {"estado": "hecha", "mensaje": "Listo", "avance": True, "prs": ["https://github.com/u/fime/pull/9"]})       # queda en In review
    monkeypatch.setattr(type(f.almacen), "modificar", lambda self, fn: (_ for _ in ()).throw(PermissionError("ro")))                                 # como en el contenedor de la UI
    assert f.responder(ids["[fime] Idea"], "start") == {"ok": True} and p.items[i]["estado"] == "Ready"                                               # la tarjeta se movio aunque no se pudo anotar
    assert f.responder(ids["[fime] Entregada"], "validate") == {"ok": True} and p.items[j]["estado"] == "Done"


def test_una_tarjeta_con_pr_movida_a_done_cuenta_como_validada_y_cierra_el_hilo_una_sola_vez(gh):
    p, f = gh
    cerradas = []
    f.al_validar = lambda t: cerradas.append(t["id"])
    j = p.item("[fime] Entregada", estado="Ready")
    f.sincronizar()
    tid = next(iter(f.almacen.tareas()))
    f.resultado(tid, {"estado": "hecha", "mensaje": "Listo", "avance": True, "prs": ["https://github.com/u/fime/pull/9"]})
    f.sincronizar()
    assert cerradas == [] and f.tareas()["items"][0]["awaiting"] == "validacion"                     # en In review sigue esperando
    p.items[j]["estado"] = "Done"                                                                      # la arrastras (o lo hizo la interfaz)
    f.sincronizar()
    assert cerradas == [tid] and f.almacen.get(tid)["validada"] and f.tareas()["items"][0]["awaiting"] is None
    f.sincronizar()
    assert cerradas == [tid]                                                                           # ya validada: no se repite
    # un item que nunca tuvo PR y se mueve a Done no cierra ningun hilo
    k = p.item("[fime] Sin PR", estado="Ready")
    f.sincronizar()
    p.items[k]["estado"] = "Done"
    f.sincronizar()
    assert cerradas == [tid]


# ------------------------------------------------------------------ modo autonomo por epica
def _epica_con_hijas(p, f, n=3, activo=True, tope=5.0):
    from agente import autopilot
    _con_backlog(p)
    epica = p.item("[fime] Epica", estado="Backlog")
    hijas = [p.item(f"[fime] Tarea {k + 1}", estado="Backlog") for k in range(n)]
    p.items[epica]["content"]["subIssuesSummary"] = {"total": n, "completed": 0}
    for hi in hijas:
        p.items[hi]["content"]["parent"] = {"id": p.items[epica]["content"]["id"]}
    if activo is not None:
        autopilot.guardar(f.cfg.ajustes_dir, p.items[epica]["content"]["id"], activo, tope, "fime")
    f.sincronizar()
    return epica, hijas


def _tid(f, titulo):
    return next(k for k, v in f.almacen.tareas().items() if v["titulo"] == titulo)


def test_el_autopilot_suelta_una_tarea_a_la_vez_en_orden_y_la_mueve_a_ready(gh):
    p, f = gh
    epica, hijas = _epica_con_hijas(p, f)
    pend = f.pendientes()
    assert [x["titulo"] for x in pend] == ["[fime] Tarea 1"]                                       # solo la primera, en orden de numero de issue
    assert p.items[hijas[0]]["estado"] == "Ready" and p.items[hijas[1]]["estado"] == "Backlog"      # y se ve en el tablero
    assert [x["titulo"] for x in f.pendientes()] == ["[fime] Tarea 1"]                             # con una en marcha no se suelta otra
    assert p.items[hijas[1]]["estado"] == "Backlog" and p.items[epica]["estado"] == "Backlog"      # la epica misma nunca se trabaja


def test_sin_autopilot_las_hijas_en_backlog_no_se_tocan(gh):
    p, f = gh
    _, hijas = _epica_con_hijas(p, f, activo=None)
    assert f.pendientes() == [] and all(p.items[h]["estado"] == "Backlog" for h in hijas) and f.autopilot_pendiente() is False
    _, hijas2 = _epica_con_hijas(p, f, activo=False)
    assert f.pendientes() == [] and f.autopilot_pendiente() is False                                  # apagado explicitamente: igual


def test_con_auto_validar_sigue_con_la_siguiente_y_sin_el_se_pausa_hasta_que_valides(gh):
    p, f = gh
    f.al_validar = lambda t: None
    epica, hijas = _epica_con_hijas(p, f)
    pr = "https://github.com/u/fime/pull/9"
    tid = _tid(f, "[fime] Tarea 1")
    f.pendientes()
    f.resultado(tid, {"estado": "hecha", "mensaje": "Listo", "avance": True, "prs": [pr]})              # entregada SIN auto-validar: queda en In review
    assert f.pendientes() == [] and f.autopilot_pendiente() is False and p.items[hijas[1]]["estado"] == "Backlog"      # pausada hasta que valides
    p.items[hijas[0]]["estado"] = "Done"                                                                  # la validas (moviendola a Done)
    assert [x["titulo"] for x in f.pendientes()] == ["[fime] Tarea 2"] and p.items[hijas[1]]["estado"] == "Ready"   # y sigue sola
    f.resultado(_tid(f, "[fime] Tarea 2"), {"estado": "hecha", "mensaje": "Listo", "avance": True, "prs": [pr], "auto_validar": True})
    assert p.items[hijas[1]]["estado"] == "Done" and f.autopilot_pendiente() is True                     # con auto-validar no espera: queda la 3 por soltar
    assert [x["titulo"] for x in f.pendientes()] == ["[fime] Tarea 3"]


def test_el_autopilot_para_ante_una_pregunta_y_reanuda_al_responder(gh):
    p, f = gh
    epica, hijas = _epica_con_hijas(p, f)
    f.pendientes()
    tid = _tid(f, "[fime] Tarea 1")
    f.resultado(tid, {"estado": "espera_usuario", "mensaje": "¿Cual archivo?", "avance": False})
    assert f.pendientes() == [] and f.autopilot_pendiente() is False and p.items[hijas[1]]["estado"] == "Backlog"      # no sigue con otra mientras espera tu respuesta
    p.comentar(hijas[0], "Categorias.kt")                                                                              # respondes
    assert [x["titulo"] for x in f.pendientes()] == ["[fime] Tarea 1"]                                                  # el agente retoma ESA tarea, no salta a otra


def test_el_tope_de_la_epica_la_para_avisa_una_sola_vez_y_subirlo_la_reanuda(gh):
    from agente import autopilot
    p, f = gh
    epica, hijas = _epica_con_hijas(p, f, tope=5.0)
    f.pendientes()
    t1 = _tid(f, "[fime] Tarea 1")
    f.anotar_gasto(t1, 3.0)
    f.anotar_gasto(t1, 2.5)
    f.resultado(t1, {"estado": "hecha", "mensaje": "Listo", "avance": True, "prs": ["https://github.com/u/fime/pull/9"], "auto_validar": True})
    assert f.pendientes() == [] and f.pendientes() == [] and p.items[hijas[1]]["estado"] == "Backlog"                  # US$5.50 >= tope: no suelta la 2
    avisos = [c["body"] for c in p.items[epica]["content"]["comments"]["nodes"] if "Autopilot paused" in c["body"]]
    assert len(avisos) == 1 and "Reached the cap" in avisos[0]                                                            # lo dice en la epica, una sola vez
    autopilot.guardar(f.cfg.ajustes_dir, p.items[epica]["content"]["id"], True, 10.0, "fime")                           # subes el tope
    assert [x["titulo"] for x in f.pendientes()] == ["[fime] Tarea 2"]


def test_las_sugerencias_del_agente_quedan_como_comentario_en_la_epica_sin_crear_issues(gh):
    p, f = gh
    epica, hijas = _epica_con_hijas(p, f)
    f.pendientes()
    antes = len(p.items)
    f.resultado(_tid(f, "[fime] Tarea 1"), {"estado": "hecha", "mensaje": "Listo", "avance": True, "prs": ["https://github.com/u/fime/pull/9"],
                                              "siguientes": ["Migrar los datos viejos", "  ", "Documentar el esquema"]})
    com = [c["body"] for c in p.items[epica]["content"]["comments"]["nodes"] if "Suggested follow-ups" in c["body"]]
    assert len(com) == 1 and "- Migrar los datos viejos" in com[0] and "- Documentar el esquema" in com[0] and "Tarea 1" in com[0]
    assert len(p.items) == antes                                                                                           # no crea issues: solo comenta


def test_el_gasto_se_acumula_por_tarea_y_se_ve_en_la_fila(gh):
    p, f = gh
    _con_backlog(p)
    p.item("[fime] Algo", estado="Ready")
    f.sincronizar()
    tid = next(iter(f.almacen.tareas()))
    f.anotar_gasto(tid, 0.4)
    f.anotar_gasto(tid, 0.25)
    f.anotar_gasto(tid, 0)
    assert f.tareas()["items"][0]["gasto"] == 0.65


# ------------------------------------------------------------------ dueño (C2)
def _con_equipo(f):
    aj = f.cfg.ajustes_dir
    (aj / "equipos.json").write_text(json.dumps({"personas": [{"login": "ana-dev", "nombre": "Ana"}, {"login": "luis", "nombre": "Luis"}],
                                                 "equipos": [{"id": "movil", "nombre": "Móvil", "miembros": [{"login": "ana-dev", "rol": "lead"}, {"login": "luis", "rol": "dev"}]}]}))
    (aj / "proyectos.json").write_text(json.dumps({"proyectos": [{"id": "fime", "repos": [{"repo": "u/fime"}], "equipos": ["movil"]}]}))


def test_github_owner_con_0_1_y_2_asignados_y_reasignacion(gh):
    p, f = gh
    _con_equipo(f)
    a, b, c = p.item("Sin asignar"), p.item("Uno"), p.item("Dos")
    p.items[b]["content"]["assignees"] = {"nodes": [{"login": "Luis"}]}
    p.items[c]["content"]["assignees"] = {"nodes": [{"login": "ana-dev"}, {"login": "luis"}]}
    f.sincronizar()
    t = f.almacen.tareas()
    assert (t[f._tid(a)]["owner"], t[f._tid(a)]["owner_origen"], t[f._tid(a)]["asignados"]) == (None, "lead", [])
    assert (t[f._tid(b)]["owner"], t[f._tid(b)]["owner_origen"]) == ("luis", "assignee")
    assert (t[f._tid(c)]["owner"], t[f._tid(c)]["asignados"]) == ("ana-dev", ["ana-dev", "luis"])
    assert {x["id"]: x["owner"] for x in f.pendientes()}[f._tid(b)] == "luis"
    p.items[b]["content"]["assignees"] = {"nodes": [{"login": "ana-dev"}]}         # la reasignan en GitHub
    f.sincronizar()
    assert f.almacen.get(f._tid(b))["owner"] == "ana-dev"
    assert next(x for x in f.tareas()["items"] if x["id"] == f._tid(b))["owner"] == "ana-dev"


def test_github_pregunta_menciona_al_dueno_y_hecha_no(gh):
    p, f = gh
    _con_equipo(f)
    a, b = p.item("Pregunta"), p.item("Sin dueño")
    p.items[a]["content"]["assignees"] = {"nodes": [{"login": "luis"}]}
    ts = {x["titulo"]: x["id"] for x in f.pendientes()}
    f.resultado(ts["[fime] Pregunta"], {"estado": "espera_usuario", "mensaje": "¿Cual?"})
    f.resultado(ts["[fime] Sin dueño"], {"estado": "necesita_ok", "mensaje": "x", "accion": {"tipo": "t", "resumen": "r", "detalle": {}}})
    assert p.items[a]["content"]["comments"]["nodes"][-1]["body"].split("\n")[1].startswith("@luis **[espera_usuario]**")
    assert "\n@ana-dev **[necesita_ok]**" in p.items[b]["content"]["comments"]["nodes"][-1]["body"]


def test_tareas_guardadas_sin_owner_siguen_funcionando(gh):
    p, f = gh
    a = p.item("Vieja")
    f.almacen.poner(f._tid(a), key=a, titulo="[fime] Vieja", notas="", estado="nueva", resumen="", accion=None, estado_tablero="ready")
    f.resultado(f._tid(a), {"estado": "espera_usuario", "mensaje": "¿Algo?"})       # sin owner guardado: sin mención, sin error
    assert p.items[a]["content"]["comments"]["nodes"][-1]["body"].split("\n")[1].startswith("**[espera_usuario]**")
    assert f.tareas()["items"][0]["owner"] is None



# ------------------------------------------------------------------ Done no es Closed: solo un issue CERRADO esta completo
def test_el_cierre_del_issue_se_lee_y_done_no_basta(gh):
    p, f = gh
    a = p.item("[fime] Hecha", estado="Done")
    b = p.item("[fime] Cerrada", estado="Done")
    f.sincronizar()                                                      # lo ya hecho que el agente nunca conocio no se importa: se importan al verlas por primera vez abiertas
    p.items[a]["estado"] = "Ready"
    p.items[b]["estado"] = "Ready"
    f.sincronizar()
    p.items[a]["estado"] = "Done"
    p.items[b]["estado"] = "Done"
    p.items[b]["content"]["state"], p.items[b]["content"]["stateReason"] = "CLOSED", "COMPLETED"                  # alguien lo cierra en GitHub
    f.sincronizar()
    filas = {t["titulo"]: t for t in f.tareas()["items"]}
    assert filas["[fime] Hecha"]["cerrado"] is False and filas["[fime] Cerrada"]["cerrado"] is True
    assert f.almacen.get(f._tid(b))["razon_cierre"] == "completed"


def test_cerrar_y_reabrir_un_ticket_desde_la_interfaz(gh):
    p, f = gh
    i = p.item("[fime] Entregada", estado="Ready")
    f.sincronizar()
    tid = next(iter(f.almacen.tareas()))
    assert f.responder(tid, "close") == {"ok": True}
    assert p.rest_llamadas[-1] == ("PATCH", "/repos/u/fime/issues/1", {"state": "closed", "state_reason": "completed"})
    assert p.items[i]["content"]["state"] == "CLOSED" and f.almacen.get(tid)["cerrado"] is True
    with pytest.raises(ValueError, match="already closed"):
        f.responder(tid, "close")
    assert f.responder(tid, "reopen") == {"ok": True} and p.items[i]["content"]["state"] == "OPEN" and f.almacen.get(tid)["cerrado"] is False
    with pytest.raises(ValueError, match="not closed"):
        f.responder(tid, "reopen")


def test_cerrar_sin_permiso_o_un_draft_da_un_motivo_claro(gh, monkeypatch):
    p, f = gh
    p.item("[fime] A", estado="Ready")
    d = p.item("[fime] Borrador", estado="Ready", tipo="DraftIssue")
    p.items[d]["content"]["url"] = None
    f.sincronizar()
    ids = {v["titulo"]: k for k, v in f.almacen.tareas().items()}
    with pytest.raises(ErrorFuente, match="not a GitHub issue"):
        f.responder(ids["[fime] Borrador"], "close")
    orig = p.rest
    monkeypatch.setattr(p, "rest", lambda req: httpx.Response(403, json={}))
    with pytest.raises(ErrorFuente, match="write access"):
        f.responder(ids["[fime] A"], "close")


def test_cerrar_en_la_vista_en_vivo_no_revienta_con_el_volumen_de_solo_lectura(gh, monkeypatch):
    p, f = gh
    p.item("[fime] A", estado="Ready")
    f.sincronizar()
    tid = next(iter(f.almacen.tareas()))
    monkeypatch.setattr(type(f.almacen), "modificar", lambda self, fn: (_ for _ in ()).throw(PermissionError("ro")))
    assert f.responder(tid, "close") == {"ok": True}                     # el issue SI se cerro en GitHub aunque no se pudo anotar


# ------------------------------------------------------------------ feedback con adjuntos sobre un ticket (Done o Cerrado) y su ingesta por el agente
PNG_ = b"\x89PNG\r\n\x1a\n" + b"x" * 16


def _adj(nombre="captura.png", datos=PNG_, imagen=True):
    return {"nombre": nombre, "datos": datos, "imagen": imagen}


def _entregado(p, f, titulo="[fime] Hecha"):
    """Un ticket que el agente entrego, se dio por Done y alguien cerro en GitHub."""
    i = p.item(titulo, estado="Ready")
    f.sincronizar()
    tid = next(k for k, v in f.almacen.tareas().items() if v["titulo"] == titulo)
    f.resultado(tid, {"estado": "hecha", "mensaje": "Listo", "avance": True, "prs": ["https://github.com/u/fime/pull/9"]})
    p.items[i]["estado"] = "Done"
    p.items[i]["content"]["state"] = "CLOSED"
    f.sincronizar()
    return i, tid


def test_feedback_sube_adjuntos_comenta_reabre_y_devuelve_la_tarjeta_a_ready(gh):
    p, f = gh
    i, tid = _entregado(p, f)
    assert f.almacen.get(tid)["cerrado"] is True
    r = f.feedback(tid, "El boton debe ser azul", [_adj(), _adj("nota.md", b"# ver", False)])
    assert r["ok"] and [a["name"] for a in r["attachments"]] == ["captura.png", "nota.md"] and r["attachments"][0]["public"] is True
    assert "memo-adjuntos" in p.ramas and p.ramas_creadas == [("refs/heads/memo-adjuntos", "sha-main")]              # nace de la rama por defecto
    assert all(rama == "memo-adjuntos" and ".memo-agente/adjuntos/1/" in ruta for ruta, (rama, _) in p.archivos.items()) and len(p.archivos) == 2            # NUNCA a la rama de entrada
    cuerpo = p.items[i]["content"]["comments"]["nodes"][-1]["body"]
    assert "<!-- memo-agente -->" not in cuerpo and "El boton debe ser azul" in cuerpo and "![captura.png](https://github.com/u/fime/raw/memo-adjuntos/" in cuerpo and "[nota.md](https://github.com/u/fime/blob/memo-adjuntos/" in cuerpo
    assert p.items[i]["content"]["state"] == "OPEN" and p.items[i]["estado"] == "Ready"                              # reabierto y de vuelta a Ready


def test_el_agente_ingiere_el_feedback_como_una_iteracion_nueva_con_sus_adjuntos(gh):
    p, f = gh
    i, tid = _entregado(p, f)
    f.feedback(tid, "Falta el modo oscuro", [_adj()])
    f.sincronizar()                                                       # la siguiente vuelta del agente
    t = f.almacen.get(tid)
    assert t["estado"] == "respondida" and t["feedback_n"] == 1 and not t.get("validada")
    m = f.almacen.mensajes(tid)[-1]
    assert m["rol"] == "usuario" and "Falta el modo oscuro" in m["texto"] and m["adjuntos"] == [f"https://github.com/u/fime/blob/memo-adjuntos/{p.archivos and next(iter(p.archivos)).split('/contents/')[1]}"]
    (pend,) = f.pendientes()
    assert pend["id"] == tid and pend["iteracion"] == 1 and pend["adjuntos"] == m["adjuntos"] and "Falta el modo oscuro" in pend["hilo"][-1]["texto"]
    f.sincronizar()
    assert f.almacen.get(tid)["feedback_n"] == 1                          # no se ingiere dos veces


def test_mover_la_tarjeta_a_ready_sin_comentar_reabre_la_tarea_como_antes(gh):
    p, f = gh
    i, tid = _entregado(p, f)
    p.items[i]["estado"] = "Ready"
    f.sincronizar()
    assert f.almacen.get(tid)["estado"] == "nueva" and not f.almacen.get(tid).get("feedback_n")


def test_feedback_vacio_demasiado_largo_o_en_un_borrador_da_motivos_claros(gh):
    p, f = gh
    i, tid = _entregado(p, f)
    with pytest.raises(ValueError, match="Write what you expect"):
        f.feedback(tid, "  ", [])
    with pytest.raises(ValueError, match="at most 4000"):
        f.feedback(tid, "x" * 4001, [])
    with pytest.raises(KeyError):
        f.feedback("gh-nada", "hola", [])
    d = p.item("[fime] Borrador", estado="Ready", tipo="DraftIssue")
    p.items[d]["content"]["url"] = None
    f.sincronizar()
    did = next(k for k, v in f.almacen.tareas().items() if v["titulo"] == "[fime] Borrador")
    with pytest.raises(ErrorFuente, match="not a GitHub issue"):
        f.feedback(did, "hola", [_adj()])


def test_un_repo_privado_se_avisa_como_no_publico(gh):
    p, f = gh
    p.privado = True
    i, tid = _entregado(p, f)
    assert f.feedback(tid, "ok", [_adj()])["attachments"][0]["public"] is False


# ------------------------------------------------------------------ crear, editar y eliminar tickets (GitHub Projects)
def _fake_crear(p, monkeypatch):
    """Amplia el fake: POST /issues, PATCH con titulo/cuerpo, GET issue, y las mutaciones GraphQL de crear item, sub-issue y borrar."""
    orig_rest, orig_call = p.rest, p.__class__.__call__
    p.creados, p.borrados, p.subs = [], [], []

    def rest(req):
        cuerpo = json.loads(req.content) if req.content else {}
        if req.method == "POST" and re.fullmatch(r"/repos/[^/]+/[^/]+/issues", req.url.path):
            repo = "/".join(req.url.path.split("/")[2:4])
            i = p.item(cuerpo["title"], repo=repo, estado="Backlog", cuerpo=cuerpo.get("body", ""))
            p.items.pop(i)                                           # todavia no esta en el tablero
            p.creados.append((repo, cuerpo["title"], cuerpo.get("body", ""), i))
            p.pendiente = (i, {"id": i, "estado": "Backlog", "content": {"__typename": "Issue", "id": f"I_{p.n}", "title": cuerpo["title"], "body": cuerpo.get("body", ""),
                                                                          "url": f"https://github.com/{repo}/issues/{p.n}", "repository": {"nameWithOwner": repo},
                                                                          "comments": {"nodes": []}, "state": "OPEN", "stateReason": None}})
            return httpx.Response(201, json={"node_id": f"I_{p.n}", "number": p.n, "html_url": f"https://github.com/{repo}/issues/{p.n}"})
        m = re.fullmatch(r"/repos/([^/]+/[^/]+)/issues/(\d+)", req.url.path)
        if m and req.method == "GET":
            x = next((x for x in p.items.values() if x["content"]["url"].endswith(f"/{m.group(1)}/issues/{m.group(2)}")), None)
            return httpx.Response(200, json={"title": x["content"]["title"], "body": x["content"]["body"] or ""}) if x else httpx.Response(404, json={})
        if m and req.method == "PATCH" and ("title" in cuerpo or "body" in cuerpo):
            x = next(x for x in p.items.values() if x["content"]["url"].endswith(f"/{m.group(1)}/issues/{m.group(2)}"))
            x["content"]["title"], x["content"]["body"] = cuerpo.get("title", x["content"]["title"]), cuerpo.get("body", x["content"]["body"])
            return httpx.Response(200, json={})
        return orig_rest(req)
    p.rest = rest

    def call(self, req):
        if req.url.host == "api.github.com" and req.url.path == "/graphql" or "graphql" in str(req.url):
            d = json.loads(req.content)
            q, v = d["query"], d["variables"]
            if "addProjectV2ItemById" in q:
                i, x = p.pendiente
                p.items[i] = x
                return httpx.Response(200, json={"data": {"addProjectV2ItemById": {"item": {"id": i}}}})
            if "addSubIssue" in q:
                p.subs.append((v["padre"], v["hijo"]))
                hijo = next(x for x in p.items.values() if x["content"]["id"] == v["hijo"])
                hijo["content"]["parent"] = {"id": v["padre"]}
                return httpx.Response(200, json={"data": {"addSubIssue": {}}})
            if "deleteIssue" in q:
                if getattr(p, "sin_admin", False):
                    return httpx.Response(200, json={"errors": [{"message": "Resource not accessible by personal access token"}]})
                i = next(i for i, x in p.items.items() if x["content"]["id"] == v["id"])
                p.borrados.append(v["id"])
                p.items.pop(i)
                return httpx.Response(200, json={"data": {"deleteIssue": {}}})
        return orig_call(self, req)
    monkeypatch.setattr(p.__class__, "__call__", call)


def test_crear_un_ticket_lo_agrega_al_tablero_en_backlog_y_como_hijo_de_una_epica(gh, monkeypatch):
    p, f = gh
    _con_backlog(p)
    epica = p.item("[fime] Epica", estado="Backlog")
    f.sincronizar()
    _fake_crear(p, monkeypatch)
    r = f.crear_ticket("u/fime", "[fime] #m Nuevo ticket", "Descripcion larga", "Backlog", p.items[epica]["content"]["id"])
    assert r["number"] == p.n and r["url"].endswith(f"/issues/{p.n}") and r["id"].startswith("gh-PVTI_")
    assert p.creados[0][:3] == ("u/fime", "[fime] #m Nuevo ticket", "Descripcion larga")
    nuevo = p.items[p.creados[0][3]]
    assert nuevo["estado"] == "Backlog" and nuevo["content"]["parent"] == {"id": p.items[epica]["content"]["id"]}
    f.sincronizar()
    assert f.pendientes() == []                                         # en Backlog no lo toma el agente
    assert any(t["titulo"] == "[fime] #m Nuevo ticket" for t in f.almacen.tareas().values())
    r2 = f.crear_ticket("u/fime", "[fime] Para ya", "", "Ready")
    f.sincronizar()
    assert [x["titulo"] for x in f.pendientes()] == ["[fime] Para ya"]   # en Ready si


def test_editar_un_ticket_cambia_titulo_y_descripcion_y_lee_el_cuerpo_completo(gh, monkeypatch):
    p, f = gh
    p.item("[fime] Vieja", estado="Ready", cuerpo="x" * 3000)           # el almacen guarda solo 2000: el cuerpo vivo viene entero
    f.sincronizar()
    _fake_crear(p, monkeypatch)
    tid = next(iter(f.almacen.tareas()))
    vivo = f.cuerpo_ticket(tid)
    assert vivo["title"] == "[fime] Vieja" and len(vivo["body"]) == 3000 and len(f.almacen.get(tid)["notas"]) == 2000
    f.editar_ticket(tid, "[fime] #s Nueva", "otro cuerpo")
    assert f.cuerpo_ticket(tid) == {"title": "[fime] #s Nueva", "body": "otro cuerpo"}


def test_eliminar_borra_el_issue_y_la_lapida_purga_el_almacen_y_el_hilo(gh, monkeypatch, tmp_path):
    p, f = gh
    p.item("[fime] A borrar", estado="Ready")
    f.sincronizar()
    _fake_crear(p, monkeypatch)
    tid = next(iter(f.almacen.tareas()))
    hilo = f.cfg.workdir / "hilos" / "fime" / f"{tid}.jsonl"
    hilo.parent.mkdir(parents=True)
    hilo.write_text("{}\n")
    f.eliminar_ticket(tid)
    assert p.borrados and not p.items
    (f.cfg.ajustes_dir / "eliminados.json").write_text(json.dumps({tid: 1.0}))                 # la lapida que deja la interfaz
    f.sincronizar()
    assert f.almacen.get(tid) is None and not hilo.exists()


def test_eliminar_sin_ser_admin_da_un_motivo_claro(gh, monkeypatch):
    p, f = gh
    p.item("[fime] A", estado="Ready")
    f.sincronizar()
    _fake_crear(p, monkeypatch)
    p.sin_admin = True
    with pytest.raises(ErrorFuente, match="admin of the repository"):
        f.eliminar_ticket(next(iter(f.almacen.tareas())))
