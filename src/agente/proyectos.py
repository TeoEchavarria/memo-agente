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
AUTORIZACIONES = ("ninguna", "persona")
_ETIQUETA = re.compile(r"^\s*\[([A-Za-z0-9_-]{1,41})\]\s*")
_ETIQUETA_REPO = re.compile(r"^\s*\[([A-Za-z0-9_./-]{1,80})\]\s*")       # segundos corchetes: el repo dentro del proyecto
_TALLA = re.compile(r"(?:^|\s)#(xs|s|m|l)\b", re.I)
TALLA_DEFECTO = "xs"      # sin proyecto ni talla se conserva el comportamiento de siempre (una pasada directa)


MAX_RAMAS = 6
RUTA_YAML = ".memo-agente.yml"


@dataclass(frozen=True)
class Rama:
    """Un ambiente del repo. El orden de la cadena es el camino del cambio: la primera recibe el trabajo del agente y cada una promueve a la siguiente.
    `auto_merge`: lo que llega a ESTA rama entra sin preguntarte (en la primera, tras validar el hilo; en las demas, la promocion desde la anterior)."""
    nombre: str
    auto_merge: bool = False
    ambiente: str = ""                  # dev, pruebas, prod u otro nombre (lo pone `.memo-agente.yml`; vacio = sin nombre)
    auto_validate: bool = False
    autorizacion: str = "ninguna"       # ninguna | persona (la ultima rama siempre pide persona)
    validar: tuple[str, ...] = ()       # comandos extra para ENTRAR a este ambiente (hoy solo se usan en el primero)
    pipelines: tuple = ()               # workflows de GitHub Actions: {workflow, al: promover|merge, requerido, inputs, ref}


def _cadena(x: dict, auto_primera: bool = False) -> tuple[Rama, ...]:
    """Las ramas de un repo: `ramas: [{rama, auto_merge}]` o, en el formato anterior, `rama_base` (+ `rama_prod`) con el auto_merge del proyecto en la primera."""
    crudo = x.get("ramas")
    if isinstance(crudo, list) and crudo:                    # sin `ambiente`: la primera es dev y la ultima prod; la ultima (o prod) siempre pide a una persona
        return tuple(r for r in (_rama_de(r, i, len(crudo)) for i, r in enumerate(crudo)) if r)
    base = str(x.get("rama_base") or "main").strip()
    prod = str(x.get("rama_prod") or "").strip()
    return (Rama(base, auto_primera, "dev"), *((Rama(prod, False, "prod", autorizacion="persona"),) if prod else ()))


def _con_cadena(ramas: tuple[Rama, ...]) -> dict:
    return {"rama_base": ramas[0].nombre, "rama_prod": ramas[-1].nombre if len(ramas) > 1 else ""}


@dataclass(frozen=True)
class Repo:
    alias: str                          # nombre corto dentro del proyecto: `[proyecto][alias]`
    repo: str                           # owner/name en GitHub
    rama_base: str = "main"
    validar: tuple[str, ...] = ()       # comandos deterministas de ESTE repo
    rama_prod: str = ""                 # la ULTIMA rama de la cadena (produccion) si hay mas de una; vacia si el repo tiene un solo ambiente
    ramas: tuple[Rama, ...] = ()        # la cadena completa y su auto_merge por rama (siempre llena tras cargar/validar)

    @property
    def cadena(self) -> tuple[Rama, ...]:
        return self.ramas or (Rama(self.rama_base), *((Rama(self.rama_prod),) if self.rama_prod else ()))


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
    auto_merge: bool = False            # al validar el hilo, el PR se mergea solo (squash). Sin esto, mergear es un paso manual desde la interfaz
    auto_validate: bool = False         # el PR que entrega el agente se da por validado sin esperarte (si pasaron las comprobaciones, que es lo que permite abrir el PR)
    validar: tuple[str, ...] = ()       # comandos deterministas (tests, linter) que corren en el worktree antes de entregar
    rama_prod: str = ""                 # ultima rama de la cadena del repo principal (ver Repo.rama_prod)
    ramas: tuple[Rama, ...] = ()        # cadena de ramas del repo principal
    alias: str = ""                     # alias del repo principal (por defecto, el id del proyecto)
    otros: tuple[Repo, ...] = ()
    carpeta: str = ""                   # carpeta del clon en /work/repos (vacia = el id; los repos no principales: `<id>--<alias>`)
    equipos: tuple[str, ...] = ()       # ids de `/ajustes/equipos.json`; vacio = proyecto personal
    config_repo: str = ""               # alias del repo que trae el `.memo-agente.yml` (vacio = no se usa ese archivo)
    config_path: str = ""               # ruta del archivo dentro de ese repo (por defecto `.memo-agente.yml`)
    origen: tuple[str, ...] = ()        # campos que hoy manda el YAML (la interfaz los muestra bloqueados)
    max_lineas: int = 0                 # umbral del tamano del diff (0 = el de siempre); lo fija `validaciones.max_lineas` del YAML
    prohibidos_extra: tuple[str, ...] = ()   # patrones de archivo prohibidos que se SUMAN a los de siempre

    @property
    def cadena(self) -> tuple[Rama, ...]:
        """La cadena de ambientes del repo principal (sin `ramas`: `rama_base` y, si hay, `rama_prod`)."""
        return self.ramas or (Rama(self.rama_base), *((Rama(self.rama_prod),) if self.rama_prod else ()))

    @property
    def alias_principal(self) -> str:
        return self.alias or self.id

    @property
    def repos(self) -> tuple[Repo, ...]:
        return (Repo(self.alias_principal, self.repo, self.rama_base, self.validar, self.rama_prod, self.ramas), *self.otros)

    def repo_por(self, nombre: str) -> Repo | None:
        """Busca por alias, por `owner/name` o por el nombre del repo (`fime-backend`)."""
        n = nombre.strip().lower()
        return next((r for r in self.repos if n in (r.alias.lower(), r.repo.lower(), r.repo.split("/")[-1].lower())), None)

    def vista(self, r: Repo) -> "Proyecto":
        principal = r.alias == self.alias_principal
        return replace(self, repo=r.repo, rama_base=r.rama_base, validar=r.validar, rama_prod=r.rama_prod, ramas=r.ramas, auto_merge=r.cadena[0].auto_merge, alias=r.alias, otros=(),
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


def _repo_de(d: dict, alias: str, auto_primera: bool = False) -> Repo | None:
    repo = str(d.get("repo", ""))
    alias = str(d.get("alias") or alias).lower()
    if not REPO.fullmatch(repo) or not ALIAS.fullmatch(alias):
        return None
    ramas = tuple(r for r in _cadena(d, auto_primera) if _RAMA.fullmatch(r.nombre))[:MAX_RAMAS] or (Rama("main"),)
    return Repo(alias, repo, ramas[0].nombre, tuple(str(c) for c in d.get("validar", ()) if str(c).strip())[:10], _con_cadena(ramas)["rama_prod"], ramas)


def _alias_por_defecto(repo: str, pid: str) -> str:
    """`fime-backend` dentro del proyecto `fime` -> `backend`; `fime` -> `fime`."""
    nombre = repo.split("/")[-1].lower()
    resto = nombre[len(pid) + 1:] if nombre.startswith(pid + "-") else nombre
    a = re.sub(r"[^a-z0-9_-]+", "-", resto).strip("-")
    return a if ALIAS.fullmatch(a or "x") and a else "repo"


def _con_ramas_de_proyecto(d: dict) -> dict:
    """Formato D2: `ramas` en el proyecto = la cadena de su repo principal (y el `auto_validate` global anterior pasa a la primera rama). Si el repo principal no trae
    la suya, la hereda."""
    crudo = d.get("ramas")
    if not (isinstance(crudo, list) and crudo):
        return d
    if "auto_validate" in d:
        a = crudo[0] if isinstance(crudo[0], dict) else {"nombre": crudo[0]}
        if "auto_validate" not in a:
            crudo = [{**a, "auto_validate": bool(d["auto_validate"])}, *crudo[1:]]
    lista = d.get("repos")
    if isinstance(lista, list) and lista and isinstance(lista[0], dict):
        return {**d, "repos": [{**lista[0], "ramas": lista[0].get("ramas") or crudo}, *lista[1:]]}
    return {**d, "ramas": crudo}


def _proyecto(d: dict) -> Proyecto | None:
    pid = str(d.get("id", ""))
    if not ID.fullmatch(pid):
        return None
    d = _con_ramas_de_proyecto(d)
    lista = d.get("repos")
    if isinstance(lista, list) and lista:                    # formato nuevo: el primero es el principal
        rs = [_repo_de(x, pid if i == 0 else _alias_por_defecto(str(x.get("repo", "")), pid), bool(d.get("auto_merge", False)) and i == 0) for i, x in enumerate(lista[:MAX_REPOS]) if isinstance(x, dict)]
        if not rs or rs[0] is None or len({r.alias for r in rs if r}) != len([r for r in rs if r]):
            return None
        rs = [r for r in rs if r]
    else:                                                    # formato anterior: un solo repo plano
        r0 = _repo_de(d, pid, bool(d.get("auto_merge", False)))
        if r0 is None:
            return None
        rs = [r0]
    p0 = rs[0]
    return Proyecto(id=pid, repo=p0.repo, rama_base=p0.rama_base, talla=_talla_valida(d.get("talla"), "xs"),
                    talla_minima=_talla_valida(d.get("talla_minima"), "xs"), ambientes=tuple(str(a) for a in d.get("ambientes", ())),
                    max_agentes=max(1, min(8, int(d.get("max_agentes", 1)))), memoria=bool(d.get("memoria", False)),
                    auto_merge=p0.cadena[0].auto_merge, auto_validate=bool(d.get("auto_validate", False)) or (bool(d.get("ramas")) and p0.cadena[0].auto_validate), validar=p0.validar, rama_prod=p0.rama_prod, ramas=p0.ramas,
                    alias=p0.alias if p0.alias != pid else "", otros=tuple(rs[1:]),
                    equipos=_equipos_de(d.get("equipos")), **_campos_config(d))


def _campos_config(d: dict) -> dict:
    """El puntero al `.memo-agente.yml` (ajuste de la interfaz) y lo que ese archivo manda (lo deja `_superponer`)."""
    c = d.get("config") if isinstance(d.get("config"), dict) else {}
    v = d.get("_validaciones") if isinstance(d.get("_validaciones"), dict) else {}
    return {"config_repo": str(c.get("repo") or ""), "config_path": str(c.get("path") or "") if c.get("repo") else "", "origen": tuple(str(x) for x in d.get("_origen") or ()),
            "max_lineas": int(v.get("max_lineas") or 0), "prohibidos_extra": tuple(str(x) for x in v.get("archivos_prohibidos") or ())}


def _alias_de(d: dict, i: int, pid: str) -> str:
    return str((d or {}).get("alias") or (pid if i == 0 else _alias_por_defecto(str((d or {}).get("repo", "")), pid))).lower()


def _aliases_de(d: dict) -> tuple[str, ...]:
    pid = str(d.get("id", ""))
    lista = d.get("repos")
    if isinstance(lista, list) and lista:
        return tuple(_alias_de(x, i, pid) for i, x in enumerate(lista[:MAX_REPOS]) if isinstance(x, dict))
    return (pid,)


def _superponer(d: dict, cache: dict | None) -> dict:
    """Lo que manda `.memo-agente.yml` (su cache, ya validada) sobre el proyecto crudo de los ajustes: por campo, lo que el YAML no define sigue siendo de los ajustes."""
    datos = (cache or {}).get("datos") if isinstance(cache, dict) else None
    if not datos:
        return d
    pid = str(d.get("id", ""))
    out = {**d, "_origen": list(datos.get("origen") or [])}
    for k, v in (datos.get("proyecto") or {}).items():
        out[k] = v
    if "auto_validate" in datos:
        out["auto_validate"] = datos["auto_validate"]
    if datos.get("validaciones"):
        out["_validaciones"] = datos["validaciones"]
    por_repo = datos.get("repos") or {}

    def aplicar(x: dict, alias: str) -> dict:
        y = por_repo.get(alias) or {}
        x = dict(x)
        if y.get("ramas"):
            x["ramas"] = [{"rama": r["rama"], "auto_merge": r.get("auto_merge", False), "ambiente": r.get("ambiente", ""), "auto_validate": r.get("auto_validate", False),
                           "autorizacion": r.get("autorizacion", "ninguna"), "validar": r.get("validar", []), "pipelines": r.get("pipelines", [])} for r in y["ramas"]]
            x.pop("rama_base", None)
            x.pop("rama_prod", None)
        if "validar" in y or y.get("ramas"):
            base = y["validar"] if "validar" in y else list(x.get("validar") or [])
            extra = list((y.get("ramas") or [{}])[0].get("validar") or [])        # los comandos de entrada del primer ambiente se suman a los del repo
            x["validar"] = (list(base) + [c for c in extra if c not in base])[:10]
        return x
    lista = d.get("repos")
    if isinstance(lista, list) and lista:
        out["repos"] = [aplicar(x, _alias_de(x, i, pid)) if isinstance(x, dict) else x for i, x in enumerate(lista[:MAX_REPOS])]
    else:
        out = aplicar(out, pid)
        out["_origen"], out["_validaciones"] = out.get("_origen", []), out.get("_validaciones", {})
    return out


def _rama_de(x, i: int, n: int) -> Rama | None:
    """Carga tolerante (formato D2 de `ramas`). Sin `ambiente`: la primera es dev y la ultima prod. Prod (o la ultima) exige siempre a una persona."""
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
    return Rama(nombre, bool(d.get("auto_merge", False)), amb, bool(d.get("auto_validate", False)), aut,
                tuple(str(c) for c in (d.get("validar") or ())), tuple(d.get("pipelines") or ()))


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


def cargar_proyectos(config_dir: Path, ajustes_dir: Path, workdir: Path | None = None, sin_yaml: bool = False) -> dict[str, Proyecto]:
    """Lo editado en la interfaz (`/ajustes/proyectos.json`) manda sobre la semilla `config/proyectos.yml`; y sobre ambos manda el `.memo-agente.yml` del repo
    elegido (su cache en `/work/config-repo`, sin red) en los campos que define. `sin_yaml` = los ajustes tal cual (para guardarlos sin hornear lo del YAML)."""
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
        if isinstance(d, dict) and not sin_yaml and isinstance(d.get("config"), dict) and d["config"].get("repo"):
            from . import configrepo
            d = _superponer(d, configrepo.leer_cache(workdir, str(d.get("id", ""))))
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
            "ambientes": list(p.ambientes), "max_agentes": p.max_agentes, "memoria": p.memoria, "auto_merge": p.auto_merge, "auto_validate": p.auto_validate, "validar": list(p.validar),
            "equipos": list(p.equipos),
            **({"config": {"repo": p.config_repo, "path": p.config_path or RUTA_YAML}} if p.config_repo else {}),
            **({"origen": list(p.origen)} if p.origen else {}),
            "repos": [{"alias": r.alias, "repo": r.repo, "rama_base": r.rama_base, "rama_prod": r.rama_prod, "validar": list(r.validar),
                       "ramas": [_rama_dict(b, i, len(r.cadena)) for i, b in enumerate(r.cadena)]} for r in p.repos]}


def _rama_dict(b: Rama, i: int | None = None, n: int | None = None) -> dict:
    """Lo que se guarda de una rama. Con su posicion (`i` de `n`) se omite lo que se deduce solo: el ambiente (primera dev, ultima prod) y la autorizacion de la ultima/prod."""
    d = {"rama": b.nombre, "auto_merge": b.auto_merge}
    deducido = i is not None and b.ambiente == ("dev" if i == 0 else "prod" if i == n - 1 else b.nombre.lower())
    if b.ambiente and not deducido:
        d["ambiente"] = b.ambiente
    if b.auto_validate:
        d["auto_validate"] = True
    if b.autorizacion != "ninguna" and not (i is not None and b.autorizacion == "persona" and (b.ambiente == "prod" or (n > 1 and i == n - 1))):
        d["autorizacion"] = b.autorizacion
    if b.validar:
        d["validar"] = list(b.validar)
    if b.pipelines:
        d["pipelines"] = [dict(x) for x in b.pipelines]
    return d


def _validar_repo(x, alias: str, auto_primera: bool = False) -> Repo:
    if not isinstance(x, dict):
        raise ValueError("Invalid repository entry.")
    repo = str(x.get("repo", "")).strip()
    if not REPO.fullmatch(repo):
        raise ValueError("The repository must look like owner/name.")
    al = str(x.get("alias") or alias).strip().lower()
    if not ALIAS.fullmatch(al):
        raise ValueError("The repository alias must be lowercase letters, digits, - or _, starting with a letter.")
    ramas = _cadena(x, auto_primera)
    if not 1 <= len(ramas) <= MAX_RAMAS:
        raise ValueError(f"A repository needs between 1 and {MAX_RAMAS} branches.")
    for b in ramas:
        if not _RAMA.fullmatch(b.nombre) or ".." in b.nombre or b.nombre.startswith(("-", "/")):
            raise ValueError(f"Invalid branch name: {b.nombre or '(empty)'}.")
    if len({b.nombre for b in ramas}) != len(ramas):
        raise ValueError("Each branch can appear only once in the flow.")
    cmds = x.get("validar") or []
    if not isinstance(cmds, list) or len(cmds) > 10 or not all(isinstance(c, str) and 0 < len(c.strip()) <= 300 and "\n" not in c for c in cmds):
        raise ValueError("Validation commands must be a list of up to 10 one-line commands.")
    return Repo(al, repo, ramas[0].nombre, tuple(c.strip() for c in cmds), _con_cadena(ramas)["rama_prod"], ramas)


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
        rs = [_validar_repo(x, pid if i == 0 else _alias_por_defecto(str(x.get("repo", "")) if isinstance(x, dict) else "", pid), bool(cuerpo.get("auto_merge", False)) and i == 0)
              for i, x in enumerate(crudo)]
    else:
        rs = [_validar_repo(cuerpo, pid, bool(cuerpo.get("auto_merge", False)))]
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
    if ramas:                                                    # la cadena del proyecto (D2) es la del repo principal
        rs[0] = replace(rs[0], ramas=ramas, rama_base=ramas[0].nombre, rama_prod=ramas[-1].nombre if len(ramas) > 1 else "")
    talla = str(cuerpo.get("talla") or "xs").lower()
    minima = str(cuerpo.get("talla_minima") or "xs").lower()
    cfg = cuerpo.get("config")
    cfg_repo = cfg_path = ""
    if cfg not in (None, {}, ""):
        if not isinstance(cfg, dict):
            raise ValueError("The configuration source must be {repo, path}.")
        cfg_repo = str(cfg.get("repo") or "").strip().lower()
        cfg_path = str(cfg.get("path") or RUTA_YAML).strip()
        if cfg_repo:
            if cfg_repo not in {r.alias for r in rs}:
                raise ValueError("The configuration file must be in one of the project's repositories.")
            if not re.fullmatch(r"[A-Za-z0-9._/-]{1,200}", cfg_path) or ".." in cfg_path or cfg_path.startswith("/"):
                raise ValueError("Invalid configuration file path.")
    p0 = rs[0]
    return Proyecto(id=pid, repo=p0.repo, rama_base=p0.rama_base, talla=_mayor(talla, minima), talla_minima=minima,
                    ambientes=tuple(amb), max_agentes=n, memoria=bool(cuerpo.get("memoria", False)), auto_merge=p0.cadena[0].auto_merge, auto_validate=bool(cuerpo.get("auto_validate", False)) or (bool(ramas) and p0.cadena[0].auto_validate), validar=p0.validar, rama_prod=p0.rama_prod, ramas=p0.ramas,
                    alias=p0.alias if p0.alias != pid else "", otros=tuple(rs[1:]), equipos=tuple(eqs),
                    config_repo=cfg_repo, config_path=cfg_path if cfg_repo else "")


def _guardar_todos(ajustes_dir: Path, ps: dict[str, Proyecto]) -> None:
    import os
    ajustes_dir.mkdir(parents=True, exist_ok=True)
    ruta = ajustes_dir / "proyectos.json"
    tmp = ruta.with_name("proyectos.json.tmp")
    tmp.write_text(json.dumps({"proyectos": [_a_dict(p) for p in ps.values()]}), encoding="utf-8")
    os.replace(tmp, ruta)


def _como_crudo(nuevo: Proyecto, crudo: Proyecto | None, origen: tuple[str, ...]) -> Proyecto:
    """Lo que la interfaz manda de vuelta trae los valores del YAML (los ve resueltos): al guardar, esos campos vuelven a lo que tenian los ajustes, para no hornear el
    YAML en `proyectos.json` (si el archivo cambia o se quita, los ajustes siguen siendo los de siempre)."""
    if crudo is None or not origen:
        return nuevo
    por = {r.alias: r for r in crudo.repos}

    def fusion(r: Repo) -> Repo:
        c = por.get(r.alias)
        if c is None:
            return r
        if "flujo" in origen:
            r = replace(r, rama_base=c.rama_base, rama_prod=c.rama_prod, ramas=c.ramas)
        if "validar" in origen:
            r = replace(r, validar=c.validar)
        return r
    rs = [fusion(r) for r in nuevo.repos]
    p0 = rs[0]
    out = replace(nuevo, repo=p0.repo, rama_base=p0.rama_base, validar=p0.validar, rama_prod=p0.rama_prod, ramas=p0.ramas, otros=tuple(rs[1:]), auto_merge=p0.cadena[0].auto_merge)
    for k in ("talla", "talla_minima", "max_agentes", "memoria"):
        if k in origen:
            out = replace(out, **{k: getattr(crudo, k)})
    if "auto_validate" in origen:
        out = replace(out, auto_validate=crudo.auto_validate)
    return replace(out, origen=(), max_lineas=0, prohibidos_extra=())


def guardar(config_dir: Path, ajustes_dir: Path, pid: str, cuerpo: dict) -> Proyecto:
    p = validar(pid, cuerpo)
    ps = cargar_proyectos(config_dir, ajustes_dir, sin_yaml=True)          # los ajustes tal cual: lo que manda el YAML no se hornea en el JSON
    efectivo = cargar_proyectos(config_dir, ajustes_dir).get(pid)
    if efectivo is not None and efectivo.origen:
        p = _como_crudo(p, ps.get(pid), efectivo.origen)
    ps[pid] = p
    _guardar_todos(ajustes_dir, ps)
    return p


def borrar(config_dir: Path, ajustes_dir: Path, pid: str) -> None:
    ps = cargar_proyectos(config_dir, ajustes_dir, sin_yaml=True)
    if ps.pop(pid, None) is None:
        raise KeyError(pid)
    _guardar_todos(ajustes_dir, ps)


def choca_con_yaml(config_dir: Path, ajustes_dir: Path, pid: str, cuerpo: dict, workdir: Path | None = None) -> list[str]:
    """Campos que `.memo-agente.yml` posee y que el cuerpo intenta CAMBIAR (el YAML manda: se cambian editando el archivo). Vacio si no hay choque."""
    actual = cargar_proyectos(config_dir, ajustes_dir, workdir).get(pid)
    if actual is None or not actual.origen:
        return []
    nuevo = validar(pid, cuerpo)
    mal: list[str] = []
    cad = lambda r: [(b.nombre, b.auto_merge) for b in r.cadena]            # noqa: E731
    if "flujo" in actual.origen and any(cad(a) != cad(b) for a, b in zip(actual.repos, nuevo.repos)):
        mal.append("flujo")
    if "validar" in actual.origen and any(a.validar != b.validar for a, b in zip(actual.repos, nuevo.repos)):
        mal.append("validar")
    if "auto_validate" in actual.origen and actual.auto_validate != nuevo.auto_validate:
        mal.append("auto_validate")
    for k in ("talla", "talla_minima", "max_agentes", "memoria"):
        if k in actual.origen and getattr(actual, k) != getattr(nuevo, k):
            mal.append(k)
    return mal
