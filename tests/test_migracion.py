"""C7: migracion individual → equipo (`docs/propuestas/equipos-migracion.md`) y autoria de los PR."""
import io
import json
import tarfile
from pathlib import Path
from types import SimpleNamespace

import httpx

from agente import corrida, entrega, migracion
from agente.config import Config
from agente.hilos import Hilos


def _individual(tmp_path: Path) -> tuple[Path, Path]:
    """Almacen individual de ejemplo: dos hilos de solicitud con owner, el universal, costes y estado."""
    work, aj = tmp_path / "ana" / "work", tmp_path / "ana" / "ajustes"
    aj.mkdir(parents=True)
    h = Hilos(work / "hilos")
    h.abrir("memo-agente", "gh-1", "ana")
    for t, de, tipo, txt in [("2026-12-01T10:00:00", "usuario", "mensaje", "Añade login"),
                             ("2026-12-01T10:05:00", "valorador", "plan", "Plan: dos pasos"),
                             ("2026-12-01T11:00:00", "sistema", "cierre", "Hecho [pr: https://github.com/u/r/pull/1]")]:
        _linea(work / "hilos/memo-agente/gh-1.jsonl", {"t": t, "de": de, "tipo": tipo, "texto": txt})
    h.abrir("memo-agente", "gh-2", "ana")
    _linea(work / "hilos/memo-agente/gh-2.jsonl", {"t": "2026-12-02T09:00:00", "de": "agente-1", "tipo": "pregunta", "texto": "¿Qué color?"})
    _linea(work / "hilos/memo-agente/universal.jsonl", {"t": "2026-12-01T11:00:00", "de": "gh-1", "tipo": "cierre", "texto": "Hecho"})
    _linea(work / "hilos/memo/gh-9.jsonl", {"t": "2026-12-03T09:00:00", "de": "usuario", "tipo": "mensaje", "texto": "personal"})
    (work / "costes.jsonl").write_text('{"t": "2026-12-01", "tarea": "gh-1", "usd": 0.4}\n', encoding="utf-8")
    (work / "jobs-estado.json").write_text('{"jobs": {}}', encoding="utf-8")
    (work / ".env").write_text("GITHUB_TOKEN=secreto", encoding="utf-8")
    (aj / "proyectos.json").write_text('{"proyectos": []}', encoding="utf-8")
    (aj / "secretos.json").write_text('{"github": {"token": "x"}}', encoding="utf-8")
    return work, aj


def _linea(ruta: Path, d: dict) -> None:
    ruta.parent.mkdir(parents=True, exist_ok=True)
    with ruta.open("a", encoding="utf-8") as f:
        f.write(json.dumps(d, ensure_ascii=False) + "\n")


def _foto(d: Path) -> dict:
    return {str(p.relative_to(d)): p.read_bytes() for p in sorted(d.rglob("*")) if p.is_file()} if d.exists() else {}


def test_exportar_no_lleva_secretos_y_filtra_proyectos(tmp_path):
    work, aj = _individual(tmp_path)
    nombres = tarfile.open(fileobj=io.BytesIO(migracion.exportar(work, aj)), mode="r:gz").getnames()
    assert "hilos/memo-agente/gh-1.jsonl" in nombres and "costes.jsonl" in nombres and "ajustes/proyectos.json" in nombres
    assert not any(".env" in n or "secretos" in n for n in nombres)
    solo = tarfile.open(fileobj=io.BytesIO(migracion.exportar(work, aj, ["memo-agente"])), mode="r:gz").getnames()
    assert "hilos/memo/gh-9.jsonl" not in solo


def test_importar_sin_perdida_e_idempotente_y_dry_run_no_escribe(tmp_path):
    work, aj = _individual(tmp_path)
    tar = migracion.exportar(work, aj, ["memo-agente"])
    srv = tmp_path / "srv"
    Hilos(srv / "hilos").anadir("memo-agente", "otro", "usuario", "ya estaba")
    antes = _foto(srv)

    inf = migracion.importar(srv, tar, "ana", dry_run=True)
    assert _foto(srv) == antes                                       # --dry-run: cero escrituras
    assert inf["dry_run"] and len(inf["hilos_nuevos"]) == 3 and inf["lineas_nuevas"] == 5

    migracion.importar(srv, tar, "ana")
    h, origen = Hilos(srv / "hilos"), Hilos(work / "hilos")
    for hilo in ("gh-1", "gh-2", "universal"):                      # mismos mensajes, mismo orden, mismo id, mismo owner
        assert [(m["t"], m["de"], m["tipo"], m["texto"]) for m in h.leer("memo-agente", hilo)] == \
               [(m["t"], m["de"], m["tipo"], m["texto"]) for m in origen.leer("memo-agente", hilo)]
        assert all(m["origen"] == "ana" for m in h.leer("memo-agente", hilo))
    assert h.owner("memo-agente", "gh-1") == "ana"
    assert any(x["id"] == "gh-1" and x["cerrado"] for x in h.listar("memo-agente"))     # el estado (cerrado) se conserva
    assert (srv / "importados/ana/jobs-estado.json").exists() and not (srv / "jobs-estado.json").exists()
    assert (srv / "costes.jsonl").read_text().count("gh-1") == 1

    despues = _foto(srv)
    inf2 = migracion.importar(srv, tar, "ana")                       # idempotente
    assert inf2["lineas_nuevas"] == 0 and inf2["costes_nuevos"] == 0 and not inf2["aparte"]
    assert _foto(srv) == despues


def test_hilo_compartido_se_intercala_por_t_sin_duplicar(tmp_path):
    srv = tmp_path / "srv"
    _linea(srv / "hilos/p/gh-1.jsonl", {"cabecera": 1, "owner": "teo"})
    _linea(srv / "hilos/p/gh-1.jsonl", {"t": "2026-12-01T10:00:00", "de": "usuario", "tipo": "mensaje", "texto": "a"})
    _linea(srv / "hilos/p/gh-1.jsonl", {"t": "2026-12-01T12:00:00", "de": "usuario", "tipo": "mensaje", "texto": "c"})
    entrante = "\n".join(json.dumps(x) for x in [{"cabecera": 1, "owner": "ana"},
                                                 {"t": "2026-12-01T10:00:00", "de": "usuario", "tipo": "mensaje", "texto": "a"},
                                                 {"t": "2026-12-01T11:00:00", "de": "agente-1", "tipo": "mensaje", "texto": "b"}])
    texto, n = migracion.fusionar((srv / "hilos/p/gh-1.jsonl").read_text(), entrante, "ana")
    assert n == 1
    filas = [json.loads(l) for l in texto.splitlines()]
    assert filas[0] == {"cabecera": 1, "owner": "teo"}                # manda la cabecera del servidor
    assert [f["texto"] for f in filas[1:]] == ["a", "b", "c"]
    assert "origen" not in filas[1] and filas[2]["origen"] == "ana"   # `de` no cambia; solo lo importado gana origen


def test_revertir_deja_el_servidor_como_antes(tmp_path):
    work, aj = _individual(tmp_path)
    srv = tmp_path / "srv"
    _linea(srv / "hilos/memo-agente/gh-1.jsonl", {"t": "2026-11-30T09:00:00", "de": "usuario", "tipo": "mensaje", "texto": "del servidor"})
    (srv / "costes.jsonl").write_text('{"t": "2026-11-30", "tarea": "x", "usd": 1}\n', encoding="utf-8")
    antes = _foto(srv)
    migracion.importar(srv, migracion.exportar(work, aj), "ana")
    assert _foto(srv) != antes
    assert migracion.revertir(srv, "ana", dry_run=True)["quitados"] and _foto(srv) != antes
    migracion.revertir(srv, "ana")
    ahora = {k: v for k, v in _foto(srv).items() if not k.startswith("importados/")}
    assert ahora == antes
    assert _foto(work.parent) and (work / "hilos/memo-agente/gh-1.jsonl").exists()   # el origen no se toca


def test_tar_con_rutas_peligrosas_se_ignora(tmp_path):
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as t:
        for n in ("../fuera.jsonl", "/etc/x", "hilos/p/../../x.jsonl", ".env"):
            info = tarfile.TarInfo(n)
            info.size = 2
            t.addfile(info, io.BytesIO(b"{}"))
    migracion.importar(tmp_path / "srv", buf.getvalue(), "ana")
    assert not (tmp_path / "fuera.jsonl").exists() and not (tmp_path / "srv" / ".env").exists()


def test_autoria_con_owner_y_sin_owner():
    a = entrega.autoria("Ana", "plataforma", ["teo"])
    assert a["linea"] == "Pedido por: @ana" and a["revisores"] == ["ana"]
    assert a["trailer"] == "Requested-by: ana <ana@users.noreply.github.com>"
    b = entrega.autoria(None, "plataforma", ["teo", "luis"])
    assert b["linea"] == "Pedido por: leads de plataforma" and b["revisores"] == ["teo", "luis"] and b["trailer"] == ""


def test_entregar_pone_pedido_por_trailer_y_revisores(tmp_path, monkeypatch):
    llamadas, commits = [], []

    def manejador(req: httpx.Request) -> httpx.Response:
        llamadas.append((req.url.path, json.loads(req.content or b"{}")))
        if req.url.path.endswith("/pulls"):
            return httpx.Response(201, json={"html_url": "https://github.com/u/r/pull/7"})
        return httpx.Response(201, json={})

    from agente import repos
    monkeypatch.setattr(repos, "confirmar", lambda wt, msg, trailer="": commits.append((msg, trailer)) or True)
    monkeypatch.setattr(repos, "empujar", lambda wt, rama, tk="": None)
    p = SimpleNamespace(repo="u/r", rama_base="dev")
    aut = entrega.autoria("ana", "plataforma", ["teo"])
    r = entrega.entregar(tmp_path, p, "claude/x", "titulo", "cuerpo", "tk", httpx.Client(transport=httpx.MockTransport(manejador)), aut=aut)
    assert r["pr"] == "https://github.com/u/r/pull/7"
    assert llamadas[0][1]["body"].startswith("Pedido por: @ana")
    assert llamadas[1] == ("/repos/u/r/pulls/7/requested_reviewers", {"reviewers": ["ana"]})
    assert commits == [("titulo", "Requested-by: ana <ana@users.noreply.github.com>")]


def test_confirmar_escribe_el_trailer_en_el_commit(tmp_path):
    import subprocess
    from agente import repos
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    (tmp_path / "a.txt").write_text("x")
    assert repos.confirmar(tmp_path, "claude: algo", "Requested-by: ana <ana@users.noreply.github.com>")
    msg = subprocess.run(["git", "log", "-1", "--format=%B"], cwd=tmp_path, capture_output=True, text=True).stdout
    autor = subprocess.run(["git", "log", "-1", "--format=%an"], cwd=tmp_path, capture_output=True, text=True).stdout
    assert "Requested-by: ana" in msg and "ana" not in autor


def test_agente_modo(tmp_path, monkeypatch):
    assert Config.desde_entorno({}).modo == "equipo"
    assert Config.desde_entorno({"AGENTE_MODO": "Sombra"}).modo == "sombra"
    assert Config.desde_entorno({"AGENTE_MODO": "raro"}).modo == "equipo"
    t = {"id": "1", "titulo": "[fime] algo", "owner": "ana"}
    sombra = SimpleNamespace(modo="sombra")
    assert "owner=ana" in corrida.salto_por_modo(sombra, t, "plataforma")
    assert corrida.salto_por_modo(SimpleNamespace(modo="equipo"), t, "plataforma") == ""
    con, sin = SimpleNamespace(id="fime", equipos=("plataforma",)), SimpleNamespace(id="memo", equipos=())
    personal = SimpleNamespace(modo="personal", config_dir=tmp_path, ajustes_dir=tmp_path)
    monkeypatch.setattr(corrida.proyectos, "cargar_proyectos", lambda c, a: {})
    monkeypatch.setattr(corrida.proyectos, "resolver", lambda titulo, ps: SimpleNamespace(proyecto=con))
    assert "belongs to a team" in corrida.salto_por_modo(personal, t, "plataforma")
    monkeypatch.setattr(corrida.proyectos, "resolver", lambda titulo, ps: SimpleNamespace(proyecto=sin))
    assert corrida.salto_por_modo(personal, t, "personal") == ""
