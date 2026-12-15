"""Equipos (propuesta C1, `docs/propuestas/equipos-modelo.md`): personas con login de GitHub, equipos con miembros y rol.

Viven en `/ajustes/equipos.json`, al lado de `proyectos.json`. Si el archivo no existe, no hay equipos y todo se comporta
como hoy (proyectos personales). Un archivo dañado no rompe el agente: se registra el error y se trata como vacío."""
from __future__ import annotations

import json
import logging
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import NamedTuple

from .proyectos import ID

log = logging.getLogger(__name__)

ARCHIVO = "equipos.json"
LOGIN = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,38})")
ROLES = ("lead", "dev", "viewer")
MAX_NOMBRE = 60


@dataclass(frozen=True)
class Persona:
    login: str
    nombre: str


@dataclass(frozen=True)
class Miembro:
    login: str
    rol: str


@dataclass(frozen=True)
class Equipo:
    id: str
    nombre: str
    miembros: tuple[Miembro, ...] = ()


@dataclass(frozen=True)
class Modelo:
    personas: dict[str, Persona] = field(default_factory=dict)
    equipos: dict[str, Equipo] = field(default_factory=dict)
    yo: str = ""                  # C3: login de quien usa esta interfaz (ajuste local, no autoriza nada)

    @property
    def vacio(self) -> bool:
        return not self.equipos


def _nombre(v, que: str) -> str:
    n = str(v or "").strip() if isinstance(v, (str, type(None))) else ""
    if not n or len(n) > MAX_NOMBRE:
        raise ValueError(f"{que}: the name must be non-empty text of up to {MAX_NOMBRE} characters.")
    return n


def validar(cuerpo) -> Modelo:
    """Valida el contenido de `equipos.json`. Lanza ValueError con un mensaje legible."""
    if not isinstance(cuerpo, dict):
        raise ValueError("teams file: the body must be a JSON object.")
    crudas, crudos = cuerpo.get("personas") or [], cuerpo.get("equipos") or []
    if not isinstance(crudas, list) or not isinstance(crudos, list):
        raise ValueError("teams file: `personas` and `equipos` must be lists.")
    personas: dict[str, Persona] = {}
    for x in crudas:
        if not isinstance(x, dict):
            raise ValueError("teams file: invalid person entry.")
        login = str(x.get("login") or "").strip().lower()
        if not LOGIN.fullmatch(login):
            raise ValueError(f"Invalid GitHub login: {login or '(empty)'!r}.")
        if login in personas:
            raise ValueError(f"Duplicated person: {login}.")
        personas[login] = Persona(login, _nombre(x.get("nombre"), f"person {login}"))
    equipos: dict[str, Equipo] = {}
    for x in crudos:
        if not isinstance(x, dict):
            raise ValueError("teams file: invalid team entry.")
        eid = str(x.get("id") or "").strip()
        if not ID.fullmatch(eid):
            raise ValueError(f"Invalid team id: {eid or '(empty)'!r} (lowercase letters, digits, - or _, starting with a letter).")
        if eid in equipos:
            raise ValueError(f"Duplicated team: {eid}.")
        ms, vistos = [], set()
        crudos_m = x.get("miembros") or []
        if not isinstance(crudos_m, list):
            raise ValueError(f"Team {eid}: `miembros` must be a list.")
        for m in crudos_m:
            if not isinstance(m, dict):
                raise ValueError(f"Team {eid}: invalid member entry.")
            login = str(m.get("login") or "").strip().lower()
            if login not in personas:
                raise ValueError(f"Team {eid}: member {login or '(empty)'!r} is not in `personas`.")
            if login in vistos:
                raise ValueError(f"Team {eid}: {login} appears more than once.")
            rol = str(m.get("rol") or "").strip().lower()
            if rol not in ROLES:
                raise ValueError(f"Team {eid}: the role of {login} must be one of {', '.join(ROLES)}.")
            vistos.add(login)
            ms.append(Miembro(login, rol))
        if not any(m.rol == "lead" for m in ms):
            raise ValueError(f"Team {eid}: needs at least one lead.")
        equipos[eid] = Equipo(eid, _nombre(x.get("nombre"), f"team {eid}"), tuple(ms))
    yo = str(cuerpo.get("yo") or "").strip().lower()
    if yo and not LOGIN.fullmatch(yo):
        raise ValueError(f"Invalid `yo` login: {yo!r}.")
    return Modelo(personas, equipos, yo)


def leer(ajustes_dir: Path) -> tuple[Modelo, str]:
    """(modelo, error). Sin archivo: modelo vacío y sin error. Archivo inválido: modelo vacío y el mensaje."""
    ruta = Path(ajustes_dir) / ARCHIVO
    if not ruta.is_file():
        return Modelo(), ""
    try:
        return validar(json.loads(ruta.read_text(encoding="utf-8"))), ""
    except (OSError, ValueError) as e:
        msg = f"{ARCHIVO} ignored: {e}"
        log.warning("%s", msg)
        return Modelo(), msg


def cargar_equipos(ajustes_dir: Path) -> Modelo:
    """Carga tolerante: un archivo dañado da un modelo vacío (proyectos personales, como hoy)."""
    return leer(ajustes_dir)[0]


def a_dict(m: Modelo) -> dict:
    return {"version": 1, **({"yo": m.yo} if m.yo else {}),
            "personas": [{"login": p.login, "nombre": p.nombre} for p in m.personas.values()],
            "equipos": [{"id": e.id, "nombre": e.nombre, "miembros": [{"login": x.login, "rol": x.rol} for x in e.miembros]}
                        for e in m.equipos.values()]}


def guardar(ajustes_dir: Path, cuerpo: dict, en_uso: dict[str, list[str]] | None = None) -> Modelo:
    """Valida y escribe de forma atómica. `en_uso` = {equipo: [proyectos]}: no deja quitar un equipo que aún se usa."""
    m = validar(cuerpo)
    for eid, pids in (en_uso or {}).items():
        if pids and eid not in m.equipos:
            raise ValueError(f"Team {eid} is still used by projects {', '.join(pids)}; remove it from them first.")
    ajustes_dir = Path(ajustes_dir)
    ajustes_dir.mkdir(parents=True, exist_ok=True)
    ruta = ajustes_dir / ARCHIVO
    tmp = ruta.with_name(ARCHIVO + ".tmp")
    tmp.write_text(json.dumps(a_dict(m)), encoding="utf-8")
    os.replace(tmp, ruta)
    return m


# ------------------------------------------------------------------ consultas (puras)
def equipos_de(m: Modelo, login: str) -> list[str]:
    """Ids de los equipos donde aparece `login`, en el orden del archivo."""
    login = (login or "").strip().lower()
    return [e.id for e in m.equipos.values() if any(x.login == login for x in e.miembros)]


def rol_en(m: Modelo, login: str, equipo: str) -> str | None:
    e = m.equipos.get(equipo)
    login = (login or "").strip().lower()
    return next((x.rol for x in e.miembros if x.login == login), None) if e else None


def miembros(m: Modelo, equipo: str) -> list[Miembro]:
    e = m.equipos.get(equipo)
    return list(e.miembros) if e else []


def leads(m: Modelo, equipo: str) -> list[str]:
    return [x.login for x in miembros(m, equipo) if x.rol == "lead"]


def proyectos_de(m: Modelo, login: str, proyectos: dict) -> list[str]:
    """Proyectos cuyo `equipos` incluye alguno de los equipos de `login`."""
    mios = set(equipos_de(m, login))
    return [pid for pid, p in proyectos.items() if mios & set(getattr(p, "equipos", ()))]


# ------------------------------------------------------------------ dueño de un ticket (C2, `docs/propuestas/equipos-identidad.md`)
class Dueno(NamedTuple):
    owner: str | None
    origen: str                   # assignee | assignee_fuera | desconocido | lead | personal
    notificar: list[str]          # logins a mencionar con @ (vacío = como hoy, sin mención)
    validadores: list[str]        # informativo hasta C5: no bloquea aprobaciones


def _unicos(xs) -> list[str]:
    out: list[str] = []
    for x in xs:
        if x and x not in out:
            out.append(x)
    return out


def dueno(asignados, proyecto, m: Modelo, owner_fuente: str | None = None) -> Dueno:
    """Quién es el dueño del ticket, a quién se pregunta y quién valida. Pura: sin red ni archivos.
    `asignados` en el orden de GitHub; `proyecto` es el `Proyecto` resuelto por el título (o None)."""
    asignados = _unicos(a for a in (str(x or "").strip().lower() for x in (asignados or [])) if LOGIN.fullmatch(a))
    eqs = [e for e in getattr(proyecto, "equipos", ()) if e in m.equipos]
    if not eqs:                                                 # proyecto personal, sin proyecto o con equipos borrados: como hoy
        if getattr(proyecto, "equipos", ()):
            log.warning("project %s points to unknown teams; treated as personal", getattr(proyecto, "id", "?"))
        return Dueno(asignados[0] if asignados else ((owner_fuente or "").strip().lower() or None), "personal", [], [])
    ls = _unicos(x for e in eqs for x in leads(m, e))
    if not asignados:
        return Dueno(None, "lead", ls, ls)

    def es_miembro(login: str) -> bool:
        return any(rol_en(m, login, e) in ("lead", "dev") for e in eqs)

    owner = asignados[0]
    origen = "assignee" if es_miembro(owner) else ("assignee_fuera" if owner in m.personas else "desconocido")
    notificar = _unicos(asignados + ([] if origen == "assignee" else ls))
    validadores = _unicos([a for a in asignados if es_miembro(a)] + ls)
    return Dueno(owner, origen, notificar, validadores)


# ------------------------------------------------------------------ ámbito en la interfaz (C3, `docs/propuestas/equipos-alcance.md`)
TODOS, MIO = "all", "mine"


def yo(m: Modelo, owner_fuente: str | None = None) -> str:
    """Quién usa la interfaz: `yo` de equipos.json o, si falta, el owner de la fuente. Ajuste local: no sirve para autorizar."""
    return m.yo or (owner_fuente or "").strip().lower()


def ambitos(login: str, m: Modelo) -> list[dict]:
    """Opciones del selector: My work · un ámbito por equipo de la persona · All teams. Sin equipos: solo `all`."""
    if m.vacio:
        return [{"id": TODOS, "label": "All teams"}]
    eqs = [{"id": e, "label": m.equipos[e].nombre, "role": rol_en(m, login, e)} for e in equipos_de(m, login)]
    return [{"id": MIO, "label": "My work"}, *eqs, {"id": TODOS, "label": "All teams"}]


def ambito_valido(scope: str, m: Modelo) -> bool:
    """`mine`, `all` o un equipo existente (sin permisos hasta C5: un equipo ajeno se permite, el selector no lo ofrece)."""
    return scope in (MIO, TODOS) or scope in m.equipos


def en_ambito(scope: str, login: str, proyecto, tarea: dict | None, m: Modelo) -> bool:
    """¿Entra en el ámbito? Con `tarea=None` decide sobre el proyecto; con tarea, sobre la tarea (por `owner`) de ese proyecto.
    Pura. Sin equipos todo entra (se ve como hoy)."""
    if scope == TODOS or m.vacio:
        return True
    eqs = [e for e in getattr(proyecto, "equipos", ()) if e in m.equipos] if proyecto is not None else []
    if scope != MIO:                                            # un equipo: sus proyectos y todas sus tareas
        return scope in eqs
    login = (login or "").strip().lower()
    if tarea is None:                                           # mis equipos + los personales
        return proyecto is not None and (not eqs or bool(set(eqs) & set(equipos_de(m, login))))
    owner = str(tarea.get("owner") or "").strip().lower()
    if owner:
        return bool(login) and owner == login
    return any(rol_en(m, login, e) == "lead" for e in eqs)     # sin dueño: a los leads (C2)
