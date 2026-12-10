"""Jobs declarativos con el MISMO formato que los Databricks Asset Bundles (Azure Databricks).

Lo que se implementa es el formato (un esquema publico: https://learn.microsoft.com/azure/databricks/dev-tools/bundles/resources),
NO el codigo de la CLI de Databricks (licencia Databricks). Un archivo de bundle valido se carga tal cual y lo que
se guarda sigue siendo valido para Databricks. Lo que Databricks tiene y aqui no se ejecuta (clusters, sql_task,
dbt_task, ...) se conserva al guardar y se marca "no soportado".
"""
from __future__ import annotations

import io
import re
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import yaml

# ---------------------------------------------------------------- cron Quartz
_MESES = {m: i for i, m in enumerate("JAN FEB MAR APR MAY JUN JUL AUG SEP OCT NOV DEC".split(), 1)}
_DIAS = {d: i for i, d in enumerate("SUN MON TUE WED THU FRI SAT".split(), 1)}     # Quartz: 1 = domingo


@dataclass(frozen=True)
class Cron:
    texto: str
    segundos: frozenset
    minutos: frozenset
    horas: frozenset
    dom: frozenset | None       # None = "?" (cualquiera)
    meses: frozenset
    dow: frozenset | None
    anios: frozenset | None


def _campo(txt: str, lo: int, hi: int, nombres: dict | None = None) -> frozenset | None:
    if txt == "?":
        return None
    salida: set[int] = set()
    for parte in txt.upper().split(","):
        if re.search(r"(?<![A-Z])[LW](?![A-Z])|#", parte):
            raise ValueError(f"Unsupported cron token {parte!r} (L, W and # are not implemented)")
        base, _, paso = parte.partition("/")
        if paso and not paso.isdigit():
            raise ValueError(f"Invalid step in cron field {txt!r}")
        if base in ("*", ""):
            a, b = lo, hi
        elif "-" in base:
            x, y = base.split("-", 1)
            a, b = _num(x, nombres), _num(y, nombres)
        else:
            a = _num(base, nombres)
            b = hi if paso else a
        if not (lo <= a <= hi and lo <= b <= hi and a <= b):
            raise ValueError(f"Cron value out of range in {txt!r}")
        salida.update(range(a, b + 1, int(paso) if paso else 1))
    return frozenset(salida)


def _num(x: str, nombres: dict | None) -> int:
    if nombres and x in nombres:
        return nombres[x]
    if not x.isdigit():
        raise ValueError(f"Invalid cron value {x!r}")
    return int(x)


def parse_cron(texto: str) -> Cron:
    p = str(texto).split()
    if len(p) not in (6, 7):
        raise ValueError("A Quartz cron expression needs 6 or 7 fields (seconds minutes hours day-of-month month day-of-week [year])")
    dom, dow = _campo(p[3], 1, 31), _campo(p[5], 1, 7, _DIAS)
    if (dom is None) == (dow is None):
        raise ValueError("In a Quartz cron expression exactly one of day-of-month and day-of-week must be '?'")
    return Cron(" ".join(p), _campo(p[0], 0, 59) or frozenset({0}), _campo(p[1], 0, 59) or frozenset({0}),
                _campo(p[2], 0, 23) or frozenset({0}), dom, _campo(p[4], 1, 12, _MESES) or frozenset(range(1, 13)),
                dow, _campo(p[6], 1970, 2199) if len(p) == 7 else None)


def _dia_ok(c: Cron, d: date) -> bool:
    if d.month not in c.meses or (c.anios is not None and d.year not in c.anios):
        return False
    if c.dom is not None:
        return d.day in c.dom
    return (((d.weekday() + 1) % 7) + 1) in c.dow


def _momentos(c: Cron, d: date, tz: ZoneInfo) -> list[datetime]:
    return [datetime(d.year, d.month, d.day, h, m, tzinfo=tz) for h in sorted(c.horas) for m in sorted(c.minutos)]


def ultimo_disparo(c: Cron, tz: ZoneInfo, ahora: datetime, dias: int = 2) -> datetime | None:
    """El disparo mas reciente que ya paso (por defecto mirando hasta 2 dias atras)."""
    ahora = ahora.astimezone(tz)
    for n in range(dias + 1):
        d = ahora.date() - timedelta(days=n)
        if _dia_ok(c, d):
            ok = [m for m in _momentos(c, d, tz) if m <= ahora]
            if ok:
                return ok[-1]
    return None


def proximo_disparo(c: Cron, tz: ZoneInfo, desde: datetime, dias: int = 400) -> datetime | None:
    desde = desde.astimezone(tz)
    for n in range(dias + 1):
        d = desde.date() + timedelta(days=n)
        if _dia_ok(c, d):
            for m in _momentos(c, d, tz):
                if m > desde:
                    return m
    return None


# ---------------------------------------------------------------- modelo
ESTADOS = ("Pending", "Running", "Succeeded", "Failed", "Skipped", "Upstream failed", "Excluded", "Canceled")
RUN_IF = ("ALL_SUCCESS", "ALL_DONE", "AT_LEAST_ONE_SUCCESS", "NONE_FAILED", "AT_LEAST_ONE_FAILED", "ALL_FAILED")
SOPORTADAS = {"notebook_task": "agent", "spark_python_task": "script", "python_wheel_task": "wheel", "run_job_task": "run_job", "condition_task": "condition"}
OPERADORES = ("EQUAL_TO", "NOT_EQUAL", "GREATER_THAN", "GREATER_THAN_OR_EQUAL", "LESS_THAN", "LESS_THAN_OR_EQUAL")
PROFUNDIDAD_MAX = 3
_CLAVE = re.compile(r"[A-Za-z0-9_\-.]{1,100}")


@dataclass
class Tarea:
    key: str
    depende: list[tuple[str, str | None]] = field(default_factory=list)    # (task_key, outcome)
    run_if: str = "ALL_SUCCESS"
    tipo: str = "unsupported"          # agent | wheel | run_job | condition | unsupported
    nombre_tipo: str = ""              # p. ej. notebook_task, sql_task
    cfg: dict = field(default_factory=dict)
    timeout: int = 0
    reintentos: int = 0
    descripcion: str = ""
    desactivada: bool = False
    raw: dict = field(default_factory=dict)       # la definicion tal cual esta en el YAML (la interfaz la reusa al clonar)


@dataclass
class Job:
    clave: str
    nombre: str
    archivo: str = ""
    descripcion: str = ""
    cron: Cron | None = None
    zona: str = "UTC"
    pausado: bool = False
    max_concurrentes: int = 1
    timeout: int = 0
    parametros: dict = field(default_factory=dict)
    etiquetas: dict = field(default_factory=dict)
    tareas: list[Tarea] = field(default_factory=list)
    errores: list[str] = field(default_factory=list)
    avisos: list[str] = field(default_factory=list)

    def tarea(self, key: str) -> Tarea | None:
        return next((t for t in self.tareas if t.key == key), None)


# ---------------------------------------------------------------- lectura
_VAR = re.compile(r"\$\{([^}]+)\}")


def _subst(v, variables: dict, ids: set):
    if isinstance(v, str):
        def f(m):
            ref = m.group(1).strip()
            if ref.startswith("var.") and ref[4:] in variables:
                return str(variables[ref[4:]])
            mm = re.fullmatch(r"resources\.jobs\.([^.]+)\.id", ref)
            return mm.group(1) if mm else m.group(0)
        return _VAR.sub(f, v)
    if isinstance(v, list):
        return [_subst(x, variables, ids) for x in v]
    if isinstance(v, dict):
        return {k: _subst(x, variables, ids) for k, x in v.items()}
    return v


def _fusionar(a: dict, b: dict) -> dict:
    out = dict(a)
    for k, v in (b or {}).items():
        out[k] = _fusionar(out[k], v) if isinstance(v, dict) and isinstance(out.get(k), dict) else v
    return out


def _jobs_del_documento(doc: dict, target: str | None) -> dict:
    """{clave: spec} desde un bundle (`resources.jobs`, con `targets` opcional) o desde el JSON de la Jobs API."""
    if not isinstance(doc, dict):
        return {}
    if "resources" in doc or "targets" in doc:
        base = (doc.get("resources") or {}).get("jobs") or {}
        tg = doc.get("targets") or {}
        elegido = target if target in tg else next((k for k, v in tg.items() if isinstance(v, dict) and v.get("default")), None)
        if elegido:
            base = _fusionar(base, ((tg[elegido] or {}).get("resources") or {}).get("jobs") or {})
        return {k: v for k, v in base.items() if isinstance(v, dict)}
    if "tasks" in doc:                                         # forma de la Jobs API: un solo job
        clave = re.sub(r"[^A-Za-z0-9_\-]+", "_", str(doc.get("name", "job"))).strip("_") or "job"
        return {clave: doc}
    return {}


def _a_int(v, defecto=0) -> int:
    try:
        return int(v)
    except (TypeError, ValueError):
        return defecto


def _tarea(spec: dict, job: Job) -> Tarea | None:
    if not isinstance(spec, dict) or not isinstance(spec.get("task_key"), str) or not _CLAVE.fullmatch(spec["task_key"]):
        job.errores.append("Every task needs a task_key (letters, digits, '_', '-', '.').")
        return None
    t = Tarea(key=spec["task_key"], run_if=str(spec.get("run_if", "ALL_SUCCESS")).upper(),
              timeout=_a_int(spec.get("timeout_seconds")), reintentos=_a_int(spec.get("max_retries")),
              descripcion=str(spec.get("description", "")), desactivada=bool(spec.get("disabled", False)), raw=spec)
    if t.run_if not in RUN_IF:
        job.errores.append(f"Task '{t.key}': run_if must be one of {', '.join(RUN_IF)}.")
        t.run_if = "ALL_SUCCESS"
    for d in spec.get("depends_on") or []:
        if isinstance(d, str):                               # tolerancia: lista simple de claves
            t.depende.append((d, None))
        elif isinstance(d, dict) and isinstance(d.get("task_key"), str):
            t.depende.append((d["task_key"], None if d.get("outcome") is None else str(d["outcome"]).lower()))
        else:
            job.errores.append(f"Task '{t.key}': invalid depends_on entry.")
    tipos = [k for k in spec if k.endswith("_task")]
    if len(tipos) != 1:
        job.errores.append(f"Task '{t.key}': define exactly one task type (for example notebook_task).")
        return t
    t.nombre_tipo = tipos[0]
    t.cfg = spec[tipos[0]] if isinstance(spec[tipos[0]], dict) else {}
    t.tipo = SOPORTADAS.get(t.nombre_tipo, "unsupported")
    if t.tipo == "wheel":
        job.avisos.append(f"Task '{t.key}' uses python_wheel_task, which isn't tied to a file. Point it to a script in the workspace instead.")
    if t.tipo == "unsupported":
        job.avisos.append(f"Task '{t.key}' uses {t.nombre_tipo}, which memo-agente cannot run. It is kept and will be skipped.")
    return t


def _job(clave: str, spec: dict, archivo: str, variables: dict, ids: set) -> Job:
    spec = _subst(spec, variables, ids)
    j = Job(clave=clave, nombre=str(spec.get("name") or clave), archivo=archivo, descripcion=str(spec.get("description", "")),
            max_concurrentes=max(1, _a_int(spec.get("max_concurrent_runs"), 1)), timeout=_a_int(spec.get("timeout_seconds")))
    for p in spec.get("parameters") or []:
        if isinstance(p, dict) and "name" in p:
            j.parametros[str(p["name"])] = str(p.get("default", ""))
    if isinstance(spec.get("tags"), dict):
        j.etiquetas = {str(k): str(v) for k, v in spec["tags"].items()}
    sch = spec.get("schedule")
    if isinstance(sch, dict):
        j.zona = str(sch.get("timezone_id") or "UTC")
        j.pausado = str(sch.get("pause_status", "UNPAUSED")).upper() == "PAUSED"
        try:
            ZoneInfo(j.zona)
            if sch.get("quartz_cron_expression"):
                j.cron = parse_cron(sch["quartz_cron_expression"])
        except (ValueError, KeyError) as e:
            j.errores.append(f"schedule: {e}")
    for ts in spec.get("tasks") or []:
        t = _tarea(ts, j)
        if t:
            j.tareas.append(t)
    claves = [t.key for t in j.tareas]
    for k in {c for c in claves if claves.count(c) > 1}:
        j.errores.append(f"Duplicate task_key '{k}'.")
    for t in j.tareas:
        for dk, _ in t.depende:
            if dk not in claves:
                j.errores.append(f"Task '{t.key}' depends on '{dk}', which does not exist.")
        if t.tipo == "condition" and str(t.cfg.get("op", "")).upper() not in OPERADORES:
            j.errores.append(f"Task '{t.key}': condition_task.op must be one of {', '.join(OPERADORES)}.")
    if not j.errores:
        try:
            orden(j)
        except ValueError as e:
            j.errores.append(str(e))
    return j


def parse(texto: str, archivo: str = "", target: str | None = None) -> list[Job]:
    """Lee un archivo de bundle (o JSON de la Jobs API). Un YAML mal formado lanza ValueError con mensaje legible."""
    try:
        doc = yaml.safe_load(texto) or {}
    except yaml.YAMLError as e:
        raise ValueError(f"Invalid YAML: {e}") from None
    if not isinstance(doc, dict):
        raise ValueError("The file must be a YAML mapping (a bundle with resources.jobs).")
    variables = {k: (v.get("default", "") if isinstance(v, dict) else v) for k, v in (doc.get("variables") or {}).items()}
    specs = _jobs_del_documento(doc, target)
    return [_job(k, v, archivo, variables, set(specs)) for k, v in specs.items()]


def orden(job: Job) -> list[Tarea]:
    """Orden topologico estable (el de declaracion cuando se puede). Lanza ValueError si hay un ciclo."""
    pendientes, hechas, res = list(job.tareas), set(), []
    while pendientes:
        listas = [t for t in pendientes if all(d in hechas for d, _ in t.depende)]
        if not listas:
            raise ValueError("The tasks have a circular dependency: " + ", ".join(t.key for t in pendientes))
        t = listas[0]
        pendientes.remove(t)
        hechas.add(t.key)
        res.append(t)
    return res


def niveles(job: Job) -> dict[str, int]:
    """Columna de cada task para dibujar el grafo (0 = sin dependencias)."""
    n: dict[str, int] = {}
    for t in orden(job):
        n[t.key] = 1 + max((n[d] for d, _ in t.depende), default=-1)
    return n


# ---------------------------------------------------------------- referencias entre jobs, skills y MCP
def parametros_tarea(t: Tarea) -> dict:
    """Convencion para skills/MCP dentro del esquema de Databricks: notebook_task.base_parameters
    {skills: "a,b", mcp_servers: "gmail", max_usd: "0.5"} (Databricks las ignora)."""
    return {str(k): str(v) for k, v in (t.cfg.get("base_parameters") or {}).items()} if t.tipo == "agent" else {}


def lista(valor: str) -> list[str]:
    return [x.strip() for x in str(valor or "").split(",") if x.strip()]


def es_de_memo(j: Job) -> bool:
    """El job de Google Tasks sin cron propio sigue usando los horarios y el 'Ejecutar ahora' de Memo."""
    return j.cron is None and any(es_pipeline_google(t) for t in j.tareas)


SISTEMA = "/Workspace/memo-agente/system/"


def es_pipeline_google(t: Tarea) -> bool:
    if t.tipo == "wheel":
        return t.cfg.get("entry_point", "process_google_tasks") == "process_google_tasks"
    return t.tipo == "script" and str(t.cfg.get("python_file", "")).endswith("process_google_tasks.py")


def es_de_confianza(t: Tarea) -> bool:
    """Los scripts de /Workspace/memo-agente/system/ corren con las credenciales del worker."""
    return t.tipo == "script" and str(t.cfg.get("python_file", "")).startswith(SISTEMA)


def objetivo_run_job(t: Tarea) -> str:
    return str(t.cfg.get("job_id", ""))


def validar_todos(jobs: list[Job], skills: set[str], mcp: set[str]) -> None:
    """Revisa lo que cruza jobs: run_job_task inexistentes o ciclicos, skills y MCP desconocidos."""
    por_clave = {j.clave: j for j in jobs}
    for j in jobs:
        for t in j.tareas:
            if t.tipo == "run_job":
                dest = objetivo_run_job(t)
                if dest not in por_clave:
                    j.errores.append(f"Task '{t.key}': run_job_task points to '{dest}', which is not a job in this workspace.")
            if t.tipo == "agent":
                p = parametros_tarea(t)
                for s in lista(p.get("skills")):
                    if s not in skills:
                        j.avisos.append(f"Task '{t.key}': skill '{s}' does not exist.")
                for m in lista(p.get("mcp_servers")):
                    if m not in mcp:
                        j.avisos.append(f"Task '{t.key}': MCP server '{m}' is not configured.")
    for j in jobs:
        ruta = _ciclo(j.clave, por_clave, [])
        if ruta:
            j.errores.append("Jobs trigger each other in a loop: " + " -> ".join(ruta))
        elif _profundidad(j.clave, por_clave, 0) > PROFUNDIDAD_MAX:
            j.errores.append(f"Jobs are chained more than {PROFUNDIDAD_MAX} levels deep.")


def _hijos(clave: str, por_clave: dict) -> list[str]:
    return [objetivo_run_job(t) for t in por_clave[clave].tareas if t.tipo == "run_job" and objetivo_run_job(t) in por_clave]


def _ciclo(clave: str, por_clave: dict, pila: list[str]) -> list[str] | None:
    if clave in pila:
        return pila[pila.index(clave):] + [clave]
    for h in _hijos(clave, por_clave):
        r = _ciclo(h, por_clave, pila + [clave])
        if r:
            return r
    return None


def _profundidad(clave: str, por_clave: dict, n: int) -> int:
    return max([n] + [_profundidad(h, por_clave, n + 1) for h in _hijos(clave, por_clave)])


# ---------------------------------------------------------------- edicion que conserva comentarios y campos desconocidos
def _ruamel():
    from ruamel.yaml import YAML
    y = YAML()
    y.preserve_quotes = True
    y.indent(mapping=2, sequence=4, offset=2)
    y.width = 120
    return y


def _volcar(y, doc) -> str:
    buf = io.StringIO()
    y.dump(doc, buf)
    return buf.getvalue()


def _nodo_job(doc, clave: str):
    jobs = ((doc.get("resources") or {}).get("jobs")) if isinstance(doc, dict) else None
    if isinstance(jobs, dict) and clave in jobs:
        return jobs[clave]
    if isinstance(doc, dict) and "tasks" in doc and "resources" not in doc:
        return doc
    raise ValueError(f"Job '{clave}' not found in this file.")


def editar(texto: str, clave: str, fn) -> str:
    """Aplica `fn(nodo_job)` sobre el job `clave` del texto YAML y devuelve el texto nuevo sin perder comentarios."""
    y = _ruamel()
    doc = y.load(texto)
    fn(_nodo_job(doc, clave))
    return _volcar(y, doc)


def _mezclar(destino, cambios: dict) -> None:
    """Fusiona `cambios` en `destino` sin tocar lo demas. Un valor None borra la clave (asi no se pierde nada
    de lo que Databricks admite y esta interfaz no conoce: libraries, email_notifications...)."""
    for k, v in cambios.items():
        if v is None:
            destino.pop(k, None)
        elif isinstance(v, dict) and isinstance(destino.get(k), dict):
            _mezclar(destino[k], v)
        else:
            destino[k] = v


def _limpiar(d):
    if isinstance(d, dict):
        return {k: _limpiar(v) for k, v in d.items() if v is not None}
    return d


def poner_tarea(texto: str, clave: str, tarea: dict) -> str:
    def f(job):
        tareas = job.setdefault("tasks", [])
        for t in tareas:
            if t.get("task_key") == tarea["task_key"]:
                _mezclar(t, tarea)
                return
        tareas.append(_limpiar(tarea))
    return editar(texto, clave, f)


def quitar_tarea(texto: str, clave: str, key: str) -> str:
    def f(job):
        antes = len(job.get("tasks") or [])
        job["tasks"] = [t for t in job.get("tasks") or [] if t.get("task_key") != key]
        if len(job["tasks"]) == antes:
            raise ValueError(f"Task '{key}' not found.")
        for t in job["tasks"]:                                 # nadie debe depender de la que se va
            if t.get("depends_on"):
                t["depends_on"] = [d for d in t["depends_on"] if (d.get("task_key") if isinstance(d, dict) else d) != key]
                if not t["depends_on"]:
                    del t["depends_on"]
    return editar(texto, clave, f)


def poner_pausa(texto: str, clave: str, pausado: bool) -> str:
    def f(job):
        sch = job.get("schedule")
        if sch is None:
            raise ValueError("This job has no schedule to pause. Add a schedule first.")
        sch["pause_status"] = "PAUSED" if pausado else "UNPAUSED"
    return editar(texto, clave, f)


def poner_campo(texto: str, clave: str, campo: str, valor) -> str:
    """Pone (o quita, si `valor` es None) un campo del job; no toca nada mas del archivo."""
    def f(job):
        if valor is None:
            job.pop(campo, None)
        else:
            job[campo] = valor
    return editar(texto, clave, f)


def poner_schedule(texto: str, clave: str, cron: str, zona: str, pausado: bool) -> str:
    """Escribe `schedule` en el formato de Databricks; un cron vacio lo quita."""
    if cron.strip():
        parse_cron(cron)
        ZoneInfo(zona)
    def f(job):
        if not cron.strip():
            job.pop("schedule", None)
            return
        sch = job.setdefault("schedule", {})
        sch["quartz_cron_expression"] = cron.strip()
        sch["timezone_id"] = zona
        sch["pause_status"] = "PAUSED" if pausado else "UNPAUSED"
    return editar(texto, clave, f)


def poner_parametros(texto: str, clave: str, params: dict) -> str:
    """`parameters: [{name, default}]` como en la Jobs API."""
    for k in params:
        if not re.fullmatch(r"[A-Za-z0-9_\-.]{1,60}", str(k)):
            raise ValueError("Parameter names may only use letters, digits, '_', '-' and '.'.")
    def f(job):
        if not params:
            job.pop("parameters", None)
        else:
            job["parameters"] = [{"name": str(k), "default": str(v)} for k, v in params.items()]
    return editar(texto, clave, f)


def poner_etiquetas(texto: str, clave: str, tags: dict) -> str:
    return poner_campo(texto, clave, "tags", {str(k): str(v) for k, v in tags.items()} or None)


def clonar(texto: str, clave: str, nueva: str, nombre: str) -> str:
    """Un archivo nuevo con SOLO ese job, bajo la clave `nueva` (conserva comentarios y claves desconocidas)."""
    import copy
    from ruamel.yaml.comments import CommentedMap
    y = _ruamel()
    nodo = copy.deepcopy(_nodo_job(y.load(texto), clave))
    nodo["name"] = nombre
    if isinstance(nodo.get("schedule"), dict):
        nodo["schedule"]["pause_status"] = "PAUSED"                      # una copia no debe empezar a correr sola
    doc = CommentedMap()
    doc["resources"] = CommentedMap()
    doc["resources"]["jobs"] = CommentedMap()
    doc["resources"]["jobs"][nueva] = nodo
    return _volcar(y, doc)


def plantilla(clave: str, nombre: str) -> str:
    return (f"resources:\n  jobs:\n    {clave}:\n      name: {nombre}\n      description: \"\"\n      max_concurrent_runs: 1\n"
            f"      tasks:\n        - task_key: main\n          notebook_task:\n            notebook_path: /Workspace/memo-agente/{clave}/main.md\n            source: WORKSPACE\n")
