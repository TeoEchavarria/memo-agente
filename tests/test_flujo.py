"""Flujo por proyecto con git de verdad (remoto local) y agentes falsos."""
import json
import subprocess
import threading

import pytest

from agente import corrida, entrega, eventos, flujo, repos
from agente.config import Config, Politica
from agente.ejecutor import Salida
from agente.esquemas import ESQUEMA_PLAN, ESQUEMA_SUBTAREA
from agente.hilos import Hilos
from falsos import ApiFalsa

POL = Politica(herramientas=("Read",), servidores_mcp={})
GITENV = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"}


def sh(args, cwd):
    import os
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, env={**os.environ, **GITENV})


@pytest.fixture
def mundo(tmp_path, monkeypatch):
    remoto = tmp_path / "remoto"
    remoto.mkdir()
    sh(["init", "-b", "main"], remoto)
    (remoto / "README.md").write_text("hola\n")
    sh(["add", "."], remoto)
    sh(["commit", "-m", "inicio"], remoto)
    aj = tmp_path / "aj"
    aj.mkdir()
    (aj / "proyectos.json").write_text(json.dumps({"proyectos": [{"id": "web", "repo": "u/web", "max_agentes": 3}]}))
    (tmp_path / "p").mkdir()
    (tmp_path / "p" / "sistema.md").write_text("S")
    cfg = Config(memo_url="http://x", workdir=tmp_path / "w", prompts_dir=tmp_path / "p", ajustes_dir=aj)
    real = repos.asegurar_clon
    monkeypatch.setattr(repos, "asegurar_clon", lambda rd, p, tk="", remoto_=None: real(rd, p, tk, remoto=str(remoto)))
    monkeypatch.setenv("GITHUB_TOKEN", "t")
    prs = []
    monkeypatch.setattr(entrega, "abrir_pr", lambda p, rama, titulo, cuerpo, token, cliente=None: prs.append((rama, titulo, cuerpo)) or f"https://github.com/u/web/pull/{len(prs)}")
    evf = tmp_path / "ev.jsonl"
    monkeypatch.setenv(eventos.VARIABLE, str(evf))
    return {"cfg": cfg, "remoto": remoto, "prs": prs, "eventos": evf}


def tarea(titulo, i="T1", **kw):
    return {"id": i, "titulo": titulo, "notas": "", "estado": "nueva", "hilo": [], "accion": None, **kw}


def correr(mundo, t):
    api = ApiFalsa(tareas=[t])
    corrida.correr(mundo["cfg"], api, POL, "programada")
    return api


def tipos(mundo):
    return [e["tipo"] for e in eventos.leer(mundo["eventos"])[0]]


def agente_falso(monkeypatch, plan=None, escribe=None, llamadas=None):
    """plan: respuesta de la valoracion. escribe(cwd, n): lo que 'hace' el agente en su worktree (n = nº de llamada)."""
    n = {"i": 0}

    def a(cfg, pol, prompt, *, esquema, sistema, cwd, usd_max, timeout, env=None, mcp=None, herramientas=True, modo="preparar", **_):
        if llamadas is not None:
            llamadas.append((esquema is ESQUEMA_PLAN, str(cwd), prompt))
        if esquema is ESQUEMA_PLAN:
            return Salida(datos=plan, usd=0.01)
        n["i"] += 1
        (escribe or (lambda c, i: (c / "cambio.txt").write_text("x")))(cwd, n["i"])
        return Salida(datos={"estado": "hecha", "mensaje": "hecho", "avance": True}, usd=0.1, tokens=10)

    monkeypatch.setattr(flujo, "agente", a)


def test_xs_va_directo_sin_valorar_ni_hilo_y_abre_pr_borrador(mundo, monkeypatch):
    llam = []
    agente_falso(monkeypatch, llamadas=llam)
    api = correr(mundo, tarea("[web] #xs Cambiar footer"))
    assert [l[0] for l in llam] == [False]                                  # solo el agente de trabajo, sin valoracion
    tid, cuerpo = api.resultados[0]
    assert cuerpo["estado"] == "hecha" and "Draft PR: https://github.com/u/web/pull/1" in cuerpo["mensaje"]
    assert cuerpo["prs"] == ["https://github.com/u/web/pull/1"]                  # la fuente lo usa para crear la tarea de validar
    assert mundo["prs"][0][0] == "claude/t1"
    assert "claude/t1" in subprocess.run(["git", "branch"], cwd=mundo["remoto"], capture_output=True, text=True).stdout
    assert not (mundo["cfg"].hilos_dir / "web").exists()                    # XS no usa hilo
    assert {"proyecto", "talla", "rama", "agente_inicia", "archivo_modificado", "validacion", "pr", "resultado"} <= set(tipos(mundo))


def test_m_pregunta_y_el_hilo_guarda_la_pregunta_sin_crear_worktree(mundo, monkeypatch):
    agente_falso(monkeypatch, plan={"decision": "preguntar", "resumen": "Falta saber el color", "preguntas": ["¿Qué color?"]})
    api = correr(mundo, tarea("[web] #m Cambiar color"))
    tid, cuerpo = api.resultados[0]
    assert cuerpo["estado"] == "espera_usuario" and "¿Qué color?" in cuerpo["mensaje"]
    h = Hilos(mundo["cfg"].hilos_dir).leer("web", "T1")
    assert [m["tipo"] for m in h] == ["mensaje", "plan", "pregunta"]
    assert not (mundo["cfg"].espacio_dir / "T1" / "repo").exists() and mundo["prs"] == []


def test_la_respuesta_de_teo_entra_al_hilo_y_no_se_vuelve_a_preguntar_a_ciegas(mundo, monkeypatch):
    llam = []
    agente_falso(monkeypatch, plan={"decision": "simple", "resumen": "Cambiar a azul"}, llamadas=llam)
    t = tarea("[web] #m Cambiar color", hilo=[{"rol": "usuario", "texto": "Azul"}])
    api = correr(mundo, t)
    assert api.resultados[0][1]["estado"] == "hecha"
    assert "[usuario/respuesta] Azul" in llam[1][2]                         # el agente de trabajo ve la respuesta en su contexto


def test_m_completo_cierra_el_hilo_con_un_resumen_en_el_universal(mundo, monkeypatch):
    agente_falso(monkeypatch, plan={"decision": "simple", "resumen": "Un cambio pequeño"})
    correr(mundo, tarea("[web] #m Cambiar footer"))
    h = Hilos(mundo["cfg"].hilos_dir)
    assert h.leer("web", "T1")[-1]["tipo"] == "cierre"
    uni = h.leer("web", "universal")
    assert len(uni) == 1 and "pull/1" in uni[0]["texto"]
    # el siguiente agente del proyecto ve el cierre como historial, no el hilo completo
    assert "PROJECT HISTORY" in h.contexto("web", "T2") and "Un cambio pequeño" not in h.contexto("web", "T2").split("PROJECT HISTORY")[0]


def test_validacion_fallida_sube_la_talla_y_reintenta_con_el_motivo(mundo, monkeypatch):
    llam = []

    def escribe(cwd, i):
        if i == 1:
            (cwd / ".env").write_text("X=1\n")
        else:
            (cwd / ".env").unlink()
            (cwd / "ok.txt").write_text("ok")

    agente_falso(monkeypatch, escribe=escribe, llamadas=llam)
    api = correr(mundo, tarea("[web] #xs Cambiar"))
    assert api.resultados[0][1]["estado"] == "hecha"
    assert "forbidden files" in llam[1][2] and tipos(mundo).count("validacion") == 2
    assert any("raised to S after failed checks" in e["texto"] for e in eventos.leer(mundo["eventos"])[0])


def test_validacion_que_sigue_fallando_no_abre_pr(mundo, monkeypatch):
    agente_falso(monkeypatch, escribe=lambda c, i: (c / ".env").write_text("X=1"))
    api = correr(mundo, tarea("[web] #xs Cambiar"))
    est, msg = api.resultados[0][1]["estado"], api.resultados[0][1]["mensaje"]
    assert est == "espera_usuario" and "did not open a pull request" in msg and mundo["prs"] == []


def test_paralelo_corre_a_la_vez_lo_que_no_choca_y_fusiona(mundo, monkeypatch):
    plan = {"decision": "paralelo", "resumen": "dos partes", "subtareas": [
        {"id": "ui", "objetivo": "arreglar ui", "archivos": ["src/ui"]}, {"id": "api", "objetivo": "arreglar api", "archivos": ["src/api"]}]}
    barrera = threading.Barrier(2, timeout=10)                              # si no corren a la vez, la barrera revienta
    n = {"hecho": 0}

    def a(cfg, pol, prompt, *, esquema, sistema, cwd, usd_max, timeout, env=None, mcp=None, herramientas=True, modo="preparar", **_):
        if esquema is ESQUEMA_PLAN:
            return Salida(datos=plan)
        if esquema is ESQUEMA_SUBTAREA:
            barrera.wait()
            d = cwd.name.replace("agente-", "")
            (cwd / "src" / d).mkdir(parents=True, exist_ok=True)
            (cwd / "src" / d / "x.txt").write_text(d)
            return Salida(datos={"estado": "hecha", "resumen": f"hice {d}", "mensajes": [{"para": "todos", "texto": f"{d} listo"}]}, usd=0.1)
        return Salida(datos={"estado": "hecha", "mensaje": "ok", "avance": True})

    monkeypatch.setattr(flujo, "agente", a)
    api = correr(mundo, tarea("[web] #l Dos cosas"))
    assert api.resultados[0][1]["estado"] == "hecha", api.resultados
    clon = mundo["cfg"].espacio_dir / "T1" / "repo"
    assert (clon / "src" / "ui" / "x.txt").exists() and (clon / "src" / "api" / "x.txt").exists()
    textos = [m["texto"] for m in Hilos(mundo["cfg"].hilos_dir).leer("web", "T1")]
    assert "to todos: ui listo" in textos and "hice api" in textos


def test_paralelo_serializa_lo_que_choca_y_el_segundo_lee_al_primero(mundo, monkeypatch):
    plan = {"decision": "paralelo", "resumen": "chocan", "subtareas": [
        {"id": "a", "objetivo": "primero", "archivos": ["src/m.py"]}, {"id": "b", "objetivo": "segundo", "archivos": ["src/m.py"]}]}
    vistos = []

    def a(cfg, pol, prompt, *, esquema, sistema, cwd, usd_max, timeout, env=None, mcp=None, herramientas=True, modo="preparar", **_):
        if esquema is ESQUEMA_PLAN:
            return Salida(datos=plan)
        if esquema is ESQUEMA_SUBTAREA:
            d = cwd.name.replace("agente-", "")
            vistos.append((d, "to b: renombre foo" in prompt, (cwd / "src" / "m.py").exists()))
            (cwd / "src").mkdir(exist_ok=True)
            (cwd / "src" / "m.py").write_text(d if d == "a" else "a+b")
            return Salida(datos={"estado": "hecha", "resumen": f"{d} listo", "mensajes": [{"para": "b", "texto": "renombre foo"}] if d == "a" else []})
        return Salida(datos={"estado": "hecha", "mensaje": "ok", "avance": True})

    monkeypatch.setattr(flujo, "agente", a)
    api = correr(mundo, tarea("[web] #l Choque"))
    assert api.resultados[0][1]["estado"] == "hecha", api.resultados
    assert vistos == [("a", False, False), ("b", True, True)]               # b corre despues y ya ve el archivo y el mensaje de a
