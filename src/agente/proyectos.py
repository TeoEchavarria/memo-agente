"""Proyectos (repos de GitHub) y tallaje: a que proyecto apunta una tarea y cuanto proceso merece.

Las tareas de la lista CLAUDE pueden llevar `[proyecto] #m titulo`. Los proyectos viven en `/ajustes/proyectos.json`
(editable desde la interfaz) o, de semilla, en `config/proyectos.yml`. Las tallas, en `config/tallas.yml`."""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, replace
from pathlib import Path

RAIZ_CONFIG = Path(__file__).resolve().parents[2] / "config"
ORDEN = ("xs", "s", "m", "l")
ID = re.compile(r"[a-z][a-z0-9_-]{0,40}")
REPO = re.compile(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+")
ALIAS = re.compile(r"[a-z][a-z0-9_-]{0,30}")
_RAMA = re.compile(r"[A-Za-z0-9._/-]{1,100}")
MAX_REPOS = 8
MAX_EQUIPOS = 10
MAX_RAMAS = 6
AUTORIZACIONES = ("ninguna", "persona")
_ETIQUETA = re.compile(r"^\s*\[([A-Za-z0-9_-]{1,41})\]\s*")
_ETIQUETA_REPO = re.compile(r"^\s*\[([A-Za-z0-9_./-]{1,80})\]\s*")       # segundos corchetes: el repo dentro del proyecto
_TALLA = re.compile(r"(?:^|\s)#(xs|s|m|l)\b", re.I)
TALLA_DEFECTO = "xs"      # sin proyecto ni talla se conserva el comportamiento de siempre (una pasada directa)


@dataclass(frozen=True)
class Repo:
    alias: str                          # nombre corto dentro del proyecto: `[proyecto][alias]`
    repo: str                           # owner/name en GitHub
    rama_base: str = "main"
    validar: tuple[str, ...] = ()       # comandos deterministas de ESTE repo


@dataclass(frozen=True)
class Rama:
    """Un eslabon de la cadena de ramas (D2): un ambiente con sus reglas. Sin `ambiente`, la primera es dev y la ultima prod."""
    nombre: str
    ambiente: str = ""                  # dev, pruebas, prod u otro nombre
    auto_merge: bool = False            # el PR del agente (o la promocion hacia aqui) puede fusionarse solo
    auto_validate: bool = False         # solo se fusiona si pasaron las comprobaciones (`validar`)
    autorizacion: str = "ninguna"       # ninguna | persona


@dataclass(frozen=True)
class Proyecto:
    """Un proyecto agrupa uno o mas repos. `repo`, `rama_base` y `validar` son los del repo principal (el primero, por defecto);
    `otros` son los demas. `vista(repo)` da el proyecto reducido a un solo repo, que es lo que usan `repos`, `validacion` y `entrega`."""
    id: str
    repo: str
    rama_base: str = "main"
    talla: str = "xs"
    talla_minima: str = "xs"
    ambientes: tuple[str, ...] = ()
    max_agentes: int = 1
    memoria: bool = False
    validar: tuple[str, ...] = ()       # comandos deterministas (tests, linter) que corren en el worktree antes de entregar
    alias: str = ""                     # alias del repo principal (por defecto, el id del proyecto)
    otros: tuple[Repo, ...] = ()
    carpeta: str = ""                   # carpeta del clon en /work/repos (vacia = el id; los repos no principales: `<id>--<alias>`)
    equipos: tuple[str, ...] = ()       # ids de `/ajustes/equipos.json`; vacio = proyecto personal
    ramas: tuple[Rama, ...] = ()        # cadena de ambientes; vacia = solo `rama_base` como dev

    @property
    def cadena(self) -> tuple[Rama, ...]:
        return self.ramas or (Rama(self.rama_base, "dev"),)

    @property
    def auto_validate(self) -> bool:
        """El `auto_validate` del proyecto es el de la primera rama."""
        return self.cadena[0].auto_validate

    @property
    def alias_principal(self) -> str:
        return self.alias or self.id

    @property
    def repos(self) -> tuple[Repo, ...]:
        return (Repo(self.alias_principal, self.repo, self.rama_base, self.validar), *self.otros)

    def repo_por(self, nombre: str) -> Repo | None:
        """Busca por alias, por `owner/name` o por el nombre del repo (`fime-backend`)."""
        n = nombre.strip().lower()
        return next((r for r in self.repos if n in (r.alias.lower(), r.repo.lower(), r.repo.split("/")[-1].lower())), None)

    def vista(self, r: Repo) -> "Proyecto":
        principal = r.alias == self.alias_principal
        return replace(self, repo=r.repo, rama_base=r.rama_base, validar=r.validar, alias=r.alias, otros=(),
                       carpeta=self.id if principal else f"{self.id}--{r.alias}")


@dataclass(frozen=True)
class Talla:
    clave: str
    descripcion: str = ""
    valorar: bool = False
    agentes: int = 1
    revisor: bool = False
    usd_max: float = 0.5
    segundos: int = 900


@dataclass(frozen=True)
class Solicitud:
    titulo: str                   # titulo limpio, sin la etiqueta ni la talla
    proyecto: Proyecto | None
    talla: str
    origen_talla: str             # tarea | proyecto | defecto | minimo
    error: str = ""               # etiqueta de proyecto o de repo desconocida, etc.
    vista: Proyecto | None = None  # el proyecto reducido al repo elegido (el segundo corchete o el principal)
    repo_explicito: bool = False  # el segundo corchete lo pidio la tarea


def _mayor(a: str, b: str) -> str:
    return a if ORDEN.index(a) >= ORDEN.index(b) else b


def _talla_valida(v, defecto: str) -> str:
    v = str(v or "").lower()
    return v if v in ORDEN else defecto


def cargar_tallas(config_dir: Path) -> dict[str, Talla]:
    import yaml
    p = config_dir / "tallas.yml"
    datos = (yaml.safe_load(p.read_text(encoding="utf-8")) or {}).get("tallas", {}) if p.is_file() else {}
    out = {}
    for k in ORDEN:
        d = datos.get(k, {})
        out[k] = Talla(clave=k, descripcion=str(d.get("descripcion", "")), valorar=bool(d.get("valorar", k != "xs")),
                       agentes=max(1, min(8, int(d.get("agentes", 1)))), revisor=bool(d.get("revisor", k in ("m", "l"))),
                       usd_max=float(d.get("usd_max", 0.5)), segundos=int(d.get("segundos", 900)))
    return out


def _repo_de(d: dict, alias: str) -> Repo | None:
    repo = str(d.get("repo", ""))
    alias = str(d.get("alias") or alias).lower()
    if not REPO.fullmatch(repo) or not ALIAS.fullmatch(alias):
        return None
    return Repo(alias, repo, str(d.get("rama_base") or "main"), tuple(str(c) for c in d.get("validar", ()) if str(c).strip())[:10])


def _alias_por_defecto(repo: str, pid: str) -> str:
    """`fime-backend` dentro del proyecto `fime` -> `backend`; `fime` -> `fime`."""
    nombre = repo.split("/")[-1].lower()
    resto = nombre[len(pid) + 1:] if nombre.startswith(pid + "-") else nombre
    a = re.sub(r"[^a-z0-9_-]+", "-", resto).strip("-")
    return a if ALIAS.fullmatch(a or "x") and a else "repo"


def _proyecto(d: dict) -> Proyecto | None:
    pid = str(d.get("id", ""))
    if not ID.fullmatch(pid):
        return None
    lista = d.get("repos")
    if isinstance(lista, list) and lista:                    # formato nuevo: el primero es el principal
        rs = [_repo_de(x, pid if i == 0 else _alias_por_defecto(str(x.get("repo", "")), pid)) for i, x in enumerate(lista[:MAX_REPOS]) if isinstance(x, dict)]
        if not rs or rs[0] is None or len({r.alias for r in rs if r}) != len([r for r in rs if r]):
            return None
        rs = [r for r in rs if r]
    else:                                                    # formato anterior: un solo repo plano
        r0 = _repo_de(d, pid)
        if r0 is None:
            return None
        rs = [r0]
    p0 = rs[0]
    return Proyecto(id=pid, repo=p0.repo, rama_base=p0.rama_base, talla=_talla_valida(d.get("talla"), "xs"),
                    talla_minima=_talla_valida(d.get("talla_minima"), "xs"), ambientes=tuple(str(a) for a in d.get("ambientes", ())),
                    max_agentes=max(1, min(8, int(d.get("max_agentes", 1)))), memoria=bool(d.get("memoria", False)),
                    validar=p0.validar, alias=p0.alias if p0.alias != pid else "", otros=tuple(rs[1:]),
                    equipos=_equipos_de(d.get("equipos")), ramas=_ramas_de(d.get("ramas"), d.get("auto_validate")))


def _rama_de(x, i: int, n: int) -> Rama | None:
    """Carga tolerante. Sin `ambiente`: la primera es dev y la ultima prod. Prod (o la ultima) exige siempre a una persona."""
    d = {"nombre": x} if isinstance(x, str) else x if isinstance(x, dict) else None
    if d is None:
        return None
    nombre = str(d.get("nombre") or d.get("rama") or "").strip()
    if not nombre or not _RAMA.fullmatch(nombre):
        return None
    amb = str(d.get("ambiente") or "").strip().lower() or ("dev" if i == 0 else "prod" if i == n - 1 else nombre.lower())
    aut = str(d.get("autorizacion") or "ninguna").lower()
    if (n > 1 and i == n - 1) or amb == "prod" or aut not in AUTORIZACIONES:
        aut = "persona"
    return Rama(nombre, amb, bool(d.get("auto_merge", False)), bool(d.get("auto_validate", False)), aut)


def _ramas_de(v, legado_av) -> tuple[Rama, ...]:
    if not isinstance(v, list) or not v:
        return ()
    v = v[:MAX_RAMAS]
    rs = [r for r in (_rama_de(x, i, len(v)) for i, x in enumerate(v)) if r]
    if not rs or len({r.nombre for r in rs}) != len(rs):
        return ()
    if legado_av is not None and not (isinstance(v[0], dict) and "auto_validate" in v[0]):
        rs[0] = replace(rs[0], auto_validate=bool(legado_av))     # el `auto_validate` global anterior -> el de la primera rama
    return tuple(rs)


def _equipos_de(v) -> tuple[str, ...]:
    """Carga tolerante: ids validos, sin repetidos, hasta MAX_EQUIPOS. La existencia la comprueba `ajustes`."""
    if not isinstance(v, list):
        return ()
    out: list[str] = []
    for x in v:
        x = str(x).strip()
        if ID.fullmatch(x) and x not in out:
            out.append(x)
    return tuple(out[:MAX_EQUIPOS])


def cargar_proyectos(config_dir: Path, ajustes_dir: Path) -> dict[str, Proyecto]:
    """Lo editado en la interfaz (`/ajustes/proyectos.json`) manda sobre la semilla `config/proyectos.yml`."""
    lista: list = []
    j = ajustes_dir / "proyectos.json"
    y = config_dir / "proyectos.yml"
    try:
        if j.is_file():
            lista = json.loads(j.read_text(encoding="utf-8")).get("proyectos", [])
        elif y.is_file():
            import yaml
            lista = (yaml.safe_load(y.read_text(encoding="utf-8")) or {}).get("proyectos", [])
    except (OSError, ValueError):
        lista = []
    out = {}
    for d in lista if isinstance(lista, list) else []:
        p = _proyecto(d) if isinstance(d, dict) else None
        if p:
            out[p.id] = p
    return out


def resolver(titulo: str, proyectos: dict[str, Proyecto]) -> Solicitud:
    """`[proyecto] #talla titulo` -> proyecto, talla efectiva y titulo limpio. La talla nunca baja del minimo del proyecto."""
    resto, proyecto, error, elegido, explicito = titulo, None, "", None, False
    m = _ETIQUETA.match(resto)
    if m:
        pid = m.group(1).lower()
        resto = resto[m.end():]
        proyecto = proyectos.get(pid)
        m2 = _ETIQUETA_REPO.match(resto)
        nombre = ""
        if m2:
            nombre, resto = m2.group(1), resto[m2.end():]
        if proyecto is None:
            error = f"proyecto desconocido: {pid}"
        elif nombre:
            explicito = True
            elegido = proyecto.repo_por(nombre)
            if elegido is None:
                error = f"repo desconocido: {nombre} (validos: {', '.join(r.alias for r in proyecto.repos)})"
    t = _TALLA.search(resto)
    pedida = t.group(1).lower() if t else None
    if t:
        resto = (resto[:t.start()] + " " + resto[t.end():]).strip()
    resto = " ".join(resto.split())
    if pedida:
        talla, origen = pedida, "tarea"
    elif proyecto:
        talla, origen = proyecto.talla, "proyecto"
    else:
        talla, origen = TALLA_DEFECTO, "defecto"
    if proyecto and ORDEN.index(talla) < ORDEN.index(proyecto.talla_minima):
        talla, origen = _mayor(talla, proyecto.talla_minima), "minimo"
    vista = proyecto.vista(elegido or proyecto.repos[0]) if proyecto and not error else None
    return Solicitud(titulo=resto or titulo, proyecto=proyecto, talla=talla, origen_talla=origen, error=error, vista=vista,
                     repo_explicito=explicito)


def subir_talla(actual: str, razon_riesgo: bool = False) -> str:
    """Escalado: una talla mas (tope `l`)."""
    return ORDEN[min(len(ORDEN) - 1, ORDEN.index(actual) + 1)]


# ------------------------------------------------------------------ edicion (la usa `ajustes`)
def _a_dict(p: Proyecto) -> dict:
    """`repos` es el formato canonico; `repo`/`rama_base`/`validar` (los del principal) se repiten por compatibilidad."""
    return {"id": p.id, "repo": p.repo, "rama_base": p.rama_base, "talla": p.talla, "talla_minima": p.talla_minima,
            "ambientes": list(p.ambientes), "max_agentes": p.max_agentes, "memoria": p.memoria, "validar": list(p.validar),
            "equipos": list(p.equipos), "auto_validate": p.auto_validate,
            "ramas": [{"nombre": r.nombre, "ambiente": r.ambiente, "auto_merge": r.auto_merge, "auto_validate": r.auto_validate,
                       "autorizacion": r.autorizacion} for r in p.ramas],
            "repos": [{"alias": r.alias, "repo": r.repo, "rama_base": r.rama_base, "validar": list(r.validar)} for r in p.repos]}


def _validar_repo(x, alias: str) -> Repo:
    if not isinstance(x, dict):
        raise ValueError("Invalid repository entry.")
    repo = str(x.get("repo", "")).strip()
    if not REPO.fullmatch(repo):
        raise ValueError("The repository must look like owner/name.")
    al = str(x.get("alias") or alias).strip().lower()
    if not ALIAS.fullmatch(al):
        raise ValueError("The repository alias must be lowercase letters, digits, - or _, starting with a letter.")
    rama = str(x.get("rama_base") or "main").strip()
    if not _RAMA.fullmatch(rama) or ".." in rama or rama.startswith(("-", "/")):
        raise ValueError("Invalid base branch.")
    cmds = x.get("validar") or []
    if not isinstance(cmds, list) or len(cmds) > 10 or not all(isinstance(c, str) and 0 < len(c.strip()) <= 300 and "\n" not in c for c in cmds):
        raise ValueError("Validation commands must be a list of up to 10 one-line commands.")
    return Repo(al, repo, rama, tuple(c.strip() for c in cmds))


def validar_ramas(crudo) -> tuple[Rama, ...]:
    """Valida la cadena que manda la interfaz: max. 6, nombres unicos, `prod` solo la ultima, `pruebas` entre dev y prod."""
    if crudo in (None, []):
        return ()
    if not isinstance(crudo, list):
        raise ValueError("Branches must be a list.")
    if len(crudo) > MAX_RAMAS:
        raise ValueError(f"A project can have up to {MAX_RAMAS} branches.")
    rs: list[Rama] = []
    for i, x in enumerate(crudo):
        if not isinstance(x, dict):
            raise ValueError("Invalid branch entry.")
        nombre = str(x.get("nombre") or "").strip()
        if not nombre or not _RAMA.fullmatch(nombre) or ".." in nombre or nombre.startswith(("-", "/")):
            raise ValueError("Invalid branch name.")
        amb = str(x.get("ambiente") or "").strip().lower()
        if amb and not ALIAS.fullmatch(amb):
            raise ValueError("Environments must be short lowercase names.")
        aut = str(x.get("autorizacion") or "ninguna").lower()
        if aut not in AUTORIZACIONES:
            raise ValueError("Authorization must be 'ninguna' or 'persona'.")
        rs.append(_rama_de({**x, "nombre": nombre, "ambiente": amb, "autorizacion": aut}, i, len(crudo)))
    if len({r.nombre for r in rs}) != len(rs):
        raise ValueError("Each branch needs a different name.")
    ambs = [r.ambiente for r in rs]
    if "prod" in ambs[:-1]:
        raise ValueError("Only the last branch can be prod.")
    if "pruebas" in ambs and (ambs[0] == "pruebas" or ambs[-1] == "pruebas"):
        raise ValueError("The pruebas environment must sit between dev and prod.")
    return tuple(rs)


# ------------------------------------------------------------------ reglas por ambiente (D2)
def siguiente(p: Proyecto, nombre: str) -> Rama | None:
    c = p.cadena
    i = next((k for k, r in enumerate(c) if r.nombre == nombre), None)
    return c[i + 1] if i is not None and i + 1 < len(c) else None


def _pide_persona(p: Proyecto, r: Rama) -> bool:
    """La ultima rama de una cadena (prod) o la marcada `persona` nunca se fusiona sola, haya lo que haya en los ajustes."""
    return r.autorizacion == "persona" or r.ambiente == "prod" or (len(p.cadena) > 1 and r is p.cadena[-1])


def merge_automatico(p: Proyecto, checks_ok: bool) -> tuple[bool, str]:
    """Si el PR del agente hacia la primera rama puede fusionarse solo, y por que."""
    r = p.cadena[0]
    if not p.ramas:
        return False, "no branch chain configured"
    if _pide_persona(p, r):
        return False, f"{r.nombre} ({r.ambiente}) waits for a person's authorization"
    if not r.auto_merge:
        return False, f"auto-merge is off for {r.nombre}"
    if r.auto_validate and not checks_ok:
        return False, f"checks did not pass, {r.nombre} requires them"
    return True, f"auto-merge into {r.nombre} ({r.ambiente})"


def puede_promover(p: Proyecto, desde: str, checks_ok: bool | None = None, autorizado: bool = False) -> tuple[bool, str]:
    """Regla para promover `desde` -> la rama siguiente. `checks_ok` es el resultado de `validar` (None = no se corrio).
    Un ambiente `pruebas` exige que pasen; la ultima rama (prod) exige `autorizado` (una persona)."""
    origen = next((r for r in p.cadena if r.nombre == desde), None)
    destino = siguiente(p, desde)
    if origen is None or destino is None:
        return False, f"{desde} has no next branch to promote to"
    if _pide_persona(p, destino) and not autorizado:
        return False, f"{destino.nombre} ({destino.ambiente}) waits for a person's authorization"
    if (origen.ambiente == "pruebas" or destino.auto_validate) and not checks_ok:
        return False, f"checks {'failed' if checks_ok is False else 'did not run'} on {origen.nombre}"
    if not autorizado and not destino.auto_merge:
        return False, f"auto-merge is off for {destino.nombre}"
    return True, f"promote {origen.nombre} -> {destino.nombre}"


def validar(pid: str, cuerpo: dict) -> Proyecto:
    """Valida lo que manda la interfaz. Lanza ValueError con un mensaje legible. Acepta `repos: [...]` o el formato plano anterior."""
    if not isinstance(cuerpo, dict):
        raise ValueError("Invalid request body.")
    if not ID.fullmatch(pid):
        raise ValueError("The id must be lowercase letters, digits, - or _, starting with a letter.")
    crudo = cuerpo.get("repos")
    if isinstance(crudo, list) and crudo:
        if len(crudo) > MAX_REPOS:
            raise ValueError(f"A project can have up to {MAX_REPOS} repositories.")
        rs = [_validar_repo(x, pid if i == 0 else _alias_por_defecto(str(x.get("repo", "")) if isinstance(x, dict) else "", pid)) for i, x in enumerate(crudo)]
    else:
        rs = [_validar_repo(cuerpo, pid)]
    if len({r.alias for r in rs}) != len(rs):
        raise ValueError("Each repository needs a different alias.")
    for k in ("talla", "talla_minima"):
        if str(cuerpo.get(k) or "xs").lower() not in ORDEN:
            raise ValueError("Size must be one of xs, s, m, l.")
    amb = cuerpo.get("ambientes") or []
    if not isinstance(amb, list) or len(amb) > 10 or not all(isinstance(a, str) and re.fullmatch(r"[a-z][a-z0-9_-]{0,30}", a) for a in amb):
        raise ValueError("Environments must be short lowercase names.")
    try:
        n = int(cuerpo.get("max_agentes") or 1)
    except (TypeError, ValueError):
        raise ValueError("Max agents must be a number from 1 to 8.") from None
    if not 1 <= n <= 8:
        raise ValueError("Max agents must be a number from 1 to 8.")
    eqs = cuerpo.get("equipos") or []
    if (not isinstance(eqs, list) or len(eqs) > MAX_EQUIPOS or not all(isinstance(e, str) and ID.fullmatch(e) for e in eqs)
            or len(set(eqs)) != len(eqs)):
        raise ValueError(f"Teams must be a list of up to {MAX_EQUIPOS} different team ids.")
    ramas = validar_ramas(cuerpo.get("ramas"))
    if ramas and "auto_validate" in cuerpo and "auto_validate" not in cuerpo["ramas"][0]:
        ramas = (replace(ramas[0], auto_validate=bool(cuerpo["auto_validate"])), *ramas[1:])
    talla = str(cuerpo.get("talla") or "xs").lower()
    minima = str(cuerpo.get("talla_minima") or "xs").lower()
    p0 = rs[0]
    return Proyecto(id=pid, repo=p0.repo, rama_base=p0.rama_base, talla=_mayor(talla, minima), talla_minima=minima,
                    ambientes=tuple(amb), max_agentes=n, memoria=bool(cuerpo.get("memoria", False)), validar=p0.validar,
                    alias=p0.alias if p0.alias != pid else "", otros=tuple(rs[1:]), equipos=tuple(eqs), ramas=ramas)


def _guardar_todos(ajustes_dir: Path, ps: dict[str, Proyecto]) -> None:
    import os
    ajustes_dir.mkdir(parents=True, exist_ok=True)
    ruta = ajustes_dir / "proyectos.json"
    tmp = ruta.with_name("proyectos.json.tmp")
    tmp.write_text(json.dumps({"proyectos": [_a_dict(p) for p in ps.values()]}), encoding="utf-8")
    os.replace(tmp, ruta)


def guardar(config_dir: Path, ajustes_dir: Path, pid: str, cuerpo: dict) -> Proyecto:
    p = validar(pid, cuerpo)
    ps = cargar_proyectos(config_dir, ajustes_dir)
    if isinstance(cuerpo, dict) and "ramas" not in cuerpo and pid in ps:     # la interfaz aun no manda la cadena: se conserva
        p = replace(p, ramas=ps[pid].ramas)
    ps[pid] = p
    _guardar_todos(ajustes_dir, ps)
    return p


def borrar(config_dir: Path, ajustes_dir: Path, pid: str) -> None:
    ps = cargar_proyectos(config_dir, ajustes_dir)
    if ps.pop(pid, None) is None:
        raise KeyError(pid)
    _guardar_todos(ajustes_dir, ps)
