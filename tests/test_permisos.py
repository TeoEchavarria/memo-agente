"""C5 · permisos por rol y login (docs/propuestas/equipos-permisos.md). Ninguna prueba usa un token real."""
import json
import threading
import time
from pathlib import Path

import httpx
import pytest

from agente import ajustes, equipos as E, permisos as PM, proyectos, sesiones

CONFIG = Path(__file__).resolve().parents[1] / "config"
H = {"X-Requested-With": "memo-agente"}
EQ = {
    "version": 1,
    "personas": [{"login": "teo", "nombre": "Teo"}, {"login": "dora", "nombre": "Dora"}, {"login": "vic", "nombre": "Vic"},
                 {"login": "ana", "nombre": "Ana"}],
    "equipos": [
        {"id": "plataforma", "nombre": "Plataforma",
         "miembros": [{"login": "teo", "rol": "lead"}, {"login": "dora", "rol": "dev"}, {"login": "vic", "rol": "viewer"},
                      {"login": "ana", "rol": "dev"}]},
        {"id": "movil", "nombre": "Móvil", "miembros": [{"login": "ana", "rol": "lead"}]},
    ],
}

# (método, ruta, rol mínimo): una fila por fila de la matriz del documento
FILAS = [
    ("PUT", "/connections/github", "lead"), ("DELETE", "/connections/github", "lead"),
    ("PUT", "/sources/gh", "lead"), ("DELETE", "/sources/gh", "lead"),
    ("GET", "/google/login", "lead"), ("GET", "/google/callback", "lead"),
    ("PUT", "/projects/fime", "lead"), ("DELETE", "/projects/fime", "lead"),
    ("PUT", "/jobs/memo_agent", "lead"), ("DELETE", "/jobs/memo_agent", "lead"),
    ("PUT", "/jobs/memo_agent/settings", "lead"), ("POST", "/jobs/memo_agent/clone", "lead"),
    ("POST", "/jobs/memo_agent/run", "dev"), ("POST", "/jobs/memo_agent/tasks/t1/run", "dev"),
    ("POST", "/jobs/memo_agent/pause", "dev"), ("POST", "/jobs/memo_agent/resume", "dev"),
    ("PUT", "/jobs/memo_agent/tasks/t1", "dev"), ("DELETE", "/jobs/memo_agent/tasks/t1", "dev"),
    ("PUT", "/workspace/file", "lead"), ("DELETE", "/workspace/file", "lead"),
    ("PUT", "/skills/x", "lead"), ("DELETE", "/skills/x", "lead"),
    ("PUT", "/mcp/x", "lead"), ("DELETE", "/mcp/x", "lead"),
    ("POST", "/catalog/objects", "dev"), ("PATCH", "/catalog/objects/table/a.b.c", "dev"),
    ("DELETE", "/catalog/objects/table/a.b.c", "lead"),
    ("PUT", "/catalog/file", "dev"), ("PATCH", "/catalog/file", "dev"), ("POST", "/catalog/mkdir", "dev"),
    ("DELETE", "/catalog/file", "lead"),
    ("POST", "/query", "viewer"),
    ("POST", "/tasks/abc/answer", "dev"),
    ("POST", "/projects/fime/merge", "dev"), ("POST", "/projects/fime/promote", "lead"),
    ("PUT", "/teams", "lead"),
    ("GET", "/projects", "viewer"), ("GET", "/memo/tareas", "viewer"), ("GET", "/jobs", "viewer"),
]


def _modelo():
    return E.validar(EQ)


@pytest.mark.parametrize("metodo,ruta,minimo", FILAS)
@pytest.mark.parametrize("rol", ["viewer", "dev", "lead", None])
def test_matriz_fila_por_fila(metodo, ruta, minimo, rol):
    _, acc, _ = PM.regla(metodo, ruta)
    assert E.MATRIZ[acc] == minimo
    assert E.puede(rol, acc) == (rol is not None and E.ORDEN[rol] >= E.ORDEN[minimo])


def test_sin_fila_se_deniega():
    assert PM.regla("POST", "/rutas/nuevas") is None
    assert not PM.permitido(_modelo(), "teo", "POST", "/rutas/nuevas", {})
    assert not E.puede("lead", "accion_inventada")


def test_roles_por_proyecto_y_globales():
    m = _modelo()
    eqs = {"fime": ["plataforma"], "app": ["movil", "plataforma"]}
    assert not PM.permitido(m, "dora", "POST", "/projects/fime/promote", eqs)     # un dev no promueve
    assert PM.permitido(m, "dora", "POST", "/projects/fime/merge", eqs)
    assert PM.permitido(m, "teo", "POST", "/projects/fime/promote", eqs)
    assert not PM.permitido(m, "ana", "POST", "/projects/fime/promote", eqs)      # lead en movil, dev en plataforma
    assert PM.permitido(m, "ana", "POST", "/projects/app/promote", eqs)          # dos equipos: vale el rol más alto
    assert PM.permitido(m, "ana", "PUT", "/skills/x", eqs)                       # global: lead en algún equipo
    assert not PM.permitido(m, "vic", "POST", "/jobs/memo_agent/run", eqs)        # viewer no escribe
    assert PM.permitido(m, "vic", "GET", "/projects", eqs)
    assert not PM.permitido(m, "extraño", "GET", "/projects", eqs)
    assert PM.permitido(m, None, "POST", "/jobs/memo_agent/run", eqs, rol_fijo="dev")   # token de servicio
    assert not PM.permitido(m, None, "PUT", "/skills/x", eqs, rol_fijo="dev")


def test_validadores_bloquean():
    m = _modelo()
    p = type("P", (), {"id": "fime", "equipos": ("plataforma",)})()
    d = E.dueno(["dora"], p, m)
    assert E.puede_validar(d, "dora") and E.puede_validar(d, "teo")
    assert not E.puede_validar(d, "vic") and not E.puede_validar(d, None)
    assert E.puede_validar(E.dueno([], None, m), None)                          # personal: como hoy


def test_sesiones(tmp_path):
    sid = sesiones.crear(tmp_path, "Teo", ahora=1000)
    assert sesiones.leer(tmp_path, sid, ahora=1001) == "teo"
    assert sesiones.leer(tmp_path, sid, ahora=1000 + sesiones.DURACION + 1) is None   # caducada
    assert sid not in (tmp_path / "sesiones.json").read_text()                       # solo el hash
    sesiones.borrar(tmp_path, sid)
    assert sesiones.leer(tmp_path, sid, ahora=1001) is None
    assert sesiones.de_cookie(f"a=1; {sesiones.COOKIE}={sid}") == sid


@pytest.fixture
def srv(tmp_path):
    cerrar = []

    def arrancar(env=None, con_equipos=True):
        if con_equipos:
            (tmp_path / "equipos.json").write_text(json.dumps(EQ))
            proyectos.guardar(CONFIG, tmp_path, "fime", {"repo": "a/fime", "equipos": ["plataforma"]})
        s = ajustes.servir(0, tmp_path, {"VOLUMES_DIR": str(tmp_path / "vol"), "WORKDIR": str(tmp_path / "work"),
                                         "AUTH": "github", **(env or {})}, CONFIG)
        threading.Thread(target=s.serve_forever, daemon=True).start()
        cerrar.append(s)
        return httpx.Client(base_url=f"http://127.0.0.1:{s.server_address[1]}", timeout=5), tmp_path
    yield arrancar
    for s in cerrar:
        s.shutdown()


def _como(d, login):
    return {**H, "Cookie": f"{sesiones.COOKIE}={sesiones.crear(d, login)}"}


def test_sin_equipos_no_hay_login(srv):
    c, _ = srv(con_equipos=False)
    assert c.get("/jobs").status_code == 200
    assert c.post("/jobs/memo_agent/pause", headers=H).status_code != 401
    assert c.get("/me").json()["auth_required"] is False


def test_401_403_por_ruta(srv):
    c, d = srv()
    assert c.get("/health").status_code == 200
    assert c.get("/me").json() == {**c.get("/me").json(), "auth_required": True, "auth": False, "login": None}
    for metodo, ruta, minimo in FILAS:
        if ruta.startswith("/google"):
            continue
        assert c.request(metodo, ruta, headers=H).status_code == 401, ruta                # sin sesión no se escribe
    vic, dora, teo = _como(d, "vic"), _como(d, "dora"), _como(d, "teo")
    assert c.put("/skills/x", json={}, headers=dora).status_code == 403
    assert c.post("/jobs/memo_agent/pause", headers=vic).status_code == 403
    assert c.post("/projects/fime/promote", json={}, headers=dora).status_code == 403    # un dev no promueve
    assert c.post("/projects/fime/promote", json={}, headers=teo).status_code not in (401, 403)
    assert c.get("/jobs", headers=vic).status_code == 200
    assert c.put("/teams", json=EQ).status_code == 403                                   # la cabecera sigue exigida
    assert c.get("/jobs", headers={"Host": "evil.com", **vic}).status_code == 403          # y el Host también
    me = c.get("/me", headers=dora).json()
    assert me["login"] == "dora" and me["auth"] is True and me["role"] == "dev" and me["roles"] == {"plataforma": "dev"}


def test_sesion_caducada_y_logout(srv, monkeypatch):
    c, d = srv()
    sid = sesiones.crear(d, "teo", ahora=time.time() - sesiones.DURACION - 5)
    assert c.get("/jobs", headers={"Cookie": f"{sesiones.COOKIE}={sid}"}).status_code == 401
    h = _como(d, "teo")
    assert c.get("/jobs", headers=h).status_code == 200
    r = c.post("/auth/logout", headers=h)
    assert r.status_code == 200 and "Max-Age=0" in r.headers["set-cookie"]
    assert c.get("/jobs", headers=h).status_code == 401


def test_token_de_servicio(srv):
    c, _ = srv({"AJUSTES_TOKEN": "t" * 24})
    s = {**H, "Authorization": "Bearer " + "t" * 24}
    assert c.post("/jobs/memo_agent/pause", headers=s).status_code not in (401, 403)
    assert c.put("/skills/x", json={}, headers=s).status_code == 403
    assert c.get("/jobs", headers={"Authorization": "Bearer otro"}).status_code == 401


def test_login_github_falso(srv, monkeypatch):
    c, d = srv({"GITHUB_OAUTH_CLIENT_ID": "id-falso", "GITHUB_OAUTH_CLIENT_SECRET": "secreto-falso"})
    r = c.get("/auth/login")
    assert r.status_code == 302 and "scope=read%3Auser" in r.headers["location"]
    estado = r.headers["location"].split("state=")[1].split("&")[0]
    monkeypatch.setattr(ajustes, "login_github", lambda env, code, uri: "dora")
    r = c.get(f"/auth/callback?code=x&state={estado}")
    assert r.status_code == 302 and "HttpOnly" in r.headers["set-cookie"] and "SameSite=Lax" in r.headers["set-cookie"]
    sid = sesiones.de_cookie(r.headers["set-cookie"].split(";")[0])
    assert sesiones.leer(d, sid) == "dora"
    assert c.get(f"/auth/callback?code=x&state={estado}").headers["location"].endswith("login=error")   # state de un solo uso
    r = c.get("/auth/login")
    estado = r.headers["location"].split("state=")[1].split("&")[0]
    monkeypatch.setattr(ajustes, "login_github", lambda env, code, uri: "intruso")
    assert c.get(f"/auth/callback?code=x&state={estado}").status_code == 403                            # no es miembro
