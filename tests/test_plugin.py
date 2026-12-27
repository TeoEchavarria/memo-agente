"""El plugin de Claude Code contra un memo-agente falso: protocolo MCP por stdio, herramientas y `wait`."""
import importlib.util
import json
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

RAIZ = Path(__file__).resolve().parents[1]
RUTA = RAIZ / "plugin" / "servidor.py"
spec = importlib.util.spec_from_file_location("servidor_plugin", RUTA)
S = importlib.util.module_from_spec(spec)
spec.loader.exec_module(S)


def req(n, state="working", **k):
    return {"id": f"gh-{n}", "key": f"#{n}", "title": f"Ticket {n}", "state": state, "native": "Ready", "prs": [], "question": "", "summary": "", "updated": "2027-01-01T00:00:00",
            "epic": False, "after": [], "url": f"https://github.com/u/app/issues/{n}", **k}


class Memo:
    """Lo minimo de `/api/settings` que usa el plugin."""

    def __init__(self):
        self.reqs, self.llamadas, self.cabeceras, self.fallar = [], [], [], {}
        self.limites = {"permitido": True, "config": {"tickets_a_la_vez": 2, "usd_corrida": 2.0}, "agent": {"alive": True}}
        self.proyectos = {"projects": [{"id": "app", "talla": "s", "rama_base": "dev", "auto_validate": False, "repos": [{"alias": "app", "repo": "U/App", "ramas": [{"rama": "dev", "auto_merge": False}]}]}],
                          "sizes": [{"key": "xs", "max_usd": 0.5}, {"key": "s", "max_usd": 1.0}, {"key": "m", "max_usd": 3.0}]}
        self.flow = {"exists": True, "steps": [{"id": "a", "name": "Read", "note": "Reads it.", "anchors": [{"file": "src/a.py", "symbol": "leer"}]}, {"id": "b", "name": "Save", "note": ""}],
                     "edges": [{"from": "a", "to": "b", "label": ""}], "detail": {}, "runs": [{"task": "gh-1", "touched": ["b"]}]}

    def responder(self, metodo, ruta, cuerpo):
        self.llamadas.append((metodo, ruta, cuerpo))
        r = ruta.split("?")[0]
        if self.fallar.get((metodo, r)):
            return self.fallar[(metodo, r)].pop(0)
        if r == "/projects":
            return 200, self.proyectos
        if r == "/agent/limits":
            return 200, self.limites
        if r == "/projects/app/flow":
            return 200, self.flow
        if r == "/projects/app/requests":
            if metodo == "GET":
                return 200, {"requests": self.reqs}
            n = 10 + len(self.reqs)
            self.reqs.append(req(n, title=cuerpo["title"], after=cuerpo["after"]))
            return 200, {"ok": True, "id": f"gh-{n}", "number": n, "url": f"https://github.com/u/app/issues/{n}", "after": cuerpo["after"]}
        if r.startswith("/projects/app/requests/"):
            return 200, {"ficha": {"resumen": "Hecho", "cambios": ["Uno", "Dos"], "checks": [{"nombre": "pytest", "ok": False}]}} if metodo == "GET" else {"ok": True}
        return 404, {"detail": "Not found."}


@pytest.fixture
def memo(monkeypatch, tmp_path):
    m = Memo()

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a): pass

        def _x(self):
            n = int(self.headers.get("Content-Length") or 0)
            m.cabeceras.append(dict(self.headers))
            c, d = m.responder(self.command, self.path.removeprefix("/api/settings"), json.loads(self.rfile.read(n)) if n else None)
            b = json.dumps(d).encode()
            self.send_response(c)
            self.send_header("Content-Length", str(len(b)))
            self.end_headers()
            self.wfile.write(b)
        do_GET = do_POST = _x
    s = ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=s.serve_forever, daemon=True).start()
    monkeypatch.setenv("MEMO_AGENTE_URL", f"http://127.0.0.1:{s.server_port}")
    monkeypatch.delenv("MEMO_AGENTE_TOKEN", raising=False)
    monkeypatch.setattr(S, "_origen", lambda: "u/app")
    monkeypatch.setattr(S, "_memoria", lambda: str(tmp_path / "resp.json"))
    monkeypatch.setattr(S.time, "sleep", lambda s: None)
    yield m
    s.shutdown()


# ------------------------------------------------------------------ protocolo
def test_protocolo_mcp_por_stdio(memo):
    lineas = [{"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "x", "version": "1"}}},
              {"jsonrpc": "2.0", "method": "notifications/initialized"}, {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
              {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "memo_status", "arguments": {"project": "app"}}},
              {"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "nada"}}, {"jsonrpc": "2.0", "id": 5, "method": "otra"}]
    r = subprocess.run([sys.executable, str(RUTA)], input="\n".join(map(json.dumps, lineas)) + "\nesto no es json\n", capture_output=True, text=True, timeout=30)
    out = [json.loads(x) for x in r.stdout.splitlines()]
    assert r.stderr == "" and [x["id"] for x in out] == [1, 2, 3, 4, 5, None]                 # la notificacion no se contesta
    assert out[0]["result"]["protocolVersion"] == "2025-06-18" and out[0]["result"]["capabilities"] == {"tools": {}}
    assert [t["name"] for t in out[1]["result"]["tools"]] == ["memo_status", "memo_add", "memo_ticket", "memo_reply", "memo_flow"]
    assert "Nothing in progress" in out[2]["result"]["content"][0]["text"] and out[3]["error"]["code"] == -32602 and out[4]["error"]["code"] == -32601


def test_no_hay_herramienta_para_fusionar():
    assert not [k for k in S.HERRAMIENTAS if "merge" in k] and "merge" not in S.ACCIONES and "/merge" not in RUTA.read_text()


def test_apagado_dice_como_encenderlo_y_el_token_solo_va_si_se_pone(memo, monkeypatch):
    monkeypatch.setenv("MEMO_AGENTE_TOKEN", "t0k")
    S.memo_status({})
    assert all(c["Authorization"] == "Bearer t0k" and c["X-Requested-With"] == "memo-agente" for c in memo.cabeceras)
    monkeypatch.setenv("MEMO_AGENTE_URL", "http://127.0.0.1:9")
    r = S.atender({"id": 1, "method": "tools/call", "params": {"name": "memo_status", "arguments": {}}})["result"]
    assert r["isError"] and "not running" in r["content"][0]["text"] and "make ui" in r["content"][0]["text"]
    monkeypatch.setenv("MEMO_AGENTE_URL", "file:///etc")
    with pytest.raises(S.Aviso):
        S.base()


def test_el_proyecto_sale_del_origin_o_se_dice_cuales_hay(memo, monkeypatch):
    assert S.proyecto()["id"] == "app"
    monkeypatch.setattr(S, "_origen", lambda: "u/otro")
    with pytest.raises(S.Aviso, match="u/otro is not a project.*Projects: app"):
        S.proyecto()
    with pytest.raises(S.Aviso, match="no project 'zz'"):
        S.proyecto("zz")


# ------------------------------------------------------------------ crear
def test_varios_tickets_con_orden_se_crean_primero_los_que_van_antes(memo):
    r = S.memo_add({"tickets": [{"id": "c", "title": "Exportar", "after": ["a", "#3"]}, {"id": "a", "title": "Filtro"}, {"title": "Login"}]})
    posts = [c for m, u, c in memo.llamadas if m == "POST"]
    assert [p["title"] for p in posts] == ["Filtro", "Exportar", "Login"] and posts[1]["after"] == ["#10", "#3"] and all(p["state"] == "ready" for p in posts)
    assert "- #11 Exportar (after #10, #3)" in r and "In parallel, 2 at a time: #10, #12." in r
    assert "MERGED into dev" in r and f"{RUTA} wait -p app 10 11 12" in r


def test_un_circulo_no_crea_nada_y_backlog_no_espera(memo):
    with pytest.raises(S.Aviso, match="circular.*Nothing was created"):
        S.memo_add({"tickets": [{"id": "a", "title": "A", "after": ["b"]}, {"id": "b", "title": "B", "after": ["a"]}]})
    assert not [x for x in memo.llamadas if x[0] == "POST"]
    r = S.memo_add({"tickets": [{"title": "Luego"}], "start": False})
    assert "in Backlog" in r and "wait" not in r and memo.llamadas[-1][2]["state"] == "backlog"


def test_si_no_caben_juntos_en_el_presupuesto_se_dice(memo):
    r = S.memo_add({"tickets": [{"title": "Uno", "size": "m"}, {"title": "Dos", "size": "m"}]})
    assert "One after another: #10, #11" in r and "US$6.00" in r and "US$2.00" in r


def test_un_fallo_a_mitad_dice_lo_que_ya_se_creo_y_el_tablero_lento_se_reintenta(memo):
    ruta = ("POST", "/projects/app/requests")
    memo.fallar[ruta] = []
    normal = memo.responder

    def lento(metodo, u, cuerpo, visto=[]):         # noqa: B006 - el contador vive en la prueba
        if metodo == "POST" and cuerpo.get("after") and len(visto) < 2:
            visto.append(1)
            return 400, {"detail": "Ticket #10 is not on the board of this project."}
        if metodo == "POST" and cuerpo.get("title") == "Malo":
            return 400, {"detail": "The title is bad."}
        return normal(metodo, u, cuerpo)
    memo.responder = lento
    assert "#11 B (after #10)" in S.memo_add({"tickets": [{"id": "a", "title": "A"}, {"title": "B", "after": ["a"]}]})
    with pytest.raises(S.Aviso, match="Malo.*title is bad.*Already created: #12"):
        S.memo_add({"tickets": [{"title": "Bien"}, {"title": "Malo"}]})


# ------------------------------------------------------------------ ver y responder
def test_estado_y_ticket_en_pocas_lineas(memo):
    memo.reqs = [req(1, "merge", prs=[{"url": "https://github.com/u/app/pull/9", "state": "open", "checks": {"state": "success"}}]), req(2, native="In progress"),
                 req(3, after=["#1"], stopped={"kind": "waiting", "label": "Waiting for #1", "reason": "#1 is done. Merge its pull request #9 to continue.", "problem": False}),
                 req(4, "answer", question="¿Cual?\nA o B"), req(5, "idle"), req(6, "done"), req(7, epic=True)]
    r = S.memo_status({})
    assert "Needs you:\n- #4 Ticket 4: asks: ¿Cual? A o B" in r and "Running:\n- #2" in r and "pull/9 (open, checks success)" in r and "Waiting:\n- #3" in r
    assert "Backlog: 1" in r and "#7" not in r and "#6" not in r and len(r) < 700
    t = S.memo_ticket({"ticket": "https://github.com/u/app/issues/1"})
    assert "Summary: Hecho" in t and "- Uno" in t and "Failed checks: pytest" in t and "Flow steps touched: Save" in t
    with pytest.raises(S.Aviso, match="not on the board"):
        S.memo_ticket({"ticket": "#99"})


def test_responder_solo_lo_que_toca(memo):
    memo.reqs = [req(1, "answer", question="¿Cual?"), req(2, "merge")]
    assert "Sent to #1" in S.memo_reply({"ticket": "#1", "action": "answer", "text": "A"})
    assert memo.llamadas[-1] == ("POST", "/projects/app/requests/gh-1/reply", {"action": "answer", "text": "A"})
    S.memo_reply({"ticket": "2", "action": "changes", "text": "Otro color"})
    assert memo.llamadas[-1][1].endswith("/gh-2/feedback")
    for malo in ({"ticket": "#1", "action": "approve"}, {"ticket": "#1", "action": "answer"}, {"ticket": "#1", "action": "merge"}):
        with pytest.raises(S.Aviso):
            S.memo_reply(malo)


def test_el_mapa_en_texto(memo):
    assert S.memo_flow({}) == "How app works:\n- Read → Save\n- Save"
    assert S.memo_flow({"step": "read"}) == "Read: Reads it.\nNot broken down yet.\nCode: src/a.py · leer"


# ------------------------------------------------------------------ esperar
def _espera(memo, pasos, refs=("1", "2"), tope=1e9):
    """Cada mirada avanza un paso del guion y 30 s de reloj."""
    t, n = [0.0], [0]

    def dormir(s):
        t[0] += s
        n[0] += 1
        if n[0] < len(pasos):
            pasos[n[0]]()
    pasos[0]()
    return S.esperar("app", list(refs), tope, dormir=dormir, reloj=lambda: t[0]), n[0]


def test_wait_despierta_solo_cuando_uno_termina_y_dice_cuales_siguen(memo):
    def p0(): memo.reqs = [req(1, native="In progress"), req(2, stopped={"reason": "#1 is not finished yet.", "label": "Waiting for #1", "problem": False})]
    def p2(): memo.reqs[0] = req(1, "merge", prs=[{"url": "https://github.com/u/app/pull/9", "state": "open"}])
    r, n = _espera(memo, [p0, lambda: None, p2])
    assert n == 2 and r.startswith("- #1 Ticket 1: done · https://github.com/u/app/pull/9 (open)") and "Still going: #2 (#1 is not finished yet.)" in r and "wait -p app 2" in r


@pytest.mark.parametrize("r, dice", [(req(1, "answer", question="¿Cual?"), "asks: ¿Cual?"), (req(1, "failed", summary="boom"), "failed: boom"), (req(1, "approve", question="Borro?"), "needs approval"),
                                     (req(1, stopped={"reason": "#3 failed.", "label": "Waiting for #3", "problem": True}), "#3 failed.")])
def test_wait_despierta_si_pregunta_falla_o_lo_que_esperaba_no_llega(memo, r, dice):
    out, n = _espera(memo, [lambda: memo.reqs.append(r)], refs=["1"])
    assert n == 0 and dice in out and "Still going" not in out


def test_wait_no_despierta_otra_vez_por_la_pregunta_ya_contestada(memo):
    memo.reqs = [req(1, "answer", question="¿Cual?")]
    S.memo_reply({"ticket": "#1", "action": "answer", "text": "A"})

    def otra(): memo.reqs[0] = req(1, "answer", question="¿Y esta?", updated="2027-01-01T01:00:00")
    r, n = _espera(memo, [lambda: None, lambda: None, otra], refs=["1"])
    assert n == 2 and "¿Y esta?" in r


def test_wait_aguanta_un_reinicio_pero_no_espera_para_siempre(memo, monkeypatch):
    memo.reqs = [req(1)]
    bien = memo.responder
    def caer(): memo.responder = lambda *a: (502, {})
    def volver():
        memo.responder = bien
        memo.reqs[0] = req(1, "done")
    r, n = _espera(memo, [caer, lambda: None, volver], refs=["1"])
    assert n == 2 and "done" in r
    memo.reqs[0] = req(1)
    assert _espera(memo, [caer], refs=["1"])[0].startswith("Stopped waiting.")
    memo.responder = bien
    assert "maximum wait" in _espera(memo, [lambda: None], refs=["1"], tope=300)[0]
    assert "#77: not on the board" in _espera(memo, [lambda: None], refs=["#77"])[0]


def test_wait_como_comando(memo):
    memo.reqs = [req(1, "done")]
    r = subprocess.run([sys.executable, str(RUTA), "wait", "-p", "app", "1"], capture_output=True, text=True, timeout=30)
    assert r.returncode == 0 and r.stdout == "- #1 Ticket 1: done\n"


# ------------------------------------------------------------------ el paquete
def test_el_plugin_y_el_marketplace_cuadran():
    m = json.loads((RAIZ / ".claude-plugin" / "marketplace.json").read_text())
    p = json.loads((RAIZ / "plugin" / ".claude-plugin" / "plugin.json").read_text())
    assert m["plugins"][0]["name"] == p["name"] == "memo" and (RAIZ / m["plugins"][0]["source"]).is_dir() and p["version"] == S.VERSION
    args = json.loads((RAIZ / "plugin" / ".mcp.json").read_text())["mcpServers"]["memo"]["args"]
    assert args == ["${CLAUDE_PLUGIN_ROOT}/servidor.py"]
    skill = (RAIZ / "plugin" / "skills" / "memo" / "SKILL.md").read_text()
    assert skill.startswith("---\nname: memo\n") and all(k in skill for k in ("memo_add", "memo_reply", "memo_ticket", "memo_status", "memo_flow"))
