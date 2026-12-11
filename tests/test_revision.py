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
