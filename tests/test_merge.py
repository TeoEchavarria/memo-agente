"""Aceptar un PR desde la interfaz: saca el borrador, squash merge y borra la rama claude/*; solo si es del repo, de una rama claude/* y hacia la base."""
import json

import httpx
import pytest

from agente import entrega, repos

URL = "https://github.com/u/fime/pull/3"


def cliente(pr=None, merge=(200, {"sha": "abc"}), graphql=(200, {"data": {}}), borrar=204, llamadas=None):
    base = {"merged": False, "state": "open", "draft": True, "node_id": "N1", "head": {"ref": "claude/t1", "sha": "h1", "repo": {"full_name": "u/fime"}}, "base": {"ref": "main"}}
    base.update(pr or {})
    llamadas = llamadas if llamadas is not None else []

    def h(req):
        llamadas.append((req.method, req.url.path, json.loads(req.content) if req.content else None))
        if req.method == "GET":
            return httpx.Response(200, json=base)
        if req.url.path.endswith("/graphql"):
            return httpx.Response(graphql[0], json=graphql[1])
        if req.method == "PUT":
            return httpx.Response(merge[0], json=merge[1])
        return httpx.Response(borrar)
    return httpx.Client(transport=httpx.MockTransport(h))


def test_partir_url_solo_acepta_prs_de_github():
    assert entrega.partir_url(URL) == ("u/fime", 3) and entrega.partir_url(URL + "/") == ("u/fime", 3)
    assert entrega.partir_url("https://evil.com/u/fime/pull/3") is None and entrega.partir_url("https://github.com/u/fime/issues/3") is None


def test_mergear_saca_el_borrador_hace_squash_del_commit_revisado_y_borra_la_rama():
    ll = []
    r = entrega.mergear(URL, "u/fime", "main", "tk", cliente(llamadas=ll), espera=lambda s: None)
    assert r == {"merged": True, "already": False, "branch_deleted": True, "sha": "abc"}
    pasos = [(m, p) for m, p, _ in ll]
    assert pasos == [("GET", "/repos/u/fime/pulls/3"), ("POST", "/graphql"), ("PUT", "/repos/u/fime/pulls/3/merge"), ("DELETE", "/repos/u/fime/git/refs/heads/claude/t1")]
    assert ll[2][2] == {"merge_method": "squash", "sha": "h1"}                                       # solo lo que se reviso


def test_mergear_un_pr_que_no_es_borrador_no_llama_a_graphql():
    ll = []
    entrega.mergear(URL, "u/fime", "main", "tk", cliente({"draft": False}, llamadas=ll))
    assert [m for m, _, _ in ll] == ["GET", "PUT", "DELETE"]


def test_mergear_un_pr_ya_mergeado_no_hace_nada():
    ll = []
    r = entrega.mergear(URL, "u/fime", "main", "tk", cliente({"merged": True, "merge_commit_sha": "zzz"}, llamadas=ll))
    assert r["already"] and r["sha"] == "zzz" and [m for m, _, _ in ll] == ["GET"]


@pytest.mark.parametrize("pr,motivo", [
    ({"head": {"ref": "main", "sha": "h", "repo": {"full_name": "u/fime"}}}, "claude/"),                      # una rama que no es del agente
    ({"head": {"ref": "claude/x", "sha": "h", "repo": {"full_name": "otro/fork"}}}, "same repository"),          # un fork
    ({"base": {"ref": "develop"}}, "does not target main"),
    ({"state": "closed"}, "closed without merging"),
])
def test_mergear_se_niega_a_lo_que_no_es_del_agente_o_no_va_a_la_base(pr, motivo):
    ll = []
    with pytest.raises(repos.ErrorGit, match=motivo):
        entrega.mergear(URL, "u/fime", "main", "tk", cliente(pr, llamadas=ll))
    assert not any(m in ("PUT", "DELETE") for m, _, _ in ll)


def test_el_merge_manual_acepta_cualquier_rama_del_repo_hacia_la_base_o_produccion_y_solo_borra_las_del_agente():
    ll = []
    pr = {"head": {"ref": "feat/vista", "sha": "h", "repo": {"full_name": "u/fime"}}, "base": {"ref": "main"}, "draft": False}
    r = entrega.mergear(URL, "u/fime", "dev", "tk", cliente(pr, llamadas=ll), rama_prod="main", solo_claude=False)
    assert r["merged"] and not r["branch_deleted"] and [m for m, _, _ in ll] == ["GET", "PUT"]                  # produccion con tu OK; una rama tuya no se borra
    with pytest.raises(repos.ErrorGit, match="claude/"):                                                       # el automatico nunca acepta ramas que no son del agente
        entrega.mergear(URL, "u/fime", "main", "tk", cliente(pr))
    with pytest.raises(repos.ErrorGit, match="does not target dev"):                                          # y produccion solo si se indica
        entrega.mergear(URL, "u/fime", "dev", "tk", cliente(pr), solo_claude=False)


def test_mergear_valida_repo_y_token_antes_de_llamar_a_github():
    with pytest.raises(repos.ErrorGit, match="does not belong"):
        entrega.mergear("https://github.com/otro/repo/pull/3", "u/fime", "main", "tk", cliente())
    with pytest.raises(repos.ErrorGit, match="token"):
        entrega.mergear(URL, "u/fime", "main", "", cliente())


def test_mergear_cuenta_el_motivo_de_github_y_reintenta_una_vez_tras_sacar_el_borrador():
    with pytest.raises(repos.ErrorGit, match=r"\(409\).*conflict"):
        entrega.mergear(URL, "u/fime", "main", "tk", cliente(merge=(409, {"message": "Merge conflict"}), llamadas=[]), espera=lambda s: None)
    n = {"i": 0}

    def h(req):
        if req.method == "GET":
            return httpx.Response(200, json={"merged": False, "state": "open", "draft": True, "node_id": "N", "head": {"ref": "claude/a", "sha": "s", "repo": {"full_name": "u/fime"}}, "base": {"ref": "main"}})
        if req.url.path.endswith("/graphql"):
            return httpx.Response(200, json={"data": {}})
        if req.method == "PUT":
            n["i"] += 1
            return httpx.Response(405 if n["i"] == 1 else 200, json={"message": "not mergeable yet", "sha": "ok"})
        return httpx.Response(204)
    r = entrega.mergear(URL, "u/fime", "main", "tk", httpx.Client(transport=httpx.MockTransport(h)), espera=lambda s: None)
    assert r["merged"] and n["i"] == 2


def test_estado_pr_resume_el_estado_o_queda_vacio():
    assert entrega.estado_pr(URL, "tk", cliente()) == "draft"
    assert entrega.estado_pr(URL, "tk", cliente({"draft": False})) == "open"
    assert entrega.estado_pr(URL, "tk", cliente({"merged": True})) == "merged"
    assert entrega.estado_pr(URL, "tk", cliente({"state": "closed"})) == "closed"
    assert entrega.estado_pr(URL, "", cliente()) == "" and entrega.estado_pr("https://x.com/a", "tk", cliente()) == ""


# ------------------------------------------------------------------ el agente al cerrar un hilo validado
PROMOCIONES: list = []
def _mundo(tmp_path, monkeypatch, auto, estado, falla=None, prod="", base_pr="main", ramas=None):
    from agente import flujo
    from agente.config import Config
    aj = tmp_path / "aj"
    aj.mkdir()
    (aj / "proyectos.json").write_text(json.dumps({"proyectos": [{"id": "web", "repos": [{"repo": "u/fime", "rama_base": "dev" if prod else "main", "rama_prod": prod, **({"ramas": ramas} if ramas else {})}], "auto_merge": auto}]}))
    cfg = Config(memo_url="x", workdir=tmp_path / "w", ajustes_dir=aj)
    monkeypatch.setattr(flujo, "_token", lambda c, p: "tk")
    monkeypatch.setattr(entrega, "info_pr", lambda url, tk, c=None: {"state": estado, "base": base_pr, "head": "claude/t1"})
    hechos = []

    def mergear(url, repo, base, tk, *a, **k):
        if falla:
            raise repos.ErrorGit(falla)
        hechos.append(url)
        return {"merged": True}
    monkeypatch.setattr(entrega, "mergear", mergear)
    PROMOCIONES.clear()
    monkeypatch.setattr(entrega, "promover", lambda repo, a, b, tk, *x, **k: PROMOCIONES.append((a, b)) or {"number": 40 + len(PROMOCIONES), "url": "u", "merged": True})
    tarea = {"id": "T1", "titulo": "[web] Algo", "entrega": {"prs": [URL], "resumen": "Hecho", "titular": "Hecho"}}
    return cfg, tarea, hechos


def test_con_merge_automatico_validar_el_hilo_mergea_el_pr_y_queda_anotado(tmp_path, monkeypatch):
    from agente import flujo
    from agente.hilos import Hilos
    cfg, t, hechos = _mundo(tmp_path, monkeypatch, True, "draft")
    assert flujo.cerrar_validada(cfg, t) and hechos == [URL]
    h = [m["resumen"] for m in Hilos(cfg.hilos_dir).leer("web", "T1")]
    assert "Merged · PR #3" in h and h[-1].startswith("Closed")


def test_sin_merge_automatico_el_pr_abierto_no_se_toca(tmp_path, monkeypatch):
    from agente import flujo
    from agente.hilos import Hilos
    cfg, t, hechos = _mundo(tmp_path, monkeypatch, False, "draft")
    assert flujo.cerrar_validada(cfg, t) and hechos == []
    assert not any("Merged" in m["resumen"] for m in Hilos(cfg.hilos_dir).leer("web", "T1"))


def test_un_pr_que_ya_mergeaste_tu_queda_anotado_sin_volver_a_mergear(tmp_path, monkeypatch):
    from agente import flujo
    from agente.hilos import Hilos
    cfg, t, hechos = _mundo(tmp_path, monkeypatch, True, "merged")
    flujo.cerrar_validada(cfg, t)
    assert hechos == [] and "Merged · PR #3" in [m["resumen"] for m in Hilos(cfg.hilos_dir).leer("web", "T1")]


def test_si_el_merge_automatico_falla_el_hilo_igual_se_cierra_con_un_aviso(tmp_path, monkeypatch):
    from agente import flujo
    from agente.hilos import Hilos
    cfg, t, hechos = _mundo(tmp_path, monkeypatch, True, "open", falla="GitHub did not merge it (409): conflict")
    assert flujo.cerrar_validada(cfg, t)
    ms = Hilos(cfg.hilos_dir).leer("web", "T1")
    assert any(m["resumen"] == "Auto-merge failed · PR #3" and "conflict" in m["texto"] for m in ms) and ms[-1]["resumen"].startswith("Closed")


# ------------------------------------------------------------------ ambientes: dev -> produccion
def cliente_promocion(ahead=3, abierto=None, crea=(201, {"number": 9, "html_url": "https://github.com/u/fime/pull/9"}), llamadas=None):
    ll = llamadas if llamadas is not None else []
    pr9 = {"merged": False, "state": "open", "draft": False, "node_id": "N", "head": {"ref": "dev", "sha": "d1", "repo": {"full_name": "u/fime"}}, "base": {"ref": "main"}}

    def h(req):
        ll.append((req.method, req.url.path, json.loads(req.content) if req.content else None))
        if "/compare/" in req.url.path:
            return httpx.Response(200, json={"ahead_by": ahead})
        if req.method == "GET" and req.url.path.endswith("/pulls"):
            return httpx.Response(200, json=[abierto] if abierto else [])
        if req.method == "POST" and req.url.path.endswith("/pulls"):
            return httpx.Response(crea[0], json=crea[1])
        if req.method == "GET":
            return httpx.Response(200, json=pr9)
        if req.method == "PUT":
            return httpx.Response(200, json={"sha": "m"})
        return httpx.Response(204)
    return httpx.Client(transport=httpx.MockTransport(h)), ll


def test_adelantados_cuenta_los_commits_que_produccion_aun_no_tiene():
    c, ll = cliente_promocion(ahead=4)
    assert entrega.adelantados("u/fime", "main", "dev", "tk", c) == 4 and ll[0][1] == "/repos/u/fime/compare/main...dev"
    assert entrega.adelantados("u/fime", "main", "dev", "", c) is None


def test_promover_abre_el_pr_dev_a_produccion_y_lo_mergea_sin_squash_ni_borrar_dev():
    c, ll = cliente_promocion()
    r = entrega.promover("u/fime", "dev", "main", "tk", c, espera=lambda s: None)
    assert r == {"number": 9, "url": "https://github.com/u/fime/pull/9", "merged": True}
    crear = next(x for x in ll if x[0] == "POST")
    assert crear[2]["head"] == "dev" and crear[2]["base"] == "main"
    assert next(x for x in ll if x[0] == "PUT")[2]["merge_method"] == "merge"                                   # historial intacto
    assert not any(m == "DELETE" for m, _, _ in ll)                                                            # dev no se borra


def test_promover_reutiliza_el_pr_abierto_y_se_niega_si_no_hay_nada_que_promover():
    existente = {"number": 5, "html_url": "https://github.com/u/fime/pull/5"}
    c, ll = cliente_promocion(abierto=existente)
    assert entrega.promover("u/fime", "dev", "main", "tk", c, espera=lambda s: None)["number"] == 5
    assert not any(m == "POST" for m, _, _ in ll)
    c, ll = cliente_promocion(ahead=0)
    with pytest.raises(repos.ErrorGit, match="Nothing to promote"):
        entrega.promover("u/fime", "dev", "main", "tk", c)
    assert [m for m, _, _ in ll] == ["GET"]                                                                    # ni siquiera abre un PR
    with pytest.raises(repos.ErrorGit, match="token"):
        entrega.promover("u/fime", "dev", "main", "", c)


def test_el_merge_automatico_nunca_toca_produccion_deja_un_aviso_y_espera_tu_autorizacion(tmp_path, monkeypatch):
    from agente import flujo
    from agente.hilos import Hilos
    cfg, t, hechos = _mundo(tmp_path, monkeypatch, True, "open", prod="main", base_pr="main")                # PR hacia produccion
    assert flujo.cerrar_validada(cfg, t) and hechos == []
    ms = Hilos(cfg.hilos_dir).leer("web", "T1")
    assert any(m["resumen"] == "Needs your OK · PR #3" for m in ms) and ms[-1]["resumen"].startswith("Closed")
    (tmp_path / "b").mkdir()
    cfg2, t2, hechos2 = _mundo(tmp_path / "b", monkeypatch, True, "open", prod="main", base_pr="dev")        # el mismo proyecto, PR hacia dev: si se mergea
    assert flujo.cerrar_validada(cfg2, t2) and hechos2 == [URL]


CADENA = [{"rama": "dev", "auto_merge": True}, {"rama": "staging", "auto_merge": True}, {"rama": "qa", "auto_merge": False}, {"rama": "main", "auto_merge": True}]


def test_el_auto_merge_es_por_rama_y_la_cascada_para_en_la_primera_que_pide_autorizacion(tmp_path, monkeypatch):
    from agente import flujo
    from agente.hilos import Hilos
    cfg, t, hechos = _mundo(tmp_path, monkeypatch, False, "draft", base_pr="dev", ramas=CADENA)
    assert flujo.cerrar_validada(cfg, t) and hechos == [URL]                                                  # entra a dev (auto) y sube a staging (auto)...
    assert PROMOCIONES == [("dev", "staging")]                                                               # ...pero qa no es auto: ahi se para (y main, que si lo es, NO se salta qa)
    h = [m["resumen"] for m in Hilos(cfg.hilos_dir).leer("web", "T1")]
    assert "Merged · PR #3" in h and "Promoted · dev → staging" in h and not any("qa" in x for x in h)


def test_sin_auto_merge_en_la_primera_rama_no_se_mergea_ni_se_promueve_nada(tmp_path, monkeypatch):
    from agente import flujo
    cadena = [{"rama": "dev", "auto_merge": False}, {"rama": "main", "auto_merge": True}]                         # un auto_merge en una rama de atras no se salta la entrada manual
    cfg, t, hechos = _mundo(tmp_path, monkeypatch, False, "draft", base_pr="dev", ramas=cadena)
    assert flujo.cerrar_validada(cfg, t) and hechos == [] and PROMOCIONES == []


def test_cualquier_rama_puede_ser_la_cadena_y_un_pr_a_otra_rama_que_no_es_la_entrada_espera_tu_ok(tmp_path, monkeypatch):
    from agente import flujo
    from agente.hilos import Hilos
    cadena = [{"rama": "feature", "auto_merge": True}, {"rama": "release", "auto_merge": True}, {"rama": "master", "auto_merge": False}]
    cfg, t, hechos = _mundo(tmp_path, monkeypatch, False, "open", base_pr="release", ramas=cadena)               # el PR apunta a release, no a la entrada (feature)
    assert flujo.cerrar_validada(cfg, t) and hechos == [] and PROMOCIONES == []
    assert any(m["resumen"] == "Needs your OK · PR #3" for m in Hilos(cfg.hilos_dir).leer("web", "T1"))
    (tmp_path / "b").mkdir()
    cfg2, t2, hechos2 = _mundo(tmp_path / "b", monkeypatch, False, "open", base_pr="feature", ramas=cadena)      # a la entrada: entra y sube hasta release (master no es auto)
    assert flujo.cerrar_validada(cfg2, t2) and hechos2 == [URL] and PROMOCIONES == [("feature", "release")]


def test_si_la_promocion_automatica_falla_queda_un_aviso_y_el_hilo_se_cierra(tmp_path, monkeypatch):
    from agente import flujo
    from agente.hilos import Hilos
    cfg, t, hechos = _mundo(tmp_path, monkeypatch, False, "draft", base_pr="dev", ramas=CADENA)
    monkeypatch.setattr(entrega, "promover", lambda *a, **k: (_ for _ in ()).throw(repos.ErrorGit("GitHub did not merge it (409): conflict")))
    assert flujo.cerrar_validada(cfg, t)
    ms = Hilos(cfg.hilos_dir).leer("web", "T1")
    assert any(m["resumen"] == "Promotion failed · dev → staging" for m in ms) and ms[-1]["resumen"].startswith("Closed")
