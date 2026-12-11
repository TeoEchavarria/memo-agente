import json

import pytest

from agente import corrida
from agente.config import Config, Politica
from agente.ejecutor import Salida
from falsos import ApiFalsa

POL = Politica(herramientas=("Read",), servidores_mcp={})
TRIAJE = {"noul": {"ya_resuelta": .1, "necesita_contexto": .8, "es_ambigua": .6, "requiere_accion_externa": .1, "se_puede_hacer_ahora": .3},
          "choice": {"categoria": {"opcion": "investigar", "probabilidades": {"investigar": 1}, "confianza": .9},
                     "decision": {"opcion": "preguntar", "probabilidades": {"preguntar": .7, "hacer": .3}, "confianza": .8}},
          "score": {"urgencia": {"nivel": 1, "confianza": .5}, "complejidad": {"nivel": 2, "confianza": .5}}}


@pytest.fixture
def cfg(tmp_path):
    (tmp_path / "p").mkdir()
    (tmp_path / "p" / "sistema.md").write_text("SISTEMA")
    return Config(memo_url="http://x", workdir=tmp_path / "w", prompts_dir=tmp_path / "p")


def tarea(i="A", estado="nueva", **kw):
    return {"id": i, "titulo": f"tarea {i}", "notas": "", "estado": estado, "hilo": [], "accion": None, **kw}


def sustituir(monkeypatch, triaje=Salida(datos=TRIAJE, tokens=100, usd=0.05),
              trabajo=Salida(datos={"estado": "hecha", "mensaje": "listo", "avance": False}, tokens=1000, usd=0.3)):
    vistos = []

    def t(cfg, pol, sis, t, usd):
        vistos.append(("triaje", t["id"]))
        return triaje

    def w(cfg, pol, sis, t, tri, modo, usd, sol=None):
        vistos.append(("trabajo", t["id"], modo, tri))
        return trabajo

    monkeypatch.setattr(corrida, "ejecutor_triaje", t)
    monkeypatch.setattr(corrida, "ejecutor_trabajo", w)
    return vistos


def test_corrida_completa_reporta_resultado_con_el_triaje_inicial(cfg, monkeypatch):
    vistos = sustituir(monkeypatch)
    api = ApiFalsa(tareas=[tarea("A"), tarea("B")], memoria={"prefs.md": "x"})
    r = corrida.correr(cfg, api, POL, "programada")
    assert r["estado"] == "ok" and r["tareas"] == ["tarea A", "tarea B"]
    assert [v[0] for v in vistos] == ["triaje", "trabajo", "triaje", "trabajo"]
    tid, cuerpo = api.resultados[0]
    assert tid == "A" and cuerpo["estado"] == "hecha" and cuerpo["corrida_id"] == "C1"
    assert cuerpo["cuestionario"] == TRIAJE                       # el triaje se guarda tal cual (datos de decision)
    assert vistos[1][3] == TRIAJE                                  # y se le pasa al trabajo como pista
    cid, datos = api.cerradas[0]
    assert cid == "C1" and datos["estado"] == "ok" and datos["tokens"] == 2 * 1100 and datos["usd"] == pytest.approx(0.7)


def test_tarea_aprobada_se_ejecuta_en_modo_ejecutar(cfg, monkeypatch):
    vistos = sustituir(monkeypatch)
    corrida.correr(cfg, ApiFalsa(tareas=[tarea("A", "aprobada", accion={"tipo": "enviar_correo"})]), POL, "manual")
    assert ("trabajo", "A", "ejecutar") == vistos[1][:3]
    vistos.clear()
    corrida.correr(cfg, ApiFalsa(tareas=[tarea("B", "nueva")]), POL, "manual")
    assert vistos[1][2] == "preparar"


def test_sin_pendientes_no_toca_memoria_ni_claude(cfg, monkeypatch):
    vistos = sustituir(monkeypatch)
    api = ApiFalsa(tareas=[])
    r = corrida.correr(cfg, api, POL, "programada")
    assert vistos == [] and r["tareas"] == [] and api.cerradas[0][1]["tokens"] == 0


def test_tope_agotado_omite_la_corrida(cfg, monkeypatch):
    vistos = sustituir(monkeypatch)
    api = ApiFalsa(tareas=[tarea()], permitido=False)
    r = corrida.correr(cfg, api, POL, "programada")
    assert r["estado"] == "omitida" and vistos == [] and api.cerradas == []


def test_el_tope_se_revisa_entre_tareas(cfg, monkeypatch):
    sustituir(monkeypatch)
    api = ApiFalsa(tareas=[tarea("A"), tarea("B")])
    original = api.resultado

    def cerrar_el_grifo(tid, cuerpo):        # tras la primera tarea el servidor reporta el tope alcanzado
        api.permitido = False
        return original(tid, cuerpo)

    api.resultado = cerrar_el_grifo
    r = corrida.correr(cfg, api, POL, "programada")
    assert r["estado"] == "recortada" and r["tareas"] == ["tarea A"]
    assert api.cerradas[0][1]["estado"] == "recortada"


def test_presupuesto_de_la_corrida_corta(cfg, monkeypatch):
    sustituir(monkeypatch, trabajo=Salida(datos={"estado": "hecha", "mensaje": "ok", "avance": False}, tokens=10, usd=2.5))
    api = ApiFalsa(tareas=[tarea("A"), tarea("B")])
    r = corrida.correr(cfg, api, POL, "programada")      # usd_corrida = 2.0 y la primera ya gasto 2.55
    assert r["tareas"] == ["tarea A"] and r["estado"] == "recortada"


def test_fallos_repetidos_se_le_avisan_a_teo(cfg, monkeypatch):
    sustituir(monkeypatch, trabajo=Salida(error="claude excedio 900s", usd=0.1))
    api = ApiFalsa(tareas=[tarea("A")])
    corrida.correr(cfg, api, POL, "programada")
    assert api.resultados == []                                           # 1er fallo: se reintenta en la proxima corrida
    assert json.loads(cfg.estado_path.read_text())["fallos"] == {"A": 1}
    r = corrida.correr(cfg, api, POL, "programada")                       # 2do fallo: se avisa
    tid, cuerpo = api.resultados[0]
    assert cuerpo["estado"] == "espera_usuario" and "excedio" in cuerpo["mensaje"]
    assert json.loads(cfg.estado_path.read_text())["fallos"] == {}
    assert r["errores"]


def test_triaje_fallido_no_bloquea_el_trabajo(cfg, monkeypatch):
    sustituir(monkeypatch, triaje=Salida(error="x"))
    api = ApiFalsa(tareas=[tarea("A")])
    corrida.correr(cfg, api, POL, "programada")
    assert "cuestionario" not in api.resultados[0][1]


def test_la_corrida_siempre_se_cierra_aunque_algo_explote(cfg, monkeypatch):
    sustituir(monkeypatch)
    api = ApiFalsa(tareas=[tarea()])
    api.pendientes = lambda: (_ for _ in ()).throw(RuntimeError("red caida"))
    r = corrida.correr(cfg, api, POL, "programada")
    assert r["estado"] == "error" and api.cerradas[0][1]["estado"] == "error"


def test_memoria_se_sube_al_final(cfg, monkeypatch):
    def trabajo_que_aprende(cfg_, pol, sis, t, tri, modo, usd, sol=None):
        (cfg.memoria_dir / "aprendido.md").write_text("Teo prefiere respuestas cortas")
        return Salida(datos={"estado": "hecha", "mensaje": "ok", "avance": False})

    sustituir(monkeypatch)
    monkeypatch.setattr(corrida, "ejecutor_trabajo", trabajo_que_aprende)
    api = ApiFalsa(tareas=[tarea()], memoria={"prefs.md": "x"})
    corrida.correr(cfg, api, POL, "programada")
    assert api.mem["aprendido.md"]["contenido"] == "Teo prefiere respuestas cortas"


def test_talla_xs_explicita_omite_el_triaje_y_lleva_el_proyecto(cfg, monkeypatch):
    import json as _j
    ajustes = cfg.workdir.parent / "aj"
    ajustes.mkdir()
    (ajustes / "proyectos.json").write_text(_j.dumps({"proyectos": [{"id": "web", "repo": "TeoEchavarria/web"}]}))
    cfg = Config(memo_url="http://x", workdir=cfg.workdir, prompts_dir=cfg.prompts_dir, ajustes_dir=ajustes)
    vistos = sustituir(monkeypatch)
    llamado = {}
    monkeypatch.setattr(corrida.flujo, "correr", lambda *a: llamado.update(talla=a[5].talla, proyecto=a[5].proyecto.id) or {"tokens": 0, "cache": 0, "usd": 0.0, "error": None})
    api = ApiFalsa(tareas=[tarea("A", titulo="[web] #xs Cambiar footer")])
    corrida.correr(cfg, api, POL, "programada")
    assert vistos == [] and llamado == {"talla": "xs", "proyecto": "web"}      # con proyecto manda el flujo por etapas, no el triaje clasico
    assert "PROYECTO: web" in corrida.prompt_trabajo(tarea("A"), None, corrida.proyectos.resolver(
        "[web] #xs x", corrida.proyectos.cargar_proyectos(cfg.config_dir, ajustes)))


def test_con_proyecto_el_agente_trabaja_en_un_worktree(cfg, monkeypatch, tmp_path):
    import subprocess
    from agente.proyectos import Proyecto, Solicitud
    remoto = tmp_path / "r"
    remoto.mkdir()
    env = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t",
           "PATH": "/usr/bin:/bin:/opt/homebrew/bin", "HOME": str(tmp_path)}
    for a in (["init", "-b", "main"], ["commit", "--allow-empty", "-m", "i"]):
        subprocess.run(["git", *a], cwd=remoto, check=True, capture_output=True, env=env)
    monkeypatch.setattr(corrida.repos, "asegurar_clon",
                        lambda rd, pr, tk="": corrida.repos.git(["clone", str(remoto), str(rd / pr.id)]) and rd / pr.id)
    visto = {}
    monkeypatch.setattr(corrida, "ejecutar", lambda *a, **k: visto.update(cwd=k["cwd"]) or Salida(datos={"estado": "hecha", "mensaje": "ok", "avance": False}))
    s = corrida.ejecutor_trabajo(cfg, POL, "S", tarea("T1"), None, "preparar", 1.0, Solicitud("x", Proyecto(id="r", repo="x/r"), "s", "tarea"))
    assert s.datos and visto["cwd"] == cfg.espacio_dir / "T1" / "repo" and visto["cwd"].is_dir()
