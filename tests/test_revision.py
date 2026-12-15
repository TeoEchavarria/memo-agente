"""Regresiones de la revision de codigo: cada prueba fija un fallo que se encontro y se corrigio."""
import json
import subprocess
import threading
from types import SimpleNamespace

import httpx
import pytest

from agente import corrida, ejecutor as ej, flujo, fuentes, proyectos, repos, runner, secretos, validacion
from agente.candados import Candados
from agente.config import Config, Politica
from agente.ejecutor import Salida
from agente.esquemas import ESQUEMA_PLAN, ESQUEMA_RESULTADO, ESQUEMA_SUBTAREA
from agente.fuentes.local import Local
from falsos import ApiFalsa
from test_multirepo import POL, agente_falso, correr, mundo, sh, tarea  # noqa: F401 - fixtures y ayudas compartidas


# ------------------------------------------------------------------ el wheel recibe el compuesto de fuentes
def test_el_wheel_usa_todas_las_fuentes_y_no_revienta_con_el_compuesto(tmp_path):
    cfg = Config(memo_url="", workdir=tmp_path / "w", ajustes_dir=tmp_path / "aj", config_dir=tmp_path / "c")
    ctx = runner.Ctx(cfg, fuentes.Fuentes([], Local(cfg.workdir, cfg.ajustes_dir)), POL, runner.Estado(cfg), {})
    r = runner._tarea_wheel(ctx, SimpleNamespace(cfg={"entry_point": "process_google_tasks"}), "manual")
    assert r["estado"] == "Skipped" and "no task source" in r["error"]                # antes: AttributeError (el compuesto no tiene pendientes())


# ------------------------------------------------------------------ la respuesta del usuario llega al agente en XS/S
def test_en_talla_s_la_respuesta_del_usuario_llega_al_agente_y_no_se_repite_la_pregunta(mundo, monkeypatch):
    vistos = []
    agente_falso(monkeypatch, {"decision": "simple", "resumen": "ya con la respuesta"}, vistos)
    t = tarea("[fime] #s Cambiar categorias", hilo=[{"rol": "agente", "texto": "¿Cual archivo?"}, {"rol": "usuario", "texto": "Categorias.kt"}])
    api = correr(mundo, t)
    assert api.resultados[0][1]["estado"] == "hecha"
    plan, trabajo = vistos
    assert "Categorias.kt" in plan["prompt"] and "Categorias.kt" in trabajo["prompt"]                 # antes: el hilo se perdia sin hilo propio (M/L)
    assert "You already asked questions" in plan["prompt"]                                              # y sabe que ya pregunto


def test_una_tarea_aprobada_o_rechazada_lleva_su_instruccion(mundo, monkeypatch):
    vistos = []
    agente_falso(monkeypatch, {"decision": "simple", "resumen": "x"}, vistos)
    correr(mundo, tarea("[fime] #s Enviar", estado="aprobada", accion={"tipo": "pr", "resumen": "abrir PR", "detalle": {}}))
    assert "APPROVED" in vistos[-1]["prompt"] and "abrir PR" in vistos[-1]["prompt"]


# ------------------------------------------------------------------ credenciales que no llegan al agente
def test_claude_no_hereda_las_credenciales_de_las_fuentes(tmp_path, monkeypatch):
    for k, v in {"GOOGLE_REFRESH_TOKEN": "r", "GOOGLE_CLIENT_SECRET": "s", "GITHUB_PROJECTS_TOKEN": "g", "AZURE_DEVOPS_TOKEN": "a", "MEMO_TOKEN": "m",
                 "CLAUDE_CODE_OAUTH_TOKEN": "sesion", "GITHUB_TOKEN": "gh"}.items():
        monkeypatch.setenv(k, v)
    visto = {}

    def falso(cmd, *, input=None, capture_output=True, text=True, cwd=None, timeout=None, env=None):
        visto["env"] = env
        return subprocess.CompletedProcess(cmd, 0, json.dumps({"structured_output": {"x": 1}, "subtype": "success"}), "")

    cfg = Config(memo_url="", workdir=tmp_path / "w", config_dir=tmp_path, prompts_dir=tmp_path)
    ej.ejecutar(cfg, Politica(herramientas=("Read",), servidores_mcp={}), "p", esquema={}, sistema="S", modo="preparar", con_herramientas=False,
                cwd=tmp_path / "cwd", usd_max=0.1, timeout=5, correr=falso)
    e = visto["env"]
    assert not {"GOOGLE_REFRESH_TOKEN", "GOOGLE_CLIENT_SECRET", "GITHUB_PROJECTS_TOKEN", "AZURE_DEVOPS_TOKEN", "MEMO_TOKEN"} & set(e)     # un `printenv` no las ve
    assert e["CLAUDE_CODE_OAUTH_TOKEN"] == "sesion" and e["GITHUB_TOKEN"] == "gh"                                              # lo que el agente si necesita
    assert {"GOOGLE_REFRESH_TOKEN", "AZURE_DEVOPS_TOKEN", "GITHUB_PROJECTS_TOKEN"} <= set(secretos.PRIVADAS)


def test_los_comandos_de_validacion_no_ven_las_credenciales_nuevas(tmp_path, monkeypatch):
    monkeypatch.setenv("AZURE_DEVOPS_TOKEN", "pat")
    monkeypatch.setenv("GOOGLE_REFRESH_TOKEN", "rt")
    assert "AZURE_DEVOPS_TOKEN" not in validacion._entorno_limpio() and "GOOGLE_REFRESH_TOKEN" not in validacion._entorno_limpio()


# ------------------------------------------------------------------ el login de Google respeta el modo solo lectura
def test_login_de_google_no_salta_el_modo_solo_lectura(tmp_path):
    from agente import ajustes
    s = ajustes.servir(0, tmp_path, {"WORKDIR": str(tmp_path / "w"), "VOLUMES_DIR": str(tmp_path / "v"), "UI_SOLO_LECTURA": "1"}, tmp_path)
    threading.Thread(target=s.serve_forever, daemon=True).start()
    try:
        c = httpx.Client(base_url=f"http://127.0.0.1:{s.server_address[1]}", timeout=5, follow_redirects=False)
        assert c.get("/google/login").status_code == 403 and c.get("/google/callback?code=x&state=y").status_code == 403
    finally:
        s.shutdown()


# ------------------------------------------------------------------ paralelo: nada queda colgado si algo falla
def test_si_falla_un_worktree_los_candados_y_worktrees_se_liberan(mundo, monkeypatch):
    (mundo["cfg"].ajustes_dir / "proyectos.json").write_text(json.dumps({"proyectos": [{**__import__("test_multirepo").PROYECTO, "max_agentes": 3}]}))
    plan = {"decision": "paralelo", "resumen": "dos", "subtareas": [{"id": "a", "objetivo": "a", "archivos": ["src/a"]}, {"id": "b", "objetivo": "b", "archivos": ["src/b"]}]}

    def a(cfg, pol, prompt, *, esquema, sistema, cwd, usd_max, timeout, env=None, mcp=None, herramientas=True, modo="preparar", skills_texto=""):
        if esquema is ESQUEMA_PLAN:
            return Salida(datos=plan)
        if esquema is ESQUEMA_SUBTAREA:
            (cwd / "src").mkdir(exist_ok=True)
            (cwd / "src" / cwd.name).write_text("x")
            return Salida(datos={"estado": "hecha", "resumen": "ok"})
        return Salida(datos={"estado": "hecha", "mensaje": "ok", "avance": True})

    monkeypatch.setattr(flujo, "agente", a)
    real = repos.crear_worktree

    def roto(rd, p, destino, rama, desde=None, reutilizar=False):
        if desde and rama.endswith("-b"):
            raise repos.ErrorGit("git worktree fallo: simulado")
        return real(rd, p, destino, rama, desde=desde, reutilizar=reutilizar)

    monkeypatch.setattr(repos, "crear_worktree", roto)
    api = correr(mundo, tarea("[fime] #l Dos partes"))
    est, msg = api.resultados[0][1]["estado"], api.resultados[0][1]["mensaje"]
    assert est == "espera_usuario" and "could not create its worktree" in msg
    assert Candados(mundo["cfg"].candados_dir).reclamar("fime", ["src/a", "src/b"], "otro") == []        # ningun candado quedo colgado (ni el de `b`, ni el de `a`)
    assert not list((mundo["cfg"].espacio_dir / "T9").glob("agente-*"))                                   # ni worktrees de agentes


# ------------------------------------------------------------------ reanudar no descarta el trabajo parcial
def test_reanudar_una_tarea_conserva_el_worktree_y_su_trabajo(mundo):
    cfg = mundo["cfg"]
    sol = proyectos.resolver("[fime] #s algo", proyectos.cargar_proyectos(cfg.config_dir, cfg.ajustes_dir))
    t = tarea("[fime] #s algo")
    wt = corrida.preparar_checkout(cfg, t, sol)
    (wt / "trabajo-a-medias.txt").write_text("no perder")
    sh(["add", "."], wt)
    sh(["commit", "-m", "wip"], wt)
    (wt / "sin-commit.txt").write_text("tampoco esto")
    assert corrida.preparar_checkout(cfg, t, sol) == wt                                                    # la tarea se reanuda tras una pregunta
    assert (wt / "trabajo-a-medias.txt").read_text() == "no perder" and (wt / "sin-commit.txt").exists()
    otra = repos.crear_worktree(cfg.repos_dir, sol.vista, wt, "claude/otra-rama")                           # sin `reutilizar` si se recrea (otra rama)
    assert not (otra / "sin-commit.txt").exists()


# ------------------------------------------------------------------ varios repos: un solo reporte y lo entregado no se rehace
def test_si_un_repo_falla_tras_entregar_otro_hay_un_solo_reporte_y_el_reintento_no_repite(mundo, monkeypatch):
    estado = {"romper_backend": True}

    def a(cfg, pol, prompt, *, esquema, sistema, cwd, usd_max, timeout, env=None, mcp=None, herramientas=True, modo="preparar", skills_texto=""):
        if esquema is ESQUEMA_PLAN:
            return Salida(datos={"decision": "simple", "resumen": "app y api", "repos": ["fime", "backend"]})
        if cwd.name == "repo-backend" and estado["romper_backend"]:
            return Salida(datos=None, error="claude excedio 600s")
        (cwd / "cambio.txt").write_text(cwd.name)
        return Salida(datos={"estado": "hecha", "mensaje": f"hecho en {cwd.name}", "avance": True}, usd=0.1)

    monkeypatch.setattr(flujo, "agente", a)
    api = ApiFalsa(tareas=[tarea("[fime] #m App y api")])
    r = corrida.correr(mundo["cfg"], api, POL, "programada")
    assert len(api.resultados) == 1 and api.resultados[0][1]["estado"] == "espera_usuario"                  # UN reporte, no dos contradictorios
    assert "Already delivered" in api.resultados[0][1]["mensaje"] and "u/fime/pull/1" in api.resultados[0][1]["mensaje"]
    assert r["errores"] == [] and mundo["prs"] == ["u/fime"]                                                 # no cuenta como fallo de la tarea
    estado["romper_backend"] = False
    api2 = ApiFalsa(tareas=[tarea("[fime] #m App y api")])
    corrida.correr(mundo["cfg"], api2, POL, "programada")
    assert mundo["prs"] == ["u/fime", "u/fime-backend"]                                                      # fime NO se repite: solo se entrega lo que faltaba
    final = api2.resultados[-1][1]
    assert final["estado"] == "hecha" and "u/fime/pull/1" in final["mensaje"] and "u/fime-backend/pull/2" in final["mensaje"]
    assert not list((mundo["cfg"].espacio_dir / "T9").glob("entregado-*.json"))                              # al terminar se limpian las marcas


# ------------------------------------------------------------------ hilo abierto hasta validar y PR con toda la informacion
class ApiConValidacion(ApiFalsa):
    cierra_hilo_al_validar = True                                                 # como la fuente de Google: crea una tarea de validar


def test_la_entrega_deja_el_hilo_abierto_y_validar_lo_cierra_con_un_resumen_en_el_general(mundo, monkeypatch):
    from agente.hilos import Hilos
    agente_falso(monkeypatch, {"decision": "simple", "resumen": "x"}, [])
    api = ApiConValidacion(tareas=[tarea("[fime] #xs Cambiar categorias")])
    corrida.correr(mundo["cfg"], api, POL, "programada")                          # XS: sin hilo por talla, pero la tarea queda ABIERTA
    cuerpo = api.resultados[0][1]
    assert cuerpo["estado"] == "hecha" and cuerpo["prs"] == ["https://github.com/u/fime/pull/1"] and "branch claude/t9" in cuerpo["hilo_resumen"]
    h = Hilos(mundo["cfg"].hilos_dir)
    abierto = {x["id"]: x for x in h.listar("fime")}
    assert abierto["T9"]["cerrado"] is False and "universal" not in abierto      # el del feature abierto; el general sin tocar
    textos = [m["texto"] for m in h.leer("fime", "T9")]
    assert any(t.startswith("PR description:") and "## What changed" in t for t in textos) and any("Waiting for the user to validate" in t for t in textos)
    assert any("files: cambio.txt" in t for t in textos)                          # lo tecnico, para el agente
    # el usuario valida (Open -> CLOSE): se cierra el hilo y el general recibe UN resumen
    ok = flujo.cerrar_validada(mundo["cfg"], {"id": "T9", "titulo": "[fime] #xs Cambiar categorias", "entrega": {"prs": cuerpo["prs"], "resumen": cuerpo["hilo_resumen"]}})
    assert ok and {x["id"]: x["cerrado"] for x in h.listar("fime")}["T9"] is True
    uni = h.leer("fime", "universal")
    assert len(uni) == 1 and "pull/1" in uni[0]["texto"] and "files: cambio.txt" in uni[0]["texto"]
    assert flujo.cerrar_validada(mundo["cfg"], {"id": "X", "titulo": "Sin proyecto", "entrega": {}}) is False


def test_sin_fuente_de_validacion_el_hilo_se_cierra_al_entregar_como_siempre(mundo, monkeypatch):
    from agente.hilos import Hilos
    agente_falso(monkeypatch, {"decision": "simple", "resumen": "x"}, [])
    correr(mundo, tarea("[fime] #m Cambiar categorias"))                           # ApiFalsa no crea tarea de validar
    h = Hilos(mundo["cfg"].hilos_dir)
    assert {x["id"]: x["cerrado"] for x in h.listar("fime")}["T9"] is True and len(h.leer("fime", "universal")) == 1
    agente_falso(monkeypatch, {"decision": "simple", "resumen": "x"}, [])
    ids_antes = {x["id"] for x in h.listar("fime")}
    correr(mundo, tarea("[fime] #xs Otra cosa", i="T10") if False else {**tarea("[fime] #xs Otra cosa"), "id": "T10"})
    assert {x["id"] for x in h.listar("fime")} == ids_antes                        # XS sin validacion: sigue sin hilo


def test_una_pregunta_en_talla_s_abre_el_hilo_de_la_tarea(mundo, monkeypatch):
    from agente.hilos import Hilos
    agente_falso(monkeypatch, {"decision": "preguntar", "resumen": "dos lecturas", "preguntas": ["¿Quieres 'Otros' o 'Otro'?"]}, [])
    correr(mundo, tarea("[fime] #s Cambiar categorias"))
    h = Hilos(mundo["cfg"].hilos_dir).leer("fime", "T9")
    assert [m["tipo"] for m in h] == ["mensaje", "plan", "pregunta"]                # abierta: memoria para el agente aunque sea talla S


def test_la_descripcion_del_pr_lleva_toda_la_informacion(mundo, monkeypatch):
    agente_falso(monkeypatch, {"decision": "preguntar", "resumen": "x", "preguntas": ["¿Que hago? (recomendado): usar Otros"]}, [])
    correr(mundo, tarea("[fime][backend] #s Cambiar categorias"))
    (cuerpo,) = mundo["bodies"]
    for seccion in ("## What changed", "## Decisions taken by default", "recomendado", "## Files changed", "`cambio.txt`", "## Automatic checks", "## Request",
                    "Cambiar categorias", "`u/fime-backend`", "status : Open"):
        assert seccion in cuerpo, seccion


# ------------------------------------------------------------------ titulares, ficha y el resto de la pantalla
def test_titulares_una_frase_por_mensaje_sin_perder_el_texto(tmp_path):
    from agente.hilos import Hilos, frase
    h = Hilos(tmp_path)
    larga = "¿Dónde está el código de la app Fime (reloj)? 1) Ruta en este equipo 2) URL del repo (GitHub/GitLab) 3) Está en el otro equipo. " * 6
    h.anadir("fime", "T1", "usuario", '[fime] [fime] #xs En la app del reloj, las categorias de "Mercado,Transporte" cambialo por "Otros,Personal".')
    h.anadir("fime", "T1", "agente", larga, "pregunta")
    h.anadir("fime", "T1", "usuario", "Ya sabes el repo: es TeoEchavarria/fime. Haz la opcion 2.", "respuesta")
    h.anadir("fime", "T1", "entrega", "[fime] https://github.com/u/fime/pull/3 | branch claude/x | files: a.kt, b.kt | checks: ok", "hito")
    h.anadir("fime", "T1", "sistema", "Waiting for the user to validate. Internal notes...", "hito")
    h.anadir("fime", "T1", "valorador", "x", "plan", resumen="Plan escrito por el agente")
    m = h.leer("fime", "T1")
    assert [x["resumen"] for x in m] == ["Request · En la app del reloj, las categorias de \"Mercado,Transporte\" cambialo…", "Question · ¿Dónde está el código de la app Fime (reloj)?",
                                         "Your reply · Ya sabes el repo: es TeoEchavarria/fime", "Delivery · PR #3 · 2 files", "Waiting for your validation", "Plan escrito por el agente"]
    assert m[1]["texto"].startswith("¿Dónde está el código") and len(m[1]["texto"]) > 400                   # el titular reduce lo visible, no el contenido
    assert frase("## Titulo\n\nUna frase corta. Otra frase.") == "Una frase corta" and len(frase("palabra " * 50, 40)) <= 41
    assert frase("") == "" and frase("```codigo```") == ""


def test_la_ficha_no_se_mezcla_con_los_mensajes_ni_con_el_contexto_del_agente(tmp_path):
    from agente.hilos import Hilos
    h = Hilos(tmp_path)
    h.anadir("fime", "T1", "usuario", "pide algo")
    h.poner_ficha("fime", "T1", {"v": 1, "tema": "Uno", "resumen": "primera"})
    h.poner_ficha("fime", "T1", {"v": 1, "tema": "Dos", "resumen": "segunda", "avisos": ["a"]})
    assert [m["tipo"] for m in h.leer("fime", "T1")] == ["mensaje"]                                        # leer() no la trae
    assert h.ficha("fime", "T1")["tema"] == "Dos" and h.ficha("fime", "nada") is None                       # manda la ultima
    assert "Dos" not in h.contexto("fime", "T1") and "segunda" not in h.contexto("fime", "T1")              # el agente no la ve
    assert h.listar("fime")[0]["tema"] == "Dos" and h.listar("fime")[0]["mensajes"] == 1


def test_los_mensajes_largos_no_se_cortan_a_media_frase_y_las_fechas_llevan_zona(tmp_path):
    from agente.hilos import MAX_TEXTO, Hilos
    h = Hilos(tmp_path)
    m = h.anadir("fime", "T1", "agente", "palabra " * 700)
    assert MAX_TEXTO == 6000 and len(m["texto"]) == 5600 and m["t"].endswith("+00:00")


def test_cerrar_deja_un_titular_en_el_hilo_general(tmp_path):
    from agente.hilos import UNIVERSAL, Hilos
    h = Hilos(tmp_path)
    h.cerrar("fime", "T1", "Largo resumen interno con detalles. Otra cosa.", {"pr": "http://pr/1"}, titular="Migra las categorias")
    uni = h.leer("fime", UNIVERSAL)
    assert uni[0]["resumen"] == "Migra las categorias" and "Largo resumen" in uni[0]["texto"] and "[pr: http://pr/1]" in uni[0]["texto"]
    assert h.leer("fime", "T1")[-1]["resumen"] == "Closed · Migra las categorias"


def test_la_ficha_del_flujo_trae_lo_estructurado_y_la_descripcion_del_pr_es_corta(mundo, monkeypatch):
    from agente.hilos import Hilos

    def a(cfg, pol, prompt, *, esquema, sistema, cwd, usd_max, timeout, env=None, mcp=None, herramientas=True, modo="preparar", skills_texto=""):
        (cwd / "cambio.txt").write_text("x")
        return Salida(datos={"estado": "hecha", "mensaje": "Listo.", "avance": True, "tema": "Categorias del reloj", "resumen": "Renombra dos bolsillos",
                             "cambios": ["Migracion 12 a 13", "Marca Otros y Personal"], "avisos": ["No compile la migracion"], "supuestos": ["Renombrar es lo mas directo"],
                             "verificar": "Instala encima y revisa el reloj"}, usd=0.1)

    monkeypatch.setattr(flujo, "agente", a)
    api = ApiConValidacion(tareas=[tarea("[fime] #xs Cambiar categorias")])
    corrida.correr(mundo["cfg"], api, POL, "programada")
    ficha = Hilos(mundo["cfg"].hilos_dir).ficha("fime", "T9")
    assert ficha["tema"] == "Categorias del reloj" and ficha["resumen"] == "Renombra dos bolsillos" and ficha["avisos"] == ["No compile la migracion"]
    assert ficha["archivos"] == ["cambio.txt"] and {c["nombre"] for c in ficha["checks"]} >= {"changes", "secrets scan"} and all(c["ok"] for c in ficha["checks"])
    assert ficha["prs"][0]["url"].endswith("/pull/1") and ficha["estado"] == "validacion"
    cuerpo = mundo["bodies"][0]
    for seccion in ("## Summary\nRenombra dos bolsillos", "- Migracion 12 a 13", "## Heads-up\n- ⚠ No compile la migracion", "## How to check", "- ✓ changes", "## Files changed"):
        assert seccion in cuerpo, seccion
    assert api.resultados[0][1]["hilo_titular"] == "Renombra dos bolsillos"
    primero = Hilos(mundo["cfg"].hilos_dir).leer("fime", "T9")[0]
    assert primero["resumen"] == "Request · Categorias del reloj"                                          # el titular de la peticion usa el tema del agente


def test_cerrar_huerfanos_marca_como_fallidos_los_runs_que_quedaron_en_running(tmp_path):
    cfg = Config(memo_url="", workdir=tmp_path / "w", ajustes_dir=tmp_path / "a")
    cfg.workdir.mkdir()
    (cfg.workdir / "jobs-estado.json").write_text(json.dumps({"jobs": {"memo_agent": {"runs": [
        {"id": "viejo", "inicio": "2026-12-11T15:00:00+00:00", "fin": None, "estado": "Running", "tareas": [
            {"key": "a", "estado": "Succeeded"}, {"key": "b", "estado": "Running"}, {"key": "c", "estado": "Pending"}]},
        {"id": "ok", "inicio": "2026-12-11T14:00:00+00:00", "fin": "2026-12-11T14:01:00+00:00", "estado": "Succeeded", "tareas": []}]}}}))
    e = runner.Estado(cfg)
    assert e.cerrar_huerfanos() == 1 and e.cerrar_huerfanos() == 0
    viejo, ok = e.datos["jobs"]["memo_agent"]["runs"]
    assert viejo["estado"] == "Failed" and viejo["fin"] and "Interrupted" in viejo["error"] and ok["estado"] == "Succeeded"
    assert [f["estado"] for f in viejo["tareas"]] == ["Succeeded", "Failed", "Skipped"]
    assert json.loads((cfg.workdir / "jobs-estado.json").read_text())["jobs"]["memo_agent"]["runs"][0]["estado"] == "Failed"      # y queda guardado


def test_una_respuesta_desde_la_pantalla_despierta_al_agente_sin_esperar_la_vuelta(tmp_path, monkeypatch):
    from agente import declaracion, programador
    from test_runner import Api, montar
    llamadas = []
    monkeypatch.setattr(runner, "correr_job", lambda ctx, j, d, *a, **k: llamadas.append((j.clave, d)) or {"id": "1", "estado": "Succeeded", "usd": 0, "tokens": 0, "reintentar": False})
    cfg, por, ctx = montar(tmp_path, """resources:
  jobs:
    memo_agent:
      name: memo-agent
      tasks: [{task_key: a, notebook_task: {notebook_path: ./p/a.md}}]
""", {"p/a.md": "x"})
    pasos = {"n": 0}

    def dormir(s):
        pasos["n"] += 1
        if pasos["n"] == 3:
            declaracion.pedir_corrida(cfg.ajustes_dir, "memo_agent")                 # llega la respuesta de la pantalla
    programador.bucle_jobs(cfg, Api(), POL, dormir=dormir, vueltas=2, parar=lambda: pasos["n"] > 6)
    assert llamadas == [("memo_agent", "manual")]
    assert pasos["n"] <= 7                                                              # con poll_segundos=180 serian 36 pasos de 5 s por vuelta


def test_el_login_de_los_runs_huerfanos_no_toca_los_vivos_si_no_es_el_bucle_permanente(tmp_path):
    from agente import programador
    from test_runner import Api, montar
    cfg, por, ctx = montar(tmp_path, "resources:\n  jobs:\n    j:\n      name: j\n      tasks: [{task_key: a, notebook_task: {notebook_path: ./p/a.md}}]\n", {"p/a.md": "x"})
    (cfg.workdir).mkdir(exist_ok=True)
    (cfg.workdir / "jobs-estado.json").write_text(json.dumps({"jobs": {"j": {"runs": [{"id": "r", "inicio": "2026-12-11T15:00:00+00:00", "fin": None, "estado": "Running", "tareas": []}]}}}))
    programador.bucle_jobs(cfg, Api(), POL, dormir=lambda s: None, vueltas=1)         # sin `parar` (pruebas / CLI): no se cierra nada
    assert json.loads((cfg.workdir / "jobs-estado.json").read_text())["jobs"]["j"]["runs"][0]["estado"] == "Running"


# ------------------------------------------------------------------ las fuentes se ponen al dia sin correr el job
def _bucle_con_sync(tmp_path, monkeypatch, dormir, pasos_max=8):
    from agente import programador
    from test_runner import Api, montar
    llamadas, sync = [], {"n": 0}
    monkeypatch.setattr(runner, "correr_job", lambda ctx, j, d, *a, **k: llamadas.append((j.clave, d)) or {"id": "1", "estado": "Succeeded", "usd": 0, "tokens": 0, "reintentar": False})
    monkeypatch.setattr(programador, "_sincronizar_fuentes", lambda cfg: sync.__setitem__("n", sync["n"] + 1))
    cfg, por, ctx = montar(tmp_path, """resources:
  jobs:
    memo_agent:
      name: memo-agent
      tasks: [{task_key: a, notebook_task: {notebook_path: ./p/a.md}}]
""", {"p/a.md": "x"})
    pasos = {"n": 0}

    def paso(s):
        pasos["n"] += 1
        dormir(cfg, pasos["n"])
    programador.bucle_jobs(cfg, Api(), POL, dormir=paso, vueltas=2, parar=lambda: pasos["n"] > pasos_max)
    return llamadas, sync


def test_el_bucle_pone_al_dia_las_fuentes_en_cada_vuelta_sin_correr_el_job(tmp_path, monkeypatch):
    llamadas, sync = _bucle_con_sync(tmp_path, monkeypatch, lambda cfg, n: None, pasos_max=40)
    assert sync["n"] == 2 and llamadas == []                                           # una lectura por vuelta: la pantalla ve GitHub aunque el job no toque


def test_un_pedido_de_sincronizacion_pone_al_dia_las_fuentes_enseguida_y_no_corre_el_job(tmp_path, monkeypatch):
    from agente import declaracion

    def dormir(cfg, n):
        if n == 2:
            declaracion.pedir_sincronizacion(cfg.ajustes_dir)                           # el Refresh de la pantalla
    llamadas, sync = _bucle_con_sync(tmp_path, monkeypatch, dormir)
    assert llamadas == [] and sync["n"] >= 2                                           # una vuelta normal + la del pedido, sin gastar una corrida


def test_sincronizar_fuentes_sigue_con_las_demas_si_una_falla(monkeypatch, tmp_path):
    from agente import fuentes, programador
    vistas = []

    class Rota:
        id = "rota"

        def sincronizar(self):
            raise RuntimeError("token vencido")

    class Buena:
        id = "buena"

        def sincronizar(self):
            vistas.append("buena")

    class Memo:                                                                           # sin sincronizar: se salta
        id = "memo"
    monkeypatch.setattr(fuentes, "cargar", lambda cfg: type("F", (), {"lista": [Rota(), Memo(), Buena()]})())
    programador._sincronizar_fuentes(Config(memo_url="x", workdir=tmp_path / "w", ajustes_dir=tmp_path / "a"))
    assert vistas == ["buena"]


# ------------------------------------------------------------------ auto-validate: "solo prompts, confio en los cambios"
def _con_auto_validate(mundo, valor=True):
    ruta = mundo["cfg"].ajustes_dir / "proyectos.json"
    d = json.loads(ruta.read_text())
    d["proyectos"][0]["auto_validate"] = valor
    ruta.write_text(json.dumps(d))


def test_con_auto_validate_la_entrega_se_marca_para_validarse_sola_y_el_hilo_lo_dice(mundo, monkeypatch):
    from agente.hilos import Hilos
    _con_auto_validate(mundo)
    agente_falso(monkeypatch, {"decision": "simple", "resumen": "x"}, [])
    api = ApiConValidacion(tareas=[tarea("[fime] #xs Cambiar categorias")])
    corrida.correr(mundo["cfg"], api, POL, "programada")
    cuerpo = api.resultados[0][1]
    assert cuerpo["estado"] == "hecha" and cuerpo["prs"] and cuerpo["auto_validar"] is True
    textos = [m["texto"] for m in Hilos(mundo["cfg"].hilos_dir).leer("fime", "T9")]
    assert any("Auto-validate is on" in t for t in textos) and not any("Waiting for the user" in t for t in textos)


def test_sin_auto_validate_nada_cambia(mundo, monkeypatch):
    agente_falso(monkeypatch, {"decision": "simple", "resumen": "x"}, [])
    api = ApiConValidacion(tareas=[tarea("[fime] #xs Cambiar categorias")])
    corrida.correr(mundo["cfg"], api, POL, "programada")
    assert "auto_validar" not in api.resultados[0][1]


def test_cerrar_una_entrega_auto_validada_lo_deja_dicho_en_el_hilo(mundo):
    from agente.hilos import Hilos
    ok = flujo.cerrar_validada(mundo["cfg"], {"id": "T9", "titulo": "[fime] #xs Algo", "auto_validada": True, "entrega": {"prs": [], "resumen": "Hecho"}})
    ms = [m["resumen"] for m in Hilos(mundo["cfg"].hilos_dir).leer("fime", "T9")]
    assert ok and "Auto-validated · checks passed" in ms and not any("Your reply" in x for x in ms)
