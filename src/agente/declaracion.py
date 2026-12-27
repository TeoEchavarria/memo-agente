"""Lo declarativo y editable desde la interfaz, en el volumen `/ajustes`:

    jobs/*.yml                 bundles estilo Databricks (ver jobs.py)
    prompts/<job>/<task>.md    el prompt de cada tarea-agente (notebook_task.notebook_path)
    skills/<nombre>/SKILL.md   Agent Skills (frontmatter name + description)
    mcp.json                   servidores MCP (formato estandar de Claude: {"mcpServers": {...}})
    mcp-lectura.json           {servidor: [herramientas de SOLO LECTURA]}
    pedidos/<id>.json          "Run now" pedidos desde la interfaz

El servicio `ajustes` escribe; el agente solo lee (y cae a `config/` del repo si el volumen no existe)."""
from __future__ import annotations

import json
import os
import re
import shutil
import uuid
from pathlib import Path

import yaml

from . import jobs as J

NOMBRE = re.compile(r"[a-z0-9][a-z0-9\-]{0,62}")
CLAVE_JOB = re.compile(r"[A-Za-z0-9_\-]{1,60}")
MAX_ARCHIVO = 64 * 1024


def escribir(ruta: Path, texto: str, modo: int = 0o644) -> None:
    ruta.parent.mkdir(parents=True, exist_ok=True)
    tmp = ruta.with_name(ruta.name + ".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, modo)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(texto)
    os.replace(tmp, ruta)
    os.chmod(ruta, modo)


def dentro(base: Path, relativa: str) -> Path:
    """Resuelve `relativa` dentro de `base`; rechaza `..`, rutas absolutas y enlaces que se salgan."""
    if relativa.startswith("./"):
        relativa = relativa[2:]
    if relativa.startswith("/") or not relativa:
        raise ValueError("The path must stay inside the workspace folder.")
    p = (base / relativa).resolve()
    if base.resolve() not in p.parents:
        raise ValueError("The path must stay inside the workspace folder.")
    return p


WS = "/Workspace/"
EXT_WS = (".md", ".py", ".txt", ".json", ".sql")


def ruta_ws(base: Path, ruta: str) -> Path:
    """`/Workspace/a/b.md` -> `<base>/workspace/a/b.md`. Las rutas antiguas (`./prompts/x.md`) se resuelven dentro de `base`.
    Nunca sale de la carpeta (sin `..`, sin absolutas, sin enlaces que escapen)."""
    if ruta.startswith(WS):
        return dentro(base / "workspace", ruta[len(WS):])
    return dentro(base, ruta)


def listar_ws(d: Path, semillas: Path) -> list[dict]:
    """Archivos del workspace: los del volumen mandan sobre los de las semillas del repo."""
    vistos: dict[str, dict] = {}
    for base in (semillas / "workspace", d / "workspace"):
        for f in sorted(base.rglob("*")) if base.is_dir() else []:
            if f.is_file() and f.suffix in EXT_WS and not any(p.startswith(".") for p in f.relative_to(base).parts):
                rel = f.relative_to(base).as_posix()
                vistos[rel] = {"path": WS + rel, "bytes": f.stat().st_size, "kind": "script" if f.suffix == ".py" else "prompt" if f.suffix == ".md" else "file"}
    return [vistos[k] for k in sorted(vistos)]


def leer_ws(d: Path, semillas: Path, ruta: str) -> str:
    for base in (d, semillas):
        try:
            p = ruta_ws(base, ruta)
        except ValueError:
            continue
        if p.is_file():
            return p.read_text(encoding="utf-8")
    raise FileNotFoundError(ruta)


def guardar_ws(d: Path, ruta: str, texto: str) -> None:
    if not ruta.startswith(WS) or Path(ruta).suffix not in EXT_WS:
        raise ValueError("Workspace files live under /Workspace/ and end in .md, .py, .txt, .json or .sql.")
    if len(texto.encode()) > MAX_ARCHIVO:
        raise ValueError("The file is larger than 64 KB.")
    escribir(ruta_ws(d, ruta), texto)


def borrar_ws(d: Path, ruta: str) -> None:
    if not ruta.startswith(WS):
        raise ValueError("Workspace files live under /Workspace/.")
    ruta_ws(d, ruta).unlink(missing_ok=True)


def marca(d: Path) -> float:
    """Cambia cuando se toca cualquier archivo declarativo (para que el agente relea)."""
    mayor = 0.0
    for sub in ("jobs", "skills", "prompts", "workspace", "pedidos"):
        for r, _, fs in os.walk(d / sub):
            for f in fs:
                try:
                    mayor = max(mayor, (Path(r) / f).stat().st_mtime)
                except OSError:
                    pass
    for f in ("mcp.json", "mcp-lectura.json"):
        try:
            mayor = max(mayor, (d / f).stat().st_mtime)
        except OSError:
            pass
    return mayor


def sembrar(d: Path, semillas: Path) -> None:
    """Primer arranque: copia los ejemplos del repo (`config/jobs`, `config/skills`, `config/prompts`)."""
    for sub in ("jobs", "skills", "prompts", "workspace"):
        if not (d / sub).exists() and (semillas / sub).is_dir():
            shutil.copytree(semillas / sub, d / sub)


# ------------------------------------------------------------------ jobs
def archivos_jobs(d: Path, semillas: Path) -> list[Path]:
    base = d / "jobs" if (d / "jobs").is_dir() else semillas / "jobs"
    return sorted(base.glob("*.yml")) if base.is_dir() else []


def cargar_jobs(d: Path, semillas: Path, target: str | None = None) -> tuple[list[J.Job], dict[str, str]]:
    """(jobs, errores_de_archivo). Un archivo roto no tumba a los demas."""
    todos: list[J.Job] = []
    rotos: dict[str, str] = {}
    for f in archivos_jobs(d, semillas):
        try:
            todos += J.parse(f.read_text(encoding="utf-8"), f.name, target)
        except (ValueError, OSError) as e:
            rotos[f.name] = str(e)
    vistos: set[str] = set()
    for j in todos:
        if j.clave in vistos:
            j.errores.append(f"Duplicate job key '{j.clave}' in {j.archivo}.")
        vistos.add(j.clave)
    J.validar_todos(todos, {s["name"] for s in listar_skills(d, semillas)}, set(leer_mcp(d, semillas)))
    return todos, rotos


def guardar_archivo_job(d: Path, clave: str, texto: str, semillas: Path) -> list[J.Job]:
    if not CLAVE_JOB.fullmatch(clave):
        raise ValueError("The job key may only use letters, digits, '_' and '-'.")
    if len(texto.encode()) > MAX_ARCHIVO:
        raise ValueError("The file is larger than 64 KB.")
    nuevos = J.parse(texto, f"{clave}.yml")
    if not nuevos:
        raise ValueError("The file defines no jobs. Add them under resources.jobs.")
    otros, _ = cargar_jobs(d, semillas)
    ajenas = {j.clave for j in otros if j.archivo != f"{clave}.yml"}
    for j in nuevos:
        if j.clave in ajenas:
            raise ValueError(f"A job with key '{j.clave}' already exists in another file.")
        if j.errores:
            raise ValueError(f"{j.nombre}: {j.errores[0]}")
    escribir(d / "jobs" / f"{clave}.yml", texto if texto.endswith("\n") else texto + "\n")
    return nuevos


def archivo_de(d: Path, clave_job: str, semillas: Path) -> Path | None:
    todos, _ = cargar_jobs(d, semillas)
    j = next((x for x in todos if x.clave == clave_job), None)
    if not j:
        return None
    destino = d / "jobs" / j.archivo
    if not destino.exists():                                   # primer cambio sobre una semilla: se copia al volumen
        escribir(destino, (semillas / "jobs" / j.archivo).read_text(encoding="utf-8"))
    return destino


# ------------------------------------------------------------------ prompts
def leer_prompt(d: Path, semillas: Path, ruta: str) -> str:
    if ruta.startswith(WS):
        return leer_ws(d, semillas, ruta)
    for base in (d, semillas):
        try:
            p = dentro(base, ruta)
        except ValueError:
            continue
        if p.is_file():
            return p.read_text(encoding="utf-8")
    raise FileNotFoundError(ruta)


def guardar_prompt(d: Path, ruta: str, texto: str) -> None:
    if ruta.startswith(WS):
        return guardar_ws(d, ruta, texto)
    if len(texto.encode()) > MAX_ARCHIVO:
        raise ValueError("The prompt is larger than 64 KB.")
    if not ruta.endswith(".md"):
        raise ValueError("Prompt files must end in .md.")
    escribir(dentro(d, ruta), texto)


# ------------------------------------------------------------------ skills
def _frontmatter(texto: str) -> dict:
    m = re.match(r"---\s*\n(.*?)\n---\s*\n", texto, re.S)
    if not m:
        raise ValueError("SKILL.md must start with a --- frontmatter block containing name and description.")
    try:
        meta = yaml.safe_load(m.group(1)) or {}
    except yaml.YAMLError:
        raise ValueError("The SKILL.md frontmatter is not valid YAML.") from None
    if not isinstance(meta, dict):
        raise ValueError("The SKILL.md frontmatter must be a mapping.")
    return meta


def listar_skills(d: Path, semillas: Path) -> list[dict]:
    base = d / "skills" if (d / "skills").is_dir() else semillas / "skills"
    salida = []
    for f in sorted(base.glob("*/SKILL.md")) if base.is_dir() else []:
        try:
            meta = _frontmatter(f.read_text(encoding="utf-8"))
        except (ValueError, OSError):
            meta = {}
        salida.append({"name": f.parent.name, "description": str(meta.get("description", "")), "bytes": f.stat().st_size,
                       "valid": bool(meta.get("description")) and meta.get("name") == f.parent.name})
    return salida


def leer_skill(d: Path, semillas: Path, nombre: str) -> str:
    if not NOMBRE.fullmatch(nombre):
        raise FileNotFoundError(nombre)
    for base in (d / "skills", semillas / "skills"):
        f = base / nombre / "SKILL.md"
        if f.is_file():
            return f.read_text(encoding="utf-8")
    raise FileNotFoundError(nombre)


def guardar_skill(d: Path, nombre: str, texto: str) -> None:
    if not NOMBRE.fullmatch(nombre):
        raise ValueError("The skill name must be kebab-case: lowercase letters, digits and '-', up to 63 characters.")
    if len(texto.encode()) > MAX_ARCHIVO:
        raise ValueError("SKILL.md is larger than 64 KB.")
    meta = _frontmatter(texto)
    if meta.get("name") != nombre:
        raise ValueError(f"The frontmatter name must be '{nombre}'.")
    if not str(meta.get("description", "")).strip():
        raise ValueError("The frontmatter needs a description so the agent knows when to use the skill.")
    escribir(d / "skills" / nombre / "SKILL.md", texto)


def borrar_skill(d: Path, nombre: str) -> None:
    if not NOMBRE.fullmatch(nombre):
        raise ValueError("Unknown skill.")
    shutil.rmtree(d / "skills" / nombre, ignore_errors=True)


def texto_skills(d: Path, semillas: Path, nombres: list[str]) -> str:
    """Las skills elegidas, listas para `--append-system-prompt` (la sesion va aislada: no carga plugins)."""
    partes = []
    for n in nombres:
        try:
            t = leer_skill(d, semillas, n)
        except FileNotFoundError:
            continue
        partes.append(f"## Skill: {n}\n" + re.sub(r"\A---\s*\n.*?\n---\s*\n", "", t, flags=re.S).strip())
    return ("\n\n# Skills available for this task\nFollow these instructions when they apply.\n\n" + "\n\n".join(partes)) if partes else ""


# ------------------------------------------------------------------ MCP
def leer_mcp(d: Path, semillas: Path | None = None) -> dict:
    for f in (d / "mcp.json", *(([semillas / "mcp.json"]) if semillas else [])):
        try:
            cfg = json.loads(f.read_text(encoding="utf-8"))
            if isinstance(cfg.get("mcpServers"), dict):
                return cfg["mcpServers"]
        except (OSError, ValueError, AttributeError):
            continue
    return {}


def leer_lectura(d: Path) -> dict[str, list[str]] | None:
    try:
        v = json.loads((d / "mcp-lectura.json").read_text(encoding="utf-8"))
        return {k: [str(x) for x in t] for k, t in v.items()} if isinstance(v, dict) else None
    except (OSError, ValueError):
        return None


def validar_servidor(nombre: str, spec: dict) -> dict:
    if not NOMBRE.fullmatch(nombre):
        raise ValueError("The server name must be kebab-case: lowercase letters, digits and '-'.")
    if not isinstance(spec, dict):
        raise ValueError("Invalid server definition.")
    tipo = spec.get("type") or ("http" if spec.get("url") else "stdio")
    if tipo == "stdio":
        cmd = str(spec.get("command", "")).strip()
        if not cmd or any(c in cmd for c in "\n\r"):
            raise ValueError("A stdio server needs a command.")
        args = [str(a) for a in spec.get("args") or []]
        env = {str(k): str(v) for k, v in (spec.get("env") or {}).items()}
        if not all(re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", k) for k in env):
            raise ValueError("Environment variable names may only use letters, digits and '_'.")
        out = {"command": cmd, "args": args}
        if env:
            out["env"] = env
        return out
    if tipo in ("http", "sse"):
        url = str(spec.get("url", "")).strip()
        if not re.match(r"https?://[^\s]+$", url):
            raise ValueError("The URL must start with http:// or https://.")
        out = {"type": tipo, "url": url}
        h = {str(k): str(v) for k, v in (spec.get("headers") or {}).items()}
        if h:
            out["headers"] = h
        return out
    raise ValueError("The type must be stdio, http or sse.")


def guardar_mcp(d: Path, nombre: str, spec: dict, lectura: list[str] | None, semillas: Path | None = None) -> None:
    """Valores en blanco de env/headers conservan el valor anterior (la interfaz nunca los ve)."""
    nuevo = validar_servidor(nombre, spec)
    todos = leer_mcp(d, semillas)
    previo = todos.get(nombre, {})
    for campo in ("env", "headers"):
        for k, v in list((nuevo.get(campo) or {}).items()):
            if v == "":
                if k in (previo.get(campo) or {}):
                    nuevo[campo][k] = previo[campo][k]
                else:
                    del nuevo[campo][k]
    todos[nombre] = nuevo
    escribir(d / "mcp.json", json.dumps({"mcpServers": todos}, indent=2), 0o600)
    if lectura is not None:
        actual = leer_lectura(d) or {}
        actual[nombre] = [str(t).strip() for t in lectura if str(t).strip()]
        escribir(d / "mcp-lectura.json", json.dumps(actual, indent=2))


def borrar_mcp(d: Path, nombre: str, semillas: Path | None = None) -> None:
    todos = leer_mcp(d, semillas)
    if todos.pop(nombre, None) is None:
        raise ValueError("Unknown MCP server.")
    escribir(d / "mcp.json", json.dumps({"mcpServers": todos}, indent=2), 0o600)
    actual = leer_lectura(d)
    if actual and actual.pop(nombre, None) is not None:
        escribir(d / "mcp-lectura.json", json.dumps(actual, indent=2))


def subconjunto_mcp(d: Path, semillas: Path, nombres: list[str], destino: Path) -> Path | None:
    """mcp.json con SOLO los servidores pedidos (menos procesos y menos tokens). None si no hay ninguno."""
    todos = leer_mcp(d, semillas)
    sel = {n: todos[n] for n in nombres if n in todos}
    if not sel:
        return None
    escribir(destino, json.dumps({"mcpServers": sel}), 0o600)
    return destino


# ------------------------------------------------------------------ Run now
def pedir_corrida(d: Path, clave_job: str, tarea: str | None = None, parametros: dict | None = None) -> str:
    pid = uuid.uuid4().hex[:12]
    cuerpo = {"job": clave_job}
    if tarea:
        cuerpo["task"] = tarea
    if parametros:
        cuerpo["parameters"] = {str(k): str(v) for k, v in parametros.items()}
    escribir(d / "pedidos" / f"{pid}.json", json.dumps(cuerpo))
    return pid


def pedir_sincronizacion(d: Path) -> str:
    """Pide que el agente ponga al dia el almacen de sus fuentes ahora (sin correr el job ni gastar tokens). Lo usa el Refresh de la interfaz."""
    pid = uuid.uuid4().hex[:12]
    escribir(d / "pedidos" / f"{pid}.json", json.dumps({"sync": True}))
    return pid


def pedir_mapa(d: Path, tipo: str, proyecto: str, paso: str = "", titulos: list[str] | None = None) -> str:
    """Pide que el agente dibuje el mapa del proyecto (`build`) o desmenuce uno de sus pasos (`expand`). Ver cartografo.atender."""
    from datetime import datetime, timezone
    pid = uuid.uuid4().hex[:12]
    escribir(d / "pedidos" / f"{pid}.json", json.dumps({"flow": tipo, "project": proyecto, "step": paso, "titles": [str(t)[:120] for t in titulos or []][:6],
                                                        "at": datetime.now(timezone.utc).isoformat(timespec="seconds")}))
    return pid


def pedidos(d: Path) -> list[tuple[str, dict]]:
    salida = []
    for f in sorted((d / "pedidos").glob("*.json")) if (d / "pedidos").is_dir() else []:
        try:
            datos = json.loads(f.read_text(encoding="utf-8"))
            if isinstance(datos, dict):
                salida.append((f.stem, datos))
        except (OSError, ValueError):
            continue
    return salida
