"""Fuente Google Tasks directa contra un Google simulado (con estado), el presupuesto local y la carga de fuentes."""
import json
import re

import httpx
import pytest

from agente import corrida, entrada, fuentes
from agente.config import Config, Politica
from agente.ejecutor import Salida
from agente.fuentes.base import ErrorFuente, TopeAgotado
from agente.fuentes.google_tasks import GoogleAuth, GoogleTasksFuente
from agente.fuentes.local import Local

POL = Politica(herramientas=("Read",), servidores_mcp={})


class GoogleFalso:
    """Lo justo de Google Tasks + OAuth: listas, tareas, PATCH, y un refresh token que se puede revocar."""

    def __init__(self):
        self.listas = {"L1": "CLAUDE", "L2": "Next Actions"}
        self.tareas = {"L1": {}, "L2": {}}
        self.n = 0
        self.revocado = False
        self.refrescos = 0
        self.borrados = []
        self.fallar_borrado = False

    def nueva(self, lista, titulo, notas="", status="needsAction"):
        self.n += 1
        tid = f"T{self.n}"
        self.tareas[lista][tid] = {"id": tid, "title": titulo, "notes": notas, "status": status, "updated": "2026-12-11T10:00:00Z"}
        return tid

    def __call__(self, req: httpx.Request) -> httpx.Response:
        u, m = req.url, req.method
        if u.host == "oauth2.googleapis.com":
            self.refrescos += 1
            if self.revocado:
                return httpx.Response(400, json={"error": "invalid_grant", "error_description": "Token has been expired or revoked."})
            return httpx.Response(200, json={"access_token": "acc-" + str(self.refrescos), "expires_in": 3600})
        assert req.headers["authorization"].startswith("Bearer acc-")
        ruta = u.path.removeprefix("/tasks/v1")
        if ruta == "/users/@me/lists":
            if m == "POST":
                lid = f"L{len(self.listas) + 1}"
                self.listas[lid] = json.loads(req.content)["title"]
                self.tareas[lid] = {}
            return httpx.Response(200, json={"items": [{"id": k, "title": v} for k, v in self.listas.items()], "id": lid if m == "POST" else None})
        mt = re.fullmatch(r"/lists/(\w+)/tasks(?:/(\w+))?", ruta)
        lista, tid = mt.group(1), mt.group(2)
        if m == "GET" and not tid:
            return httpx.Response(200, json={"items": list(self.tareas[lista].values())})
        if m == "GET":
            return httpx.Response(200, json=self.tareas[lista][tid]) if tid in self.tareas[lista] else httpx.Response(404, json={})
        if m == "DELETE":
            self.borrados.append(tid)
            if self.fallar_borrado:
                return httpx.Response(500, text="boom")
            self.tareas[lista].pop(tid, None)
            return httpx.Response(204)
        cuerpo = json.loads(req.content)
        if m == "POST":
            return httpx.Response(200, json=self.tareas[lista][self.nueva(lista, cuerpo["title"], cuerpo.get("notes", ""))])
        t = self.tareas[lista][tid]
        for k, v in cuerpo.items():
            if v is None:
                t.pop(k, None)
            else:
                t[k] = v
        return httpx.Response(200, json=t)


@pytest.fixture
def mundo(tmp_path):
    aj = tmp_path / "aj"
    aj.mkdir()
    (aj / "conexiones.json").write_text(json.dumps({"google": {"client_id": "cid-123456", "client_secret": "sec-123456", "refresh_token": "refresh-abcdefghijkl", "email": "t@x.com"}}))
    cfg = Config(memo_url="", workdir=tmp_path / "w", ajustes_dir=aj, prompts_dir=tmp_path / "p")
    (tmp_path / "p").mkdir()
    (tmp_path / "p" / "sistema.md").write_text("S")
    g = GoogleFalso()
    local = Local(cfg.workdir, cfg.ajustes_dir)
    f = GoogleTasksFuente(cfg, {"id": "google"}, local, httpx.Client(transport=httpx.MockTransport(g)))
    return {"cfg": cfg, "g": g, "f": f, "local": local}


def test_sincroniza_importa_lo_abierto_y_reconcilia_cambios(mundo):
    g, f = mundo["g"], mundo["f"]
    a = g.nueva("L1", "[fime] #s Cambiar categorias", "mi nota")
    g.nueva("L1", "Ya hecha", status="completed")
    g.nueva("L1", "   ")
    r = f.sincronizar()
    ts = f.almacen.tareas()
    assert r == {"nuevas": 1, "descartadas": 0} and list(ts) == ["g-" + a] and ts["g-" + a]["notas"] == "mi nota" and ts["g-" + a]["estado"] == "nueva"
    g.tareas["L1"][a]["title"] = "[fime] #m Otro titulo"
    f.sincronizar()
    assert f.almacen.get("g-" + a)["titulo"] == "[fime] #m Otro titulo"
    g.tareas["L1"][a]["status"] = "completed"                                  # cerrada en Google
    f.sincronizar()
    assert f.almacen.get("g-" + a)["estado"] == "hecha"
    g.tareas["L1"][a]["status"] = "needsAction"                                # reabierta: el agente la retoma
    f.sincronizar()
    assert f.almacen.get("g-" + a)["estado"] == "nueva"
    del g.tareas["L1"][a]                                                      # borrada en Google
    f.sincronizar()
    assert f.almacen.tareas() == {}


def test_lo_procesado_sale_de_la_lista_claude(mundo):
    g, f = mundo["g"], mundo["f"]
    a = g.nueva("L1", "Tarea", "mi nota")
    pend = f.pendientes()
    assert [p["id"] for p in pend] == ["g-" + a] and pend[0]["hilo"] == []
    f.resultado("g-" + a, {"estado": "hecha", "mensaje": "Listo\ndetalle", "avance": True, "corrida_id": "c1"})
    assert a not in g.tareas["L1"] and g.borrados == [a]                         # procesada: se elimina de la lista CLAUDE
    t = f.almacen.get("g-" + a)
    assert t["estado"] == "hecha" and t["google_borrada"] is True and t["intentos"] == 1 and t["resumen"] == "Listo"    # el historial queda en el estado local
    assert f.pendientes() == [] and f.almacen.get("g-" + a)["estado"] == "hecha"                                      # y la sincronizacion no la descarta ni la reabre
    with pytest.raises(ValueError):
        f.resultado("g-" + a, {"estado": "necesita_ok", "mensaje": "x"})                                        # el OK exige una accion
    with pytest.raises(ValueError):
        f.resultado("g-" + a, {"estado": "inventado", "mensaje": "x"})
    ya = g.nueva("L1", "Ya estaba")
    f.pendientes()
    f.resultado("g-" + ya, {"estado": "ya_esta", "mensaje": "ya estaba hecha"})
    assert g.tareas["L1"] == {} and f.almacen.get("g-" + ya)["estado"] == "ya_esta"


def test_si_no_se_pudo_borrar_se_reintenta_el_borrado_y_no_se_rehace_el_trabajo(mundo):
    g, f = mundo["g"], mundo["f"]
    a = g.nueva("L1", "Enviar el resumen")
    f.pendientes()
    g.fallar_borrado = True
    f.resultado("g-" + a, {"estado": "hecha", "mensaje": "Enviado"})
    assert a in g.tareas["L1"] and f.almacen.get("g-" + a)["borrar_pendiente"] is True            # Google fallo: la tarea sigue ahi
    assert f.pendientes() == [] and f.almacen.get("g-" + a)["estado"] == "hecha"                   # NO se confunde con "reabierta": no se vuelve a hacer
    g.fallar_borrado = False
    f.pendientes()
    assert a not in g.tareas["L1"] and f.almacen.get("g-" + a)["google_borrada"] is True           # el borrado se reintento solo
    g.nueva("L1", "Otra")
    h = g.nueva("L1", "Reabierta por ti")
    f.pendientes()
    f.resultado("g-" + h, {"estado": "hecha", "mensaje": "ok"})
    g.tareas["L1"][h] = {"id": h, "title": "Reabierta por ti", "notes": "", "status": "needsAction"}      # la vuelves a crear con el mismo id: es otra cosa
    assert f.almacen.get("g-" + h)["google_borrada"] is True


def test_pregunta_sale_como_tarea_nueva_en_next_actions_y_la_original_se_elimina(mundo):
    g, f = mundo["g"], mundo["f"]
    a = g.nueva("L1", "Cambiar categorias")
    f.pendientes()
    f.resultado("g-" + a, {"estado": "espera_usuario", "mensaje": "¿Cual archivo?", "avance": False})
    assert g.tareas["L1"] == {}                                                  # la tarea de CLAUDE se elimina
    (pid, p), = g.tareas["L2"].items()                                           # y se crea una nueva que dice lo que se pide
    assert p["title"] == "Responder a Claude: Cambiar categorias" and "REQUEST: Cambiar categorias" in p["notes"] and "¿Cual archivo?" in p["notes"]
    assert p["notes"].endswith("--- Tu respuesta ---\n")
    assert f.pendientes() == []                                                  # sin respuesta sigue esperando (y no la descarta aunque no este en CLAUDE)
    assert f.almacen.get("g-" + a)["estado"] == "espera_usuario"
    p["status"], p["notes"] = "completed", p["notes"] + "Categorias.kt"
    (n,) = f.pendientes()
    assert n["estado"] == "respondida" and n["hilo"][-1] == {"rol": "usuario", "texto": "Categorias.kt"} and n["hilo"][0]["rol"] == "agente"
    assert f.almacen.get("g-" + a)["pendiente"] is None
    f.resultado("g-" + a, {"estado": "hecha", "mensaje": "Hecho"})              # al terminar no queda nada que borrar ni cerrar de mas
    assert g.tareas["L1"] == {} and f.almacen.get("g-" + a)["estado"] == "hecha"


def test_sin_lista_next_actions_la_pregunta_queda_en_las_notas_de_la_tarea(mundo):
    g, f = mundo["g"], mundo["f"]
    del g.listas["L2"]
    a = g.nueva("L1", "Tarea")
    f.pendientes()
    f.resultado("g-" + a, {"estado": "espera_usuario", "mensaje": "¿Que color?"})
    assert a in g.tareas["L1"] and "[espera_usuario] ¿Que color?" in g.tareas["L1"][a]["notes"]       # sin donde preguntar, no se elimina
    assert f.almacen.get("g-" + a)["borrar_pendiente"] is False
    g.tareas["L1"][a]["notes"] = "Azul\n\n--- Claude ---\n[espera_usuario] ¿Que color?"
    (n,) = f.pendientes()
    assert n["estado"] == "respondida" and n["hilo"][-1]["texto"] == "Azul"


def test_titulo_de_la_tarea_de_validar():
    from agente.fuentes.google_tasks import titulo_validacion
    assert titulo_validacion("[fime] [fime] #xs Cambiar categorias", ["https://github.com/u/fime/pull/3"]) == "[fime] [fime] 3 status : Open"
    assert titulo_validacion("[fime][backend] #s Nuevo endpoint", ["https://github.com/u/fime/pull/3", "https://github.com/u/fime-backend/pull/12"]) == "[fime] [backend] 3+12 status : Open"
    assert titulo_validacion("Sin etiquetas", ["https://github.com/u/x/pull/9"]) == "PR 9 status : Open"


def test_al_entregar_un_pr_se_elimina_la_tarea_y_nace_una_minima_de_validar(mundo):
    g, f = mundo["g"], mundo["f"]
    a = g.nueva("L1", "[fime] [fime] #xs Cambiar categorias")
    f.pendientes()
    pr = "https://github.com/u/fime/pull/7"
    f.resultado("g-" + a, {"estado": "hecha", "mensaje": "Cambie las categorias.\nDraft PR: " + pr, "avance": True, "prs": [pr, "javascript:alert(1)"], "hilo_resumen": "notas internas"})
    assert g.tareas["L1"] == {}                                                  # la de CLAUDE se elimina
    (pid, p), = g.tareas["L2"].items()                                           # y nace una MINIMA: titulo con el PR y su estado, y solo el enlace
    assert p["title"] == "[fime] [fime] 7 status : Open" and p["notes"] == pr
    t = f.almacen.get("g-" + a)
    assert t["estado"] == "hecha" and t["pendiente"]["tipo"] == "validacion" and t["google_borrada"] is True
    assert t["entrega"] == {"prs": [pr], "resumen": "notas internas", "titular": ""}            # lo que el agente recordara al cerrar el hilo
    assert f.pendientes() == []                                                  # mientras siga en Open, no hay nada que hacer


def test_cambiar_open_por_close_valida_y_cierra_el_hilo(mundo):
    g, f = mundo["g"], mundo["f"]
    cerradas = []
    f.al_validar = cerradas.append
    a = g.nueva("L1", "[fime] [fime] #xs Cambiar")
    f.pendientes()
    f.resultado("g-" + a, {"estado": "hecha", "mensaje": "Listo", "prs": ["https://github.com/u/fime/pull/7"]})
    (pid, p), = g.tareas["L2"].items()
    assert f.pendientes() == [] and cerradas == []
    p["title"] = "[fime] [fime] 7 status : CLOSE"                                # tu confirmacion: Open -> CLOSE
    assert f.pendientes() == []
    t = f.almacen.get("g-" + a)
    assert t["estado"] == "hecha" and t["pendiente"] is None and t["validada"] and f.almacen.mensajes("g-" + a)[-1]["texto"] == "Validated."
    assert p["status"] == "completed" and [c["id"] for c in cerradas] == ["g-" + a] and cerradas[0]["entrega"]["prs"]      # la tarea se cierra y el hilo tambien
    f.pendientes()
    assert len(cerradas) == 1                                                    # una sola vez


def test_marcarla_hecha_sin_texto_valida_y_con_texto_pide_cambios(mundo):
    g, f = mundo["g"], mundo["f"]
    cerradas = []
    f.al_validar = cerradas.append
    a = g.nueva("L1", "[fime] #xs Una")
    b = g.nueva("L1", "[fime] #xs Otra")
    f.pendientes()
    for x in (a, b):
        f.resultado("g-" + x, {"estado": "hecha", "mensaje": "Listo", "prs": [f"https://github.com/u/fime/pull/{1 if x == a else 2}"]})
    pa, pb = [v for v in g.tareas["L2"].values()]
    pa["status"] = "completed"                                                   # hecha sin escribir nada: validado
    pb["status"], pb["notes"] = "completed", pb["notes"] + "\nFalta el icono del reloj"
    pend = f.pendientes()
    assert [c["id"] for c in cerradas] == ["g-" + a]
    assert [(x["id"], x["estado"], x["hilo"][-1]["texto"]) for x in pend] == [("g-" + b, "respondida", "Changes requested on the pull request: Falta el icono del reloj")]
    assert not f.almacen.get("g-" + b).get("validada")                           # su hilo sigue abierto


def test_sin_prs_no_hay_tarea_de_validar(mundo):
    g, f = mundo["g"], mundo["f"]
    b = g.nueva("L1", "Sin PR")
    f.pendientes()
    f.resultado("g-" + b, {"estado": "ya_esta", "mensaje": "ya estaba"})        # sin nada que revisar: solo se elimina
    assert g.tareas["L1"] == {} and g.tareas["L2"] == {}


def test_una_validacion_dudosa_nunca_aprueba(mundo):
    g, f = mundo["g"], mundo["f"]
    a = g.nueva("L1", "Enviar correo")
    f.pendientes()
    f.resultado("g-" + a, {"estado": "necesita_ok", "mensaje": "Enviar a x@y.z?", "accion": {"tipo": "email", "resumen": "r", "detalle": {}}})
    assert g.tareas["L1"] == {}
    (pid, p), = g.tareas["L2"].items()
    assert p["title"] == "Validar (Claude): Enviar correo" and "Write SI or NO below." in p["notes"]
    p["status"], p["notes"] = "completed", p["notes"] + "quizas mañana"
    assert f.pendientes() == [] and p["status"] == "needsAction" and "did not understand" in p["notes"]        # se vuelve a preguntar
    p["status"], p["notes"] = "completed", p["notes"] + "SI, adelante"
    (n,) = f.pendientes()
    assert n["estado"] == "aprobada" and n["hilo"][-1]["texto"].startswith("Aprobado.")
    b = g.nueva("L1", "Otra")
    f.pendientes()
    f.resultado("g-" + b, {"estado": "necesita_ok", "mensaje": "ok?", "accion": {"tipo": "x", "resumen": "r", "detalle": {}}})
    pid2 = [k for k, v in g.tareas["L2"].items() if v["status"] == "needsAction"][0]
    g.tareas["L2"][pid2].update(status="completed", notes=g.tareas["L2"][pid2]["notes"] + "No")
    assert [x["estado"] for x in f.pendientes() if x["id"] == "g-" + b] == ["rechazada"]


def test_login_vencido_se_reporta_claro_y_no_borra_nada(mundo):
    g, f = mundo["g"], mundo["f"]
    a = g.nueva("L1", "Tarea")
    f.pendientes()
    g.revocado = True
    f.auth.cache.unlink(missing_ok=True)
    with pytest.raises(ErrorFuente, match="expired or revoked"):
        f.sincronizar()
    assert list(f.almacen.tareas()) == ["g-" + a]                              # el estado local sigue intacto
    e = f.estado()
    assert e["connected"] is True and "Reconnect" in e["error"]


def test_token_se_cachea_y_sin_credenciales_se_explica(mundo, tmp_path):
    g, f = mundo["g"], mundo["f"]
    f.sincronizar()
    f.sincronizar()
    assert g.refrescos == 1                                                    # el access token se reutiliza
    vacio = GoogleAuth(tmp_path / "otro", tmp_path / "w2")
    assert not vacio.configurado() and not vacio.conectado()
    with pytest.raises(ErrorFuente, match="not connected|Not connected|not connected"):
        vacio.token()
    assert "client_id=cid-123456" in f.auth.url_login("http://localhost:8080/cb", "st1") and "access_type=offline" in f.auth.url_login("http://localhost:8080/cb", "st1")


def test_vista_en_vivo_cuando_el_volumen_es_de_solo_lectura(mundo, monkeypatch):
    g, f = mundo["g"], mundo["f"]
    a = g.nueva("L1", "[fime] Nueva sin procesar")
    monkeypatch.setattr(type(f.almacen), "modificar", lambda self, fn: (_ for _ in ()).throw(PermissionError("ro")))
    items = f.tareas(sincronizar=True)["items"]
    assert [(i["id"], i["estado"], i["titulo"]) for i in items] == [("g-" + a, "nueva", "[fime] Nueva sin procesar")]


def test_vista_en_vivo_no_pierde_los_tickets_procesados_ni_cuenta_la_tarea_de_validacion_como_ticket(mundo, monkeypatch):
    g, f = mundo["g"], mundo["f"]
    f.almacen.poner("g-ORIG", google_id="ORIG", titulo="[fime] Cambiar categorias", estado="hecha", google_borrada=True, entrega={"prs": ["https://github.com/u/fime/pull/3"]},
                    pendiente={"lista": "L1", "task": "VAL1", "tipo": "validacion", "pregunta": ""})
    val = g.nueva("L1", "[fime] [fime] 3 status : Open")
    f.almacen.poner("g-ORIG", pendiente={"lista": "L1", "task": val, "tipo": "validacion", "pregunta": ""})
    nueva = g.nueva("L1", "[fime] Otra cosa")
    monkeypatch.setattr(type(f.almacen), "modificar", lambda self, fn: (_ for _ in ()).throw(PermissionError("ro")))
    items = f.tareas(sincronizar=True)["items"]
    assert sorted(i["id"] for i in items) == sorted(["g-ORIG", "g-" + nueva])                  # el ticket sigue; su tarea de validacion no es otro ticket
    assert next(i for i in items if i["id"] == "g-ORIG")["awaiting"] == "validacion"


def test_con_auto_validar_no_nace_tarea_de_validar_y_el_hilo_se_cierra_solo(mundo):
    g, f = mundo["g"], mundo["f"]
    cerradas = []
    f.al_validar = lambda t: cerradas.append(t)
    a = g.nueva("L1", "[fime] [fime] #xs Cambiar categorias")
    f.pendientes()
    pr = "https://github.com/u/fime/pull/7"
    f.resultado("g-" + a, {"estado": "hecha", "mensaje": "Listo. Draft PR: " + pr, "avance": True, "prs": [pr], "hilo_resumen": "notas", "auto_validar": True})
    assert g.tareas["L1"] == {} and g.tareas["L2"] == {}                          # ni queda la de CLAUDE ni nace una de validar: no hay nada que esperar
    t = f.almacen.get("g-" + a)
    assert t["estado"] == "hecha" and t["auto_validada"] is True and t["validada"] and not t.get("pendiente")
    assert len(cerradas) == 1 and cerradas[0]["id"] == "g-" + a and cerradas[0]["auto_validada"]         # el callback cierra el hilo y mergea segun las ramas
    f.al_validar = lambda t: (_ for _ in ()).throw(RuntimeError("github caido"))
    b = g.nueva("L1", "[fime] [fime] #xs Otra")
    f.pendientes()
    f.resultado("g-" + b, {"estado": "hecha", "mensaje": "Listo", "avance": True, "prs": [pr], "auto_validar": True})        # un fallo al cerrar no tumba el resultado
    assert f.almacen.get("g-" + b)["auto_validada"] is True


# ------------------------------------------------------------------ presupuesto local y carga de fuentes
def test_presupuesto_local_impone_el_tope_y_registra_el_gasto(tmp_path):
    loc = Local(tmp_path / "w", tmp_path / "aj")
    (tmp_path / "aj").mkdir()
    (tmp_path / "aj" / "agente-config.json").write_text(json.dumps({"tokens_hora": 1000, "usd_corrida": 0.5, "basura": 1}))
    c = loc.config()
    assert c["permitido"] and c["config"]["horarios"] == ["08:00", "18:00"] and c["config"]["tokens_hora"] == 1000 and "basura" not in c["config"]
    r = loc.iniciar_corrida("manual")
    assert r["usd_corrida"] == 0.5
    loc.cerrar_corrida(r["corrida_id"], estado="ok", tokens=1500, usd=0.2)
    assert not loc.config()["permitido"] and "hora" in loc.config()["motivo"]
    with pytest.raises(TopeAgotado):
        loc.iniciar_corrida("manual")


def test_cargar_fuentes_desde_fuentes_json_y_compatibilidad_con_memo(tmp_path):
    aj = tmp_path / "aj"
    aj.mkdir()
    cfg = Config(memo_url="http://memo.example.org", workdir=tmp_path / "w", ajustes_dir=aj)
    assert [(f.id, f.tipo) for f in fuentes.cargar(cfg).lista] == [("memo", "memo")]            # sin fuentes.json: como siempre
    (aj / "fuentes.json").write_text(json.dumps({"fuentes": [{"id": "google", "tipo": "google_tasks"}, {"id": "mal-id", "tipo": "google_tasks"}, {"id": "x", "tipo": "otra"}, {"id": "memo", "tipo": "memo"}]}))
    fs = fuentes.cargar(cfg)
    assert [(f.id, f.tipo) for f in fs.lista] == [("google", "google_tasks"), ("memo", "memo")] and fs.primaria.tipo == "memo"
    sin_memo = Config(memo_url="", workdir=tmp_path / "w", ajustes_dir=aj)
    (aj / "fuentes.json").write_text(json.dumps({"fuentes": [{"id": "google", "tipo": "google_tasks"}]}))
    fs = fuentes.cargar(sin_memo)
    assert fs.primaria is fs.local and fs.config()["permitido"] and fs.pedido() is False
    assert fuentes.cargar(Config(memo_url="", workdir=tmp_path / "w", ajustes_dir=tmp_path / "vacio")).lista == []


# ------------------------------------------------------------------ una corrida completa Google -> agente -> Google
def test_corrida_completa_sin_memo(mundo, monkeypatch):
    g, f, cfg = mundo["g"], mundo["f"], mundo["cfg"]
    a = g.nueva("L1", "Resume el tema")
    visto = {}

    def triaje(cfg_, pol, sis, t, usd):
        return Salida(datos=None, error="sin triaje")

    def trabajo(cfg_, pol, sis, t, tri, modo, usd, sol=None):
        visto["t"] = t
        return Salida(datos={"estado": "hecha", "mensaje": "Resumen listo", "avance": True}, tokens=500, usd=0.05)

    monkeypatch.setattr(corrida, "ejecutor_triaje", triaje)
    monkeypatch.setattr(corrida, "ejecutor_trabajo", trabajo)
    r = corrida.correr(cfg, f, POL, "manual")
    assert r["estado"] == "ok" and r["tareas"] == ["Resume el tema"] and visto["t"]["id"] == "g-" + a
    assert a not in g.tareas["L1"] and mundo["f"].almacen.get("g-" + a)["estado"] == "hecha"          # procesada: ya no esta en la lista CLAUDE
    assert mundo["local"].config()["ultima_hora"]["tokens"] == 500                       # el gasto quedo en el presupuesto local
    assert not (cfg.workdir / "memoria" / ".manifiesto.json").exists()                  # sin Memo no se sincroniza la memoria compartida
    # el resumen conjunto de varias fuentes
    fs = fuentes.Fuentes([f], mundo["local"])
    g.nueva("L1", "Otra")
    monkeypatch.setattr(corrida, "ejecutor_trabajo", lambda *a_, **k: Salida(datos={"estado": "ya_esta", "mensaje": "ya estaba", "avance": False}))
    total = entrada.correr_fuentes(cfg, fs, POL, "manual")
    assert total["estado"] == "ok" and total["tareas"] == ["Otra"]
    assert entrada.correr_fuentes(cfg, fuentes.Fuentes([], mundo["local"]), POL, "manual")["estado"] == "omitida"


# ------------------------------------------------------------------ responder desde la interfaz: escribe donde el resolver del agente ya lee
def _con_pendiente(mundo, tipo, titulo="[fime] #xs Cambiar", **cuerpo):
    g, f = mundo["g"], mundo["f"]
    a = g.nueva("L1", titulo)
    f.pendientes()
    if tipo == "validacion":
        f.resultado("g-" + a, {"estado": "hecha", "mensaje": "Listo", "prs": ["https://github.com/u/fime/pull/7"]})
    elif tipo == "contexto":
        f.resultado("g-" + a, {"estado": "espera_usuario", "mensaje": "¿Cual archivo?"})
    else:
        f.resultado("g-" + a, {"estado": "necesita_ok", "mensaje": "¿Enviar?", "accion": {"tipo": "x", "resumen": "r", "detalle": {}}})
    p = g.tareas["L2"][f.almacen.get("g-" + a)["pendiente"]["task"]]                  # la tarea pendiente de ESTA solicitud
    return "g-" + a, p


def test_las_filas_dicen_que_espera_de_ti(mundo):
    f = mundo["f"]
    tid, p = _con_pendiente(mundo, "validacion")
    fila = f.tareas()["items"][0]
    assert fila["awaiting"] == "validacion" and fila["prs"] == ["https://github.com/u/fime/pull/7"] and fila["estado"] == "hecha"      # no aparece como "Done"
    tid2, p2 = _con_pendiente(mundo, "contexto", "Otra")
    fila2 = [x for x in f.tareas()["items"] if x["id"] == tid2][0]
    assert fila2["awaiting"] == "pregunta" and "¿Cual archivo?" in fila2["pregunta"]


def test_validar_desde_la_interfaz_cambia_open_por_close_y_el_agente_lo_recoge(mundo):
    g, f = mundo["g"], mundo["f"]
    cerradas = []
    f.al_validar = cerradas.append
    tid, p = _con_pendiente(mundo, "validacion")
    assert f.responder(tid, "validate") == {"ok": True}
    assert p["title"] == "[fime] 7 status : CLOSE" and p["status"] == "completed"
    f.pendientes()                                                              # el resolver existente lo interpreta: sin logica nueva
    assert [c["id"] for c in cerradas] == [tid] and f.almacen.get(tid)["validada"]


def test_pedir_cambios_desde_la_interfaz_reactiva_el_trabajo(mundo):
    f = mundo["f"]
    tid, p = _con_pendiente(mundo, "validacion")
    with pytest.raises(ValueError, match="Say what should change"):
        f.responder(tid, "changes", "  ")
    f.responder(tid, "changes", "Falta el icono del reloj")
    assert p["notes"] == "https://github.com/u/fime/pull/7\nFalta el icono del reloj" and p["status"] == "completed"
    (n,) = f.pendientes()
    assert n["estado"] == "respondida" and n["hilo"][-1]["texto"] == "Changes requested on the pull request: Falta el icono del reloj"


def test_contestar_y_aprobar_desde_la_interfaz(mundo):
    f = mundo["f"]
    tid, p = _con_pendiente(mundo, "contexto")
    with pytest.raises(ValueError, match="Write your answer"):
        f.responder(tid, "answer", "")
    with pytest.raises(ValueError, match="waiting for an answer"):
        f.responder(tid, "validate")
    f.responder(tid, "answer", "Categorias.kt")
    assert p["notes"].endswith("--- Tu respuesta ---\nCategorias.kt") and p["status"] == "completed"
    (n,) = f.pendientes()
    assert n["estado"] == "respondida" and n["hilo"][-1]["texto"] == "Categorias.kt"
    tid3, _p3 = _con_pendiente(mundo, "contexto", "Una pregunta")
    with pytest.raises(ValueError, match="not an approval"):
        f.responder(tid3, "approve")                                             # aprobar solo vale para una aprobacion, no para una pregunta
    tid2, p2 = _con_pendiente(mundo, "aprobacion", "Enviar correo")
    f.responder(tid2, "reject", "mejor mañana")
    assert [x["estado"] for x in f.pendientes() if x["id"] == tid2] == ["rechazada"]


def test_responder_sin_nada_pendiente_o_con_accion_rara(mundo):
    g, f = mundo["g"], mundo["f"]
    a = g.nueva("L1", "Tarea")
    f.pendientes()
    with pytest.raises(ValueError, match="Nothing is waiting"):
        f.responder("g-" + a, "answer", "hola")
    with pytest.raises(ValueError, match="Unknown action"):
        f.responder("g-" + a, "borrar")
    with pytest.raises(KeyError):
        f.responder("g-nope", "answer", "x")


def test_sin_next_actions_se_responde_editando_la_nota_de_la_tarea(mundo):
    g, f = mundo["g"], mundo["f"]
    del g.listas["L2"]
    a = g.nueva("L1", "Tarea")
    f.pendientes()
    f.resultado("g-" + a, {"estado": "espera_usuario", "mensaje": "¿Que color?"})
    f.responder("g-" + a, "answer", "Azul")
    assert g.tareas["L1"][a]["notes"].startswith("Azul\n\n--- Claude ---")
    (n,) = f.pendientes()
    assert n["estado"] == "respondida" and n["hilo"][-1]["texto"] == "Azul"
