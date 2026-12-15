"""Proyecto con varios repos (`[proyecto][repo]`), sondeo del repo, auto-registro desde GitHub y flujo con un PR por repo."""
import json
import os
import subprocess

import httpx
import pytest

from agente import corrida, entrega, eventos, flujo, github, proyectos, recon, repos
from agente.config import Config, Politica
from agente.ejecutor import Salida
from agente.esquemas import ESQUEMA_PLAN
from agente.hilos import Hilos
from falsos import ApiFalsa

POL = Politica(herramientas=("Read", "Write", "Edit"), servidores_mcp={}, bash=("git status:*",))
GITENV = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"}


def sh(args, cwd):
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, env={**os.environ, **GITENV})


def hacer_remoto(base, nombre, archivos):
    r = base / nombre
    r.mkdir()
    sh(["init", "-b", "main"], r)
    for ruta, texto in archivos.items():
        (r / ruta).parent.mkdir(parents=True, exist_ok=True)
        (r / ruta).write_text(texto)
    sh(["add", "."], r)
    sh(["commit", "-m", "inicio"], r)
    return r


PROYECTO = {"id": "fime", "repos": [{"alias": "fime", "repo": "u/fime"}, {"alias": "backend", "repo": "u/fime-backend", "rama_base": "main", "validar": ["true"]}]}


# ------------------------------------------------------------------ modelo y resolver
def test_un_proyecto_con_dos_repos_y_los_segundos_corchetes():
    p = proyectos._proyecto(PROYECTO)
    assert [r.alias for r in p.repos] == ["fime", "backend"] and p.repo == "u/fime" and p.otros[0].validar == ("true",)
    ps = {"fime": p}
    s = proyectos.resolver("[fime] #s Cambiar categorias", ps)
    assert s.vista.repo == "u/fime" and s.vista.carpeta == "fime" and not s.repo_explicito and s.titulo == "Cambiar categorias"
    s = proyectos.resolver("[fime][backend] #m Nuevo endpoint", ps)
    assert s.vista.repo == "u/fime-backend" and s.vista.carpeta == "fime--backend" and s.vista.validar == ("true",) and s.repo_explicito and s.talla == "m"
    assert proyectos.resolver("[Fime][fime-backend] x", ps).vista.alias == "backend"          # por el nombre del repo, sin importar mayusculas
    assert proyectos.resolver("[fime][u/fime-backend] x", ps).vista.alias == "backend"
    mala = proyectos.resolver("[fime][nada] x", ps)
    assert mala.vista is None and "nada" in mala.error and "fime, backend" in mala.error and mala.proyecto is p
    assert proyectos.resolver("[otro][x] algo", ps).error.startswith("proyecto desconocido") and proyectos.resolver("[otro][x] algo", ps).titulo == "algo"


def test_formato_anterior_se_lee_como_un_repo_y_se_escribe_en_el_nuevo(tmp_path):
    (tmp_path / "proyectos.json").write_text(json.dumps({"proyectos": [{"id": "fime", "repo": "u/fime", "rama_base": "dev", "validar": ["pytest -q"]}]}))
    p = proyectos.cargar_proyectos(tmp_path, tmp_path)["fime"]
    assert p.repos == (proyectos.Repo("fime", "u/fime", "dev", ("pytest -q",), "", (proyectos.Rama("dev", ambiente="dev"),)),)
    proyectos.guardar(tmp_path, tmp_path, "fime", {"repos": [{"repo": "u/fime", "rama_base": "dev"}, {"repo": "u/fime-backend"}], "ambientes": ["preview"]})
    d = json.loads((tmp_path / "proyectos.json").read_text())["proyectos"][0]
    assert [r["alias"] for r in d["repos"]] == ["fime", "backend"] and d["repo"] == "u/fime" and d["rama_base"] == "dev"
    assert proyectos.cargar_proyectos(tmp_path, tmp_path)["fime"].otros[0].repo == "u/fime-backend"


def test_validar_rechaza_alias_repetidos_y_demasiados_repos():
    with pytest.raises(ValueError, match="different alias"):
        proyectos.validar("fime", {"repos": [{"repo": "u/a", "alias": "x"}, {"repo": "u/b", "alias": "x"}]})
    with pytest.raises(ValueError, match="up to 8"):
        proyectos.validar("fime", {"repos": [{"repo": f"u/r{i}", "alias": f"r{i}"} for i in range(9)]})
    with pytest.raises(ValueError, match="owner/name"):
        proyectos.validar("fime", {"repos": [{"repo": "sin-barra"}]})


def test_descubrir_agrupa_el_repo_exacto_y_los_con_prefijo():
    def h(req):
        return httpx.Response(200, json=[
            {"full_name": "u/fime-backend", "default_branch": "main", "permissions": {"push": True}},
            {"full_name": "u/fimex", "default_branch": "main", "permissions": {"push": True}},
            {"full_name": "u/fime", "default_branch": "dev", "permissions": {"push": True}},
            {"full_name": "o/fime-docs", "default_branch": "main", "permissions": {"push": False}}])
    c = httpx.Client(transport=httpx.MockTransport(h))
    cuerpo = github.descubrir_proyecto("fime", "tok", c)
    assert cuerpo == {"repos": [{"alias": "fime", "repo": "u/fime", "rama_base": "dev"}, {"alias": "backend", "repo": "u/fime-backend", "rama_base": "main"}]}
    assert github.descubrir_proyecto("zzz", "tok", c) is None


# ------------------------------------------------------------------ sondeo
def test_recon_encuentra_los_archivos_del_pedido_sin_pasar_por_el_arbol_de_trabajo(tmp_path):
    r = hacer_remoto(tmp_path, "r", {"README.md": "# Fime\nApp de finanzas\n", "reloj/Categorias.kt": 'val c = listOf("Mercado", "Transporte")\n',
                                     "app/Otro.kt": "val x = 1\n"})
    clon = tmp_path / "clon"
    subprocess.run(["git", "clone", str(r), str(clon)], check=True, capture_output=True)
    sh(["fetch", "origin"], clon)
    p = proyectos.Proyecto(id="fime", repo="u/fime")
    s = recon.sondear(clon, p, 'En la app del reloj, las categorias de "Mercado,Transporte" cambialo por "Otros,Personal"')
    assert "reloj/Categorias.kt" in s["candidatos"] and "app/Otro.kt" not in s["candidatos"] and s["archivos"] == 3
    assert "App de finanzas" in s["texto"] and "reloj/" in s["texto"] and "Mercado" in s["texto"]
    assert recon.palabras_clave("Cambiar el botón de la app") == ["boton"]
    vacio = recon.sondear(clon, p, "xyzzy plugh")
    assert vacio["candidatos"] == [] and "No file or line matched" in vacio["texto"]


# ------------------------------------------------------------------ auto-registro
def test_autoregistrar_usa_github_y_guarda(tmp_path, monkeypatch):
    aj = tmp_path / "aj"
    aj.mkdir()
    (aj / "conexiones.json").write_text(json.dumps({"github": {"token": "ghp_" + "x" * 30}}))
    cfg = Config(memo_url="http://x", workdir=tmp_path / "w", ajustes_dir=aj)
    monkeypatch.setattr(github, "descubrir_proyecto", lambda pid, tk, c=None: {"repos": [{"alias": pid, "repo": f"u/{pid}", "rama_base": "main"}]} if pid == "fime" else None)
    ps = {}
    assert corrida._autoregistrar(cfg, "[fime] #s algo", ps) and "fime" in ps
    assert json.loads((aj / "proyectos.json").read_text())["proyectos"][0]["repos"][0]["repo"] == "u/fime"
    assert not corrida._autoregistrar(cfg, "[nada] algo", {}) and not corrida._autoregistrar(cfg, "sin etiqueta", {})
    (aj / "conexiones.json").write_text("{}")
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    assert not corrida._autoregistrar(cfg, "[fime] x", {})                 # sin token de GitHub no se busca


# ------------------------------------------------------------------ flujo con dos repos
@pytest.fixture
def mundo(tmp_path, monkeypatch):
    remotos = {"u/fime": hacer_remoto(tmp_path, "fime", {"README.md": "app\n"}), "u/fime-backend": hacer_remoto(tmp_path, "fime-backend", {"README.md": "api\n"})}
    aj = tmp_path / "aj"
    aj.mkdir()
    (aj / "proyectos.json").write_text(json.dumps({"proyectos": [PROYECTO]}))
    (tmp_path / "p").mkdir()
    (tmp_path / "p" / "sistema.md").write_text("S")
    cfg = Config(memo_url="http://x", workdir=tmp_path / "w", prompts_dir=tmp_path / "p", ajustes_dir=aj)
    real = repos.asegurar_clon
    monkeypatch.setattr(repos, "asegurar_clon", lambda rd, p, tk="", remoto_=None: real(rd, p, tk, remoto=str(remotos[p.repo])))
    monkeypatch.setenv("GITHUB_TOKEN", "t")
    prs, cuerpos, bodies = [], [], []
    monkeypatch.setattr(entrega, "abrir_pr", lambda p, rama, titulo, cuerpo, token, cliente=None: (prs.append(p.repo), bodies.append(cuerpo)) and f"https://github.com/{p.repo}/pull/{len(prs)}")
    monkeypatch.setattr(entrega, "actualizar_cuerpo", lambda p, url, cuerpo, token, cliente=None: cuerpos.append((p.repo, cuerpo)) or True)
    evf = tmp_path / "ev.jsonl"
    monkeypatch.setenv(eventos.VARIABLE, str(evf))
    return {"cfg": cfg, "prs": prs, "cuerpos": cuerpos, "eventos": evf, "remotos": remotos, "bodies": bodies}


def tarea(titulo, **kw):
    return {"id": "T9", "titulo": titulo, "notas": "", "estado": "nueva", "hilo": [], "accion": None, **kw}


def agente_falso(monkeypatch, plan, vistos):
    def a(cfg, pol, prompt, *, esquema, sistema, cwd, usd_max, timeout, env=None, mcp=None, herramientas=True, modo="preparar", skills_texto=""):
        vistos.append({"plan": esquema is ESQUEMA_PLAN, "cwd": str(cwd), "tools": pol.herramientas, "bash": pol.bash, "herr": herramientas,
                       "skills": skills_texto, "prompt": prompt})
        if esquema is ESQUEMA_PLAN:
            return Salida(datos=plan, usd=0.01)
        (cwd / "cambio.txt").write_text(cwd.name)
        return Salida(datos={"estado": "hecha", "mensaje": f"hecho en {cwd.name}", "avance": True}, usd=0.1)
    monkeypatch.setattr(flujo, "agente", a)


def correr(mundo, t):
    api = ApiFalsa(tareas=[t])
    corrida.correr(mundo["cfg"], api, POL, "programada")
    return api


def test_segundo_corchete_elige_el_repo_y_la_valoracion_lee_sin_poder_escribir(mundo, monkeypatch):
    vistos = []
    agente_falso(monkeypatch, {"decision": "simple", "resumen": "cambio chico"}, vistos)
    api = correr(mundo, tarea("[fime][backend] #s Agregar endpoint"))
    assert api.resultados[0][1]["estado"] == "hecha" and mundo["prs"] == ["u/fime-backend"]          # solo el repo pedido
    plan, trabajo = vistos
    assert plan["plan"] and plan["herr"] and plan["tools"] == ("Read", "Glob", "Grep") and plan["bash"] == ()        # solo lectura
    assert plan["cwd"].endswith("/sondeo") and "REPOSITORY SURVEY of u/fime-backend" in plan["prompt"] and "Skill: repo-recon" in plan["skills"]
    assert "OTHER REPOSITORIES" in trabajo["prompt"] and "fime = u/fime" in trabajo["prompt"] and trabajo["cwd"].endswith("/repo-backend")
    assert not (mundo["cfg"].espacio_dir / "T9" / "sondeo").exists()                                 # el worktree de lectura se quita
    assert "claude/t9" in subprocess.run(["git", "branch"], cwd=mundo["remotos"]["u/fime-backend"], capture_output=True, text=True).stdout


def test_un_pr_por_repo_enlazados_cuando_la_valoracion_toca_los_dos(mundo, monkeypatch):
    vistos = []
    agente_falso(monkeypatch, {"decision": "simple", "resumen": "cambia app y api", "repos": ["fime", "backend"]}, vistos)
    api = correr(mundo, tarea("[fime] #m Nueva categoria en app y api"))
    est, msg = api.resultados[0][1]["estado"], api.resultados[0][1]["mensaje"]
    assert est == "hecha" and sorted(mundo["prs"]) == ["u/fime", "u/fime-backend"]
    assert "[fime] Draft PR: https://github.com/u/fime/pull/1" in msg and "[backend] Draft PR: https://github.com/u/fime-backend/pull/2" in msg
    assert len(mundo["cuerpos"]) == 2 and all("Related pull requests" in c and "pull/1" in c and "pull/2" in c for _, c in mundo["cuerpos"])   # cada PR enlaza al otro
    uni = Hilos(mundo["cfg"].hilos_dir).leer("fime", "universal")
    assert len(uni) == 1 and "pr fime" in uni[0]["texto"] and "pr backend" in uni[0]["texto"]        # un hilo por proyecto, con los dos PR
    assert [v["cwd"].rsplit("/", 1)[1] for v in vistos if not v["plan"]] == ["repo", "repo-backend"]


def test_repo_desconocido_pregunta_con_las_opciones_sin_gastar(mundo, monkeypatch):
    vistos = []
    agente_falso(monkeypatch, {"decision": "simple", "resumen": "x"}, vistos)
    api = correr(mundo, tarea("[fime][web] #s algo"))
    est, msg = api.resultados[0][1]["estado"], api.resultados[0][1]["mensaje"]
    assert est == "espera_usuario" and "fime, backend" in msg and vistos == [] and mundo["prs"] == []


def test_nunca_se_pregunta_donde_esta_el_codigo(mundo, monkeypatch):
    vistos = []
    agente_falso(monkeypatch, {"decision": "preguntar", "resumen": "Falta el repo", "preguntas": ["¿Dónde está el código de la app Fime?", "Where is the source code?"]}, vistos)
    api = correr(mundo, tarea("[fime] #s Cambiar categorias"))
    assert api.resultados[0][1]["estado"] == "hecha" and mundo["prs"] == ["u/fime"]                   # las preguntas de ubicacion se descartan y sigue
    assert any("Questions dropped" in e["texto"] for e in eventos.leer(mundo["eventos"])[0])


def test_una_pregunta_de_producto_si_pasa(mundo, monkeypatch):
    agente_falso(monkeypatch, {"decision": "preguntar", "resumen": "Hay dos lecturas", "preguntas": ["¿Quieres 'Otros' o 'Otro' en Categorias.kt?"]}, [])
    api = correr(mundo, tarea("[fime] #s Cambiar categorias"))
    assert api.resultados[0][1]["estado"] == "espera_usuario" and "Categorias.kt" in api.resultados[0][1]["mensaje"] and mundo["prs"] == []


def test_una_pregunta_con_opcion_recomendada_no_se_hace_y_el_agente_actua(mundo, monkeypatch):
    vistos = []
    agente_falso(monkeypatch, {"decision": "preguntar", "resumen": "Los bolsillos vienen del telefono",
                               "preguntas": ["¿Que hago? 1) Nada en codigo 2) Cambiar el codigo (recomendado): crear Otros y Personal por defecto en reloj/Categorias.kt"]}, vistos)
    api = correr(mundo, tarea("[fime] #s Cambiar categorias del reloj"))
    assert api.resultados[0][1]["estado"] == "hecha" and mundo["prs"] == ["u/fime"]               # no pregunto: eligio la recomendada y entrego
    trabajo = [v for v in vistos if not v["plan"]][0]
    assert "OPEN QUESTIONS YOU MUST RESOLVE YOURSELF" in trabajo["prompt"] and "(recomendado)" in trabajo["prompt"] and "state every assumption" in trabajo["prompt"]
    assert "PREFER FINISHING" in trabajo["prompt"]
    assert any("Proceeding with the recommended default" in e["texto"] for e in eventos.leer(mundo["eventos"])[0])
    assert "PREFER ACTING" in [v for v in vistos if v["plan"]][0]["prompt"]


def test_mezcla_de_preguntas_solo_se_hacen_las_que_no_tienen_opcion(mundo, monkeypatch):
    agente_falso(monkeypatch, {"decision": "preguntar", "resumen": "dos dudas",
                               "preguntas": ["¿Texto en ingles o español? Por defecto: español", "¿Se cobra por esta funcion o es gratis?"]}, [])
    api = correr(mundo, tarea("[fime] #s Agregar funcion"))
    est, msg = api.resultados[0][1]["estado"], api.resultados[0][1]["mensaje"]
    assert est == "espera_usuario" and "¿Se cobra" in msg and "Por defecto" not in msg and mundo["prs"] == []
