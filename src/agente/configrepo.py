"""Configuracion de un proyecto como codigo: el `.memo-agente.yml` de uno de sus repos (docs/ambientes.md).

El archivo describe el flujo de ambientes (ramas, auto-merge, auto-validate, autorizacion), las validaciones y los workflows de CI por ambiente. MANDA sobre lo
que se edite en la interfaz. Se lee de la rama de entrada del repo elegido por la API de GitHub (nunca del worktree del agente: el agente no debe poder cambiar
sus propias reglas), se valida con el mismo rigor que los ajustes y se deja en una cache (`/work/config-repo/<proyecto>.json`) que `proyectos.cargar_proyectos`
superpone SIN red. Si el archivo se rompe, se conserva la ultima version buena y se avisa."""
from __future__ import annotations

import base64
import json
import os
import re
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

import httpx

RUTA_DEFECTO = ".memo-agente.yml"
API = "https://api.github.com"
MAX_BYTES = 64 * 1024
MAX_RAMAS = 6
_ALIAS = re.compile(r"[a-z][a-z0-9_-]{0,30}")
_RAMA = re.compile(r"[A-Za-z0-9._/-]{1,100}")
_WORKFLOW = re.compile(r"[A-Za-z0-9._-]{1,100}\.ya?ml")
_RUTA = re.compile(r"[A-Za-z0-9._/-]{1,200}")
AUTORIZACIONES = ("ninguna", "persona")
MOMENTOS = ("promover", "merge")
_RAIZ = {"version", "proyecto", "flujo", "repos", "validaciones"}
_FLUJO = {"ambiente", "rama", "auto_merge", "auto_validate", "autorizacion", "validar", "pipelines"}
_PIPE = {"workflow", "al", "requerido", "inputs", "ref"}


@dataclass
class Resultado:
    ok: bool = False
    datos: dict = field(default_factory=dict)
    errores: list = field(default_factory=list)
    avisos: list = field(default_factory=list)


def ruta_cache(workdir: Path, pid: str) -> Path:
    return Path(workdir) / "config-repo" / f"{pid}.json"


def workdir_defecto() -> Path:
    return Path(os.environ.get("WORKDIR") or "/work")


def leer_cache(workdir: Path | None, pid: str) -> dict | None:
    try:
        d = json.loads(ruta_cache(workdir or workdir_defecto(), pid).read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else None
    except (OSError, ValueError):
        return None


def escribir_cache(workdir: Path, pid: str, d: dict) -> None:
    r = ruta_cache(workdir, pid)
    r.parent.mkdir(parents=True, exist_ok=True)
    tmp = r.with_name(r.name + f".{os.getpid()}-{threading.get_ident()}.tmp")
    tmp.write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, r)


# ------------------------------------------------------------------ analisis del YAML
def _lista_str(v, ruta: str, errores: list, maximo: int = 10) -> list[str]:
    if v in (None, ""):
        return []
    if not isinstance(v, list) or not all(isinstance(x, str) for x in v):
        errores.append(f"{ruta}: must be a list of text")
        return []
    if len(v) > maximo:
        errores.append(f"{ruta}: at most {maximo} items")
    return [x.strip() for x in v[:maximo] if x.strip()]


def _bool(v, ruta: str, errores: list, defecto: bool = False) -> bool:
    if v is None:
        return defecto
    if not isinstance(v, bool):
        errores.append(f"{ruta}: must be true or false")
        return defecto
    return v


def _pipeline(x, ruta: str, errores: list, avisos: list) -> dict | None:
    if not isinstance(x, dict):
        errores.append(f"{ruta}: must be a mapping with `workflow`")
        return None
    for k in x:
        if k not in _PIPE:
            avisos.append(f"{ruta}.{k}: unknown key (ignored)")
    wf = str(x.get("workflow") or "").strip()
    if not _WORKFLOW.fullmatch(wf):
        errores.append(f"{ruta}.workflow: a workflow file name such as ci.yml")
        return None
    al = str(x.get("al") or "promover").strip().lower()
    if al not in MOMENTOS:
        errores.append(f"{ruta}.al: must be one of {', '.join(MOMENTOS)}")
        return None
    ins = x.get("inputs") or {}
    if not isinstance(ins, dict) or len(ins) > 10 or not all(isinstance(k, str) and isinstance(v, (str, int, float, bool)) for k, v in ins.items()):
        errores.append(f"{ruta}.inputs: up to 10 simple values")
        ins = {}
    ref = str(x.get("ref") or "").strip()
    if ref and not _RAMA.fullmatch(ref):
        errores.append(f"{ruta}.ref: invalid branch name")
        ref = ""
    return {"workflow": wf, "al": al, "requerido": _bool(x.get("requerido"), f"{ruta}.requerido", errores, al == "promover"),
            "inputs": {str(k): str(v).lower() if isinstance(v, bool) else str(v) for k, v in ins.items()}, "ref": ref}


def normalizar(raw, aliases: tuple[str, ...]) -> Resultado:
    """Valida el contenido ya cargado y lo deja en la forma que usa `proyectos` (ver `proyectos._superponer`). Errores con la ruta del campo."""
    r = Resultado()
    if raw is None:
        r.errores.append("the file is empty")
        return r
    if not isinstance(raw, dict):
        r.errores.append("the file must be a mapping (key: value)")
        return r
    for k in raw:
        if k not in _RAIZ:
            r.avisos.append(f"{k}: unknown key (ignored)")
    if raw.get("version") not in (None, 1):
        r.errores.append("version: only version 1 is supported")
    datos: dict = {"origen": []}
    # --- proyecto
    pr = raw.get("proyecto")
    if pr is not None:
        if not isinstance(pr, dict):
            r.errores.append("proyecto: must be a mapping")
        else:
            out = {}
            for k in ("talla", "talla_minima"):
                if k in pr:
                    v = str(pr[k]).lower()
                    if v in ("xs", "s", "m", "l"):
                        out[k] = v
                    else:
                        r.errores.append(f"proyecto.{k}: must be xs, s, m or l")
            if "max_agentes" in pr:
                if isinstance(pr["max_agentes"], int) and not isinstance(pr["max_agentes"], bool) and 1 <= pr["max_agentes"] <= 8:
                    out["max_agentes"] = pr["max_agentes"]
                else:
                    r.errores.append("proyecto.max_agentes: a number from 1 to 8")
            if "memoria" in pr:
                out["memoria"] = _bool(pr["memoria"], "proyecto.memoria", r.errores)
            if out:
                datos["proyecto"] = out
                datos["origen"] += list(out)
    # --- flujo (cadena de ambientes) -> una cadena por repo
    flujo = raw.get("flujo")
    por_repo: dict[str, list] = {a: [] for a in aliases}
    primera_av = None
    if flujo is not None:
        if not isinstance(flujo, list) or not flujo:
            r.errores.append("flujo: must be a list of environments")
        elif len(flujo) > MAX_RAMAS:
            r.errores.append(f"flujo: at most {MAX_RAMAS} environments")
        else:
            nombres = set()
            for i, e in enumerate(flujo):
                ruta = f"flujo[{i}]"
                if not isinstance(e, dict):
                    r.errores.append(f"{ruta}: must be a mapping")
                    continue
                for k in e:
                    if k not in _FLUJO:
                        r.avisos.append(f"{ruta}.{k}: unknown key (ignored)")
                amb = str(e.get("ambiente") or ("dev" if i == 0 else "prod" if i == len(flujo) - 1 else f"env{i + 1}")).strip().lower()
                if not _ALIAS.fullmatch(amb):
                    r.errores.append(f"{ruta}.ambiente: a short lowercase name")
                    continue
                if amb in nombres:
                    r.errores.append(f"{ruta}.ambiente: `{amb}` is repeated")
                nombres.add(amb)
                rama = e.get("rama")
                if isinstance(rama, str):
                    ramas = {a: rama.strip() for a in aliases}
                elif isinstance(rama, dict):
                    ramas = {str(a): str(b).strip() for a, b in rama.items()}
                    for a in ramas:
                        if a not in aliases:
                            r.avisos.append(f"{ruta}.rama.{a}: that repository is not in this project (ignored)")
                else:
                    r.errores.append(f"{ruta}.rama: a branch name, or a mapping repo → branch")
                    continue
                for a, b in ramas.items():
                    if a in aliases and (not _RAMA.fullmatch(b) or ".." in b or b.startswith(("-", "/"))):
                        r.errores.append(f"{ruta}.rama: invalid branch name `{b}`")
                aut = str(e.get("autorizacion") or "ninguna").lower()
                if aut not in AUTORIZACIONES:
                    r.errores.append(f"{ruta}.autorizacion: must be ninguna or persona")
                    aut = "ninguna"
                ultima = len(flujo) > 1 and i == len(flujo) - 1
                if ultima and aut != "persona":
                    r.avisos.append(f"{ruta}: the last environment always needs a person's authorization (forced)")
                    aut = "persona"
                pipes = []
                crudo = e.get("pipelines") or []
                if not isinstance(crudo, list) or len(crudo) > 5:
                    r.errores.append(f"{ruta}.pipelines: a list of up to 5 workflows")
                    crudo = []
                for j, pp in enumerate(crudo):
                    n = _pipeline(pp, f"{ruta}.pipelines[{j}]", r.errores, r.avisos)
                    if n:
                        pipes.append(n)
                rd = {"rama": "", "ambiente": amb, "auto_merge": _bool(e.get("auto_merge"), f"{ruta}.auto_merge", r.errores) and not ultima,
                      "auto_validate": _bool(e.get("auto_validate"), f"{ruta}.auto_validate", r.errores), "autorizacion": aut,
                      "validar": _lista_str(e.get("validar"), f"{ruta}.validar", r.errores), "pipelines": pipes}
                if ultima and e.get("auto_merge"):
                    r.avisos.append(f"{ruta}.auto_merge: production never merges by itself (ignored)")
                if i == 0:
                    primera_av = rd["auto_validate"]
                for a in aliases:
                    if a in ramas:
                        por_repo[a].append({**rd, "rama": ramas[a]})
            for a, cadena in por_repo.items():
                if cadena and len({x["rama"] for x in cadena}) != len(cadena):
                    r.errores.append(f"flujo: repository `{a}` repeats a branch")
            if not any(por_repo.values()):
                r.errores.append("flujo: no environment applies to any repository of this project")
            datos["origen"].append("flujo")
    # --- repos: validaciones por repo
    repos = raw.get("repos")
    validar_repo: dict[str, list] = {}
    if repos is not None:
        if not isinstance(repos, dict):
            r.errores.append("repos: must be a mapping alias → settings")
        else:
            for a, v in repos.items():
                if a not in aliases:
                    r.avisos.append(f"repos.{a}: that repository is not in this project (ignored)")
                    continue
                if not isinstance(v, dict):
                    r.errores.append(f"repos.{a}: must be a mapping")
                    continue
                if "validar" in v:
                    validar_repo[a] = _lista_str(v["validar"], f"repos.{a}.validar", r.errores)
                    if "validar" not in datos["origen"]:
                        datos["origen"].append("validar")
    # --- validaciones: umbrales
    val = raw.get("validaciones")
    if val is not None:
        if not isinstance(val, dict):
            r.errores.append("validaciones: must be a mapping")
        else:
            out = {}
            if "max_lineas" in val:
                if isinstance(val["max_lineas"], int) and not isinstance(val["max_lineas"], bool) and 50 <= val["max_lineas"] <= 20000:
                    out["max_lineas"] = val["max_lineas"]
                else:
                    r.errores.append("validaciones.max_lineas: a number from 50 to 20000")
            if "archivos_prohibidos" in val:
                pats = _lista_str(val["archivos_prohibidos"], "validaciones.archivos_prohibidos", r.errores, 20)
                if any(".." in x or x.startswith("/") for x in pats):
                    r.errores.append("validaciones.archivos_prohibidos: relative patterns only")
                    pats = []
                out["archivos_prohibidos"] = pats
            if out:
                datos["validaciones"] = out
                datos["origen"].append("validaciones")
    repos_out = {a: {} for a in aliases}
    for a in aliases:
        if por_repo.get(a):
            repos_out[a]["ramas"] = por_repo[a]
        if a in validar_repo:
            repos_out[a]["validar"] = validar_repo[a]
    datos["repos"] = {a: v for a, v in repos_out.items() if v}
    if primera_av is not None:
        datos["auto_validate"] = primera_av
    if any(e for e in datos["origen"] if e in ("flujo",)) and "auto_validate" in datos:
        datos["origen"].append("auto_validate")
    r.datos = datos
    r.ok = not r.errores
    return r


def parsear(texto: str, aliases: tuple[str, ...]) -> Resultado:
    """YAML -> Resultado. Un YAML mal formado da el error con linea y columna."""
    import yaml
    if len(texto.encode("utf-8")) > MAX_BYTES:
        return Resultado(errores=[f"the file is larger than {MAX_BYTES // 1024} KB"])
    try:
        raw = yaml.safe_load(texto)
    except yaml.YAMLError as e:
        m = getattr(e, "problem_mark", None)
        donde = f"line {m.line + 1}, column {m.column + 1}: " if m else ""
        return Resultado(errores=[donde + (getattr(e, "problem", None) or "invalid YAML")])
    return normalizar(raw, aliases)


# ------------------------------------------------------------------ lectura desde GitHub
def _h(token: str) -> dict:
    return {"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28"}


def bajar(workdir: Path, pid: str, repo: str, rama: str, ruta: str, aliases: tuple[str, ...], token: str, cliente: httpx.Client | None = None,
          guardar: bool = True) -> dict:
    """Lee `ruta` de la rama `rama` de `repo` (con ETag: si no cambio casi no cuesta), lo valida y actualiza la cache. Devuelve la cache.
    Estados: `ok`, `missing` (el archivo no existe: no es un error), `invalid` (se conserva la ultima version buena), `error` (red/permisos)."""
    previa = leer_cache(workdir, pid) or {}
    if previa.get("repo") != repo or previa.get("ruta") != ruta or previa.get("rama") != rama:
        previa = {}                                              # otro origen: lo anterior ya no vale
    nueva = {**previa, "repo": repo, "ruta": ruta, "rama": rama, "leido": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}

    def cerrar(**kw) -> dict:
        nueva.update(kw)
        if guardar:
            try:
                escribir_cache(workdir, pid, nueva)
            except OSError:
                pass
        return nueva
    if not token:
        return cerrar(estado="error", errores=["no GitHub token to read the configuration file"])
    if not _RUTA.fullmatch(ruta) or ".." in ruta:
        return cerrar(estado="error", errores=["invalid file path"])
    cab = _h(token)
    if previa.get("etag"):
        cab["If-None-Match"] = previa["etag"]
    try:
        r = (cliente or httpx.Client(timeout=20)).get(f"{API}/repos/{repo}/contents/{ruta}", params={"ref": rama}, headers=cab)
    except httpx.HTTPError as e:
        return cerrar(estado="error", errores=[f"could not reach GitHub: {type(e).__name__}"])
    if r.status_code == 304 and previa.get("estado") in ("ok", "invalid"):
        return cerrar()
    if r.status_code == 404:
        return cerrar(estado="missing", sha="", etag="", texto="", datos={}, errores=[], avisos=[])
    if r.status_code in (401, 403):
        return cerrar(estado="error", errores=[f"GitHub refused to read {ruta} ({r.status_code}): the token needs access to {repo}"])
    if r.status_code != 200:
        return cerrar(estado="error", errores=[f"GitHub answered {r.status_code}"])
    cuerpo = r.json()
    if isinstance(cuerpo, list) or cuerpo.get("type") != "file":
        return cerrar(estado="error", errores=[f"{ruta} is not a file"])
    try:
        texto = base64.b64decode(cuerpo.get("content") or "").decode("utf-8")
    except (ValueError, UnicodeDecodeError):
        return cerrar(estado="invalid", sha=cuerpo.get("sha", ""), etag=r.headers.get("etag", ""), errores=["the file is not valid UTF-8 text"])
    res = parsear(texto, aliases)
    if res.ok:
        return cerrar(estado="ok", sha=cuerpo.get("sha", ""), etag=r.headers.get("etag", ""), texto=texto, datos=res.datos, errores=[], avisos=res.avisos)
    return cerrar(estado="invalid", sha=cuerpo.get("sha", ""), etag=r.headers.get("etag", ""), texto=texto, errores=res.errores, avisos=res.avisos)   # datos: la ultima version buena


def origen_de(p) -> tuple[str, str, str, tuple[str, ...]] | None:
    """(owner/repo, rama de entrada, ruta, alias de los repos) del archivo de configuracion de un proyecto, o None si no usa ninguno."""
    if not getattr(p, "config_repo", ""):
        return None
    r = p.repo_por(p.config_repo)
    if r is None:
        return None
    return r.repo, r.cadena[0].nombre, p.config_path or RUTA_DEFECTO, tuple(x.alias for x in p.repos)


def sincronizar(workdir: Path, proyectos: dict, token_de, cliente: httpx.Client | None = None) -> dict:
    """Baja el `.memo-agente.yml` de cada proyecto que lo usa y deja su cache al dia. `token_de(proyecto)` da el token de GitHub. Nunca lanza."""
    out = {}
    for pid, p in proyectos.items():
        o = origen_de(p)
        if o is None:
            continue
        repo, rama, ruta, aliases = o
        try:
            out[pid] = bajar(workdir, pid, repo, rama, ruta, aliases, token_de(p), cliente)
        except Exception as e:  # noqa: BLE001 - un repo con problemas no debe frenar a los demas
            out[pid] = {"estado": "error", "errores": [str(e)[:200]]}
    return out


def plantilla_desde(p) -> str:
    """Un `.memo-agente.yml` inicial con lo que el proyecto tiene hoy en los ajustes (el punto de partida de «Create from current settings»)."""
    import yaml
    repos = list(p.repos)
    cadenas = {r.alias: [b.nombre for b in r.cadena] for r in repos}
    n = max(len(c) for c in cadenas.values())
    flujo = []
    for i in range(n):
        ramas = {a: c[i] for a, c in cadenas.items() if i < len(c)}
        rama = next(iter(ramas.values())) if len(set(ramas.values())) == 1 and len(ramas) == len(repos) else ramas
        b = next((r.cadena[i] for r in repos if i < len(r.cadena)), None)
        e = {"ambiente": b.ambiente or ("dev" if i == 0 else "prod" if i == n - 1 else f"env{i + 1}") if n > 1 else (b.ambiente or "dev"), "rama": rama}
        if i == n - 1 and n > 1:
            e["autorizacion"] = "persona"
        else:
            e["auto_merge"] = bool(b and b.auto_merge)
        if i == 0:
            e["auto_validate"] = bool(p.auto_validate)
        flujo.append(e)
    doc = {"version": 1, "proyecto": {"talla_minima": p.talla_minima, "max_agentes": p.max_agentes, "memoria": bool(p.memoria)}, "flujo": flujo}
    validar = {r.alias: {"validar": list(r.validar)} for r in repos if r.validar}
    if validar:
        doc["repos"] = validar
    cuerpo = yaml.safe_dump(doc, sort_keys=False, allow_unicode=True, default_flow_style=False)
    return (f"# memo-agente · configuracion del proyecto `{p.id}` (referencia: docs/ambientes.md)\n"
            "# Este archivo MANDA sobre lo que se edite en la interfaz. Se lee de la rama de entrada del repo y el agente no puede modificarlo.\n"
            "# Mas opciones: `pipelines:` por ambiente (workflows de GitHub Actions) y `validaciones:` (umbrales y archivos prohibidos).\n" + cuerpo)


def proponer_pr(repo: str, rama: str, ruta: str, texto: str, token: str, titulo: str = "", cliente: httpx.Client | None = None) -> dict:
    """Abre un PR contra `rama` que crea o actualiza `ruta` con `texto` (rama nueva `memo-config/<hora>`). NUNCA escribe directo en la rama de entrada: lo fusiona una persona."""
    from . import repos as _repos
    if not token:
        raise _repos.ErrorGit("There is no GitHub token to open the pull request.")
    c = cliente or httpx.Client(timeout=30)
    h = _h(token)

    def llamar(metodo, ruta_api, **kw):
        try:
            r = c.request(metodo, f"{API}/repos/{repo}{ruta_api}", headers=h, **kw)
        except httpx.HTTPError as e:
            raise _repos.ErrorGit(f"Could not reach GitHub: {type(e).__name__}.") from None
        return r
    base = llamar("GET", f"/git/ref/heads/{rama}")
    if base.status_code != 200:
        raise _repos.ErrorGit(f"Could not read branch {rama} ({base.status_code}).")
    nueva = "memo-config/" + time.strftime("%Y%m%d-%H%M%S", time.gmtime())
    r = llamar("POST", "/git/refs", json={"ref": f"refs/heads/{nueva}", "sha": base.json()["object"]["sha"]})
    if r.status_code not in (200, 201):
        raise _repos.ErrorGit(f"Could not create the branch ({r.status_code}): the token needs write access to {repo}.")
    previo = llamar("GET", f"/contents/{ruta}", params={"ref": nueva})
    cuerpo = {"message": titulo or f"memo-agente: update {ruta}", "content": base64.b64encode(texto.encode("utf-8")).decode(), "branch": nueva}
    if previo.status_code == 200 and isinstance(previo.json(), dict):
        cuerpo["sha"] = previo.json().get("sha", "")
    r = llamar("PUT", f"/contents/{ruta}", json=cuerpo)
    if r.status_code not in (200, 201):
        raise _repos.ErrorGit(f"Could not write {ruta} ({r.status_code}).")
    r = llamar("POST", "/pulls", json={"title": titulo or f"memo-agente: update {ruta}", "head": nueva, "base": rama,
                                          "body": f"Opened from the memo-agente interface (Environments → Edit config).\n\nThis file drives the project's environments, validations and pipelines. Review it and merge it yourself: it is never merged automatically."})
    if r.status_code not in (200, 201):
        raise _repos.ErrorGit(f"Could not open the pull request ({r.status_code}).")
    pr = r.json()
    return {"url": pr.get("html_url", ""), "number": pr.get("number"), "branch": nueva}
