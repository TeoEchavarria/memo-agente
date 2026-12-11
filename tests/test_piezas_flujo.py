"""Hilos, planificador, candados, validacion, entrega y memoria Engram: las piezas del flujo, por separado."""
import json
import os
import stat
import subprocess
import time

import httpx
import pytest

from agente import candados, engram, entrega, planificador, repos, validacion
from agente.config import Politica
from agente.ejecutor import herramientas_permitidas
from agente.hilos import UNIVERSAL, Hilos
from agente.proyectos import Proyecto


# ------------------------------------------------------------------ hilos
def test_hilo_propio_y_universal_solo_se_escribe_al_cerrar_con_exito(tmp_path):
    h = Hilos(tmp_path)
    h.anadir("web", "T1", "usuario", "cambiar footer")
    h.anadir("web", "T1", "valorador", "plan", "plan")
    assert h.leer("web", UNIVERSAL) == []
    h.cerrar("web", "T1", "Footer cambiado", {"pr": "http://pr/1"}, ok=False)
    assert h.leer("web", UNIVERSAL) == [] and h.leer("web", "T1")[-1]["tipo"] == "cierre"       # un cierre fallido no contamina
    h.cerrar("web", "T1", "Footer cambiado", {"pr": "http://pr/1"})
    uni = h.leer("web", UNIVERSAL)
    assert len(uni) == 1 and "[pr: http://pr/1]" in uni[0]["texto"]
    assert {x["id"] for x in h.listar("web")} == {"universal", "T1"}


def test_contexto_es_corto_ordenado_y_con_tope(tmp_path):
    h = Hilos(tmp_path)
    for i in range(10):
        h.cerrar("web", f"R{i}", f"cierre {i}")
    for i in range(30):
        h.anadir("web", "T1", "agente-1", f"mensaje {i} " + "x" * 300)
    c = h.contexto("web", "T1")
    assert "cierre 9" in c or "mensaje 29" in c
    assert len(c) <= 4004 and c.startswith("...")
    assert "mensaje 29" in c                                   # el recorte conserva lo mas reciente


def test_contexto_solo_trae_los_ultimos_cierres(tmp_path):
    h = Hilos(tmp_path)
    for i in range(10):
        h.cerrar("web", f"R{i}", f"cierre {i}")
    c = h.contexto("web", "T1")
    assert "cierre 9" in c and "cierre 5" not in c


def test_espejar_no_duplica_y_nombres_invalidos_se_rechazan(tmp_path):
    h = Hilos(tmp_path)
    assert h.espejar("web", "T1", [{"rol": "usuario", "texto": "Azul"}]) == 1
    assert h.espejar("web", "T1", [{"rol": "usuario", "texto": "Azul"}]) == 0
    with pytest.raises(ValueError):
        h.anadir("../x", "T1", "a", "b")
    assert h.leer("web", "../x") == []


# ------------------------------------------------------------------ planificador
def test_chocan_por_archivo_o_por_directorio_contenedor():
    assert planificador.chocan(["src/a.py"], ["src/a.py"])
    assert planificador.chocan(["src"], ["src/a.py"]) and planificador.chocan(["src/a.py"], ["src"])
    assert not planificador.chocan(["src/a.py"], ["src/ab.py"]) and not planificador.chocan(["ui"], ["api"])
    assert planificador.chocan(["."], ["x"])


def test_niveles_agrupan_lo_que_no_choca_y_respetan_el_tope():
    s = [{"id": "a", "archivos": ["ui"]}, {"id": "b", "archivos": ["api"]}, {"id": "c", "archivos": ["ui/x"]}, {"id": "d", "archivos": ["docs"]}]
    assert [[x["id"] for x in n] for n in planificador.niveles(s, 3)] == [["a", "b", "d"], ["c"]]
    assert [[x["id"] for x in n] for n in planificador.niveles(s, 2)] == [["a", "b"], ["c", "d"]]
    assert [[x["id"] for x in n] for n in planificador.niveles([{"id": "x"}, {"id": "y", "archivos": ["z"]}], 4)] == [["x"], ["y"]]  # sin archivos = puede tocar todo
    assert planificador.colisiones(s) == [("a", "c")]


# ------------------------------------------------------------------ candados
def test_candado_todo_o_nada_con_ttl(tmp_path):
    c = candados.Candados(tmp_path, ttl=1)
    assert c.reclamar("web", ["a", "b"], "T1:x") == []
    assert c.reclamar("web", ["b", "c"], "T1:y") == ["b"]                  # b es de otro: no se reclama nada
    assert c.reclamar("web", ["c"], "T1:y") == []                          # y c quedo libre
    c.liberar("web", "T1:x")
    assert c.reclamar("web", ["a", "b"], "T1:z") == []
    time.sleep(1.1)
    assert c.reclamar("web", ["a", "b"], "T1:w") == []                     # vencieron solos


# ------------------------------------------------------------------ validacion
def test_prohibidos_y_secretos_sin_devolver_el_valor():
    assert validacion.archivos_prohibidos(["src/a.py", ".env", "k/id_rsa", "a/b.pem", ".github/workflows/ci.yml"]) == [".env", "k/id_rsa", "a/b.pem", ".github/workflows/ci.yml"]
    diff = "+++ b/x\n+token = 'ghp_" + "a" * 36 + "'\n+aws AKIA" + "A" * 16 + "\n-vieja linea\n+normal\n"
    assert validacion.secretos_en(diff) == ["AWS access key", "GitHub token", "hard-coded credential"]     # el token cae en dos reglas a la vez
    assert validacion.secretos_en("+# api_key = os.environ['K']\n") == []


def _repo(tmp_path):
    env = {**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"}
    r = tmp_path / "r"
    r.mkdir()
    for a in (["init", "-b", "main"], ["commit", "--allow-empty", "-m", "i"]):
        subprocess.run(["git", *a], cwd=r, check=True, capture_output=True, env=env)
    w = tmp_path / "w"
    subprocess.run(["git", "clone", str(r), str(w)], check=True, capture_output=True, env=env)
    return w


def test_comprobar_corre_los_comandos_del_proyecto_sin_el_token(tmp_path, monkeypatch):
    w = _repo(tmp_path)
    (w / "a.txt").write_text("ok")
    repos.confirmar(w, "cambio")
    monkeypatch.setenv("GITHUB_TOKEN", "secreto")
    sin_token = "sh -c 'test -z \"$GITHUB_TOKEN\"'"
    p = Proyecto(id="r", repo="u/r", validar=("true", sin_token, "false"))
    res = validacion.comprobar(w, p)
    por = {c["nombre"]: c["ok"] for c in res.comprobaciones}
    assert por["changes"] and por["secrets scan"] and por["true"] and por[sin_token] and por["false"] is False
    assert not res.ok and [c["nombre"] for c in res.fallos()] == ["false"]


def test_sin_cambios_no_pasa(tmp_path):
    res = validacion.comprobar(_repo(tmp_path), Proyecto(id="r", repo="u/r"))
    assert not res.ok and res.comprobaciones[0]["nombre"] == "changes"


# ------------------------------------------------------------------ entrega
def test_abrir_pr_en_borrador_y_reutiliza_el_existente():
    vistos = []

    def h(req):
        vistos.append((req.method, req.url.path, json.loads(req.content) if req.content else None, req.headers["authorization"]))
        if req.method == "POST" and len(vistos) == 1:
            return httpx.Response(201, json={"html_url": "http://pr/9"})
        if req.method == "POST":
            return httpx.Response(422, json={"message": "exists"})
        return httpx.Response(200, json=[{"html_url": "http://pr/2"}])

    c = httpx.Client(transport=httpx.MockTransport(h))
    p = Proyecto(id="r", repo="u/r")
    assert entrega.abrir_pr(p, "claude/t1", "T", "B", "tok", c) == "http://pr/9"
    assert vistos[0][2]["draft"] is True and vistos[0][2]["base"] == "main" and vistos[0][3] == "Bearer tok"
    assert entrega.abrir_pr(p, "claude/t1", "T", "B", "tok", c) == "http://pr/2"


def test_solo_se_empuja_a_ramas_claude(tmp_path):
    with pytest.raises(repos.ErrorGit):
        repos.empujar(tmp_path, "main", "t")


# ------------------------------------------------------------------ engram
def test_engram_solo_lectura_para_agentes_y_escritura_para_el_agente_de_memoria(tmp_path, monkeypatch):
    monkeypatch.setenv("PATH", "/nonexistent")
    assert engram.mcp_proyecto(tmp_path / "e", "web", tmp_path / "m.json") is None       # sin binario: el flujo sigue sin memoria
    b = tmp_path / "bin"
    b.mkdir()
    (b / "engram").write_text("#!/bin/sh\n")
    (b / "engram").chmod(0o755)
    monkeypatch.setenv("PATH", str(b))
    ruta, tools = engram.mcp_proyecto(tmp_path / "e", "web", tmp_path / "x" / "m.json")
    decl = json.loads(ruta.read_text())["mcpServers"]["engram"]
    assert decl["args"] == ["mcp"] and decl["env"]["ENGRAM_DATA_DIR"] == str(tmp_path / "e" / "web")
    assert stat.S_IMODE(ruta.stat().st_mode) == 0o600
    assert "mem_save" not in tools["engram"] and "mem_search" in tools["engram"]
    assert "mem_save" in engram.mcp_proyecto(tmp_path / "e", "web", tmp_path / "w.json", escritura=True)[1]["engram"]
    pol = Politica(herramientas=("Read",), servidores_mcp={})
    for modo in ("preparar", "ejecutar"):           # ni siquiera una tarea aprobada abre el servidor completo
        permitidas = herramientas_permitidas(pol, ruta, modo, tools)
        assert "mcp__engram__mem_search" in permitidas and "mcp__engram" not in permitidas and "mcp__engram__mem_save" not in permitidas


# ------------------------------------------------------------------ selector de repos de GitHub
def test_listar_repos_filtra_archivados_ordena_y_busca():
    from agente import github
    paginas = []

    def h(req):
        paginas.append(req.url.params["page"])
        assert req.headers["authorization"] == "Bearer tok"
        return httpx.Response(200, json=[
            {"full_name": "u/fime", "default_branch": "main", "private": False, "description": "App", "permissions": {"push": True}, "pushed_at": "2026-12-01T00:00:00Z"},
            {"full_name": "u/viejo", "archived": True},
            {"full_name": "o/otro", "default_branch": "dev", "private": True, "permissions": {"push": False}}])

    c = httpx.Client(transport=httpx.MockTransport(h))
    todos = github.listar("tok", cliente=c)
    assert [x["full_name"] for x in todos] == ["u/fime", "o/otro"] and paginas == ["1"]       # pagina corta: no pide mas
    assert todos[1]["default_branch"] == "dev" and todos[1]["can_push"] is False
    assert [x["full_name"] for x in github.listar("tok", "app", c)] == ["u/fime"]


def test_ruta_de_repos_sin_github_conectado(tmp_path):
    import threading
    from agente import ajustes
    s = ajustes.servir(0, tmp_path, {"WORKDIR": str(tmp_path / "w"), "VOLUMES_DIR": str(tmp_path / "v")}, tmp_path)
    threading.Thread(target=s.serve_forever, daemon=True).start()
    try:
        r = httpx.get(f"http://127.0.0.1:{s.server_address[1]}/github/repos")
        assert r.json() == {"connected": False, "repos": []}
    finally:
        s.shutdown()
