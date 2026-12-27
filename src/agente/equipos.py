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
CLAVES_PRESUPUESTO = ("usd_dia", "usd_corrida")
AGENTE = re.compile(r"[a-z0-9][a-z0-9._-]{0,39}")
PERSONAL = "personal"            # C6 (R4): bolsa de lo que no tiene equipo; solo la limita el tope global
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
    presupuesto: dict | None = None     # C6: {"usd_dia": float, "usd_corrida": float}; None = solo el tope global


@dataclass(frozen=True)
class Modelo:
    personas: dict[str, Persona] = field(default_factory=dict)
    equipos: dict[str, Equipo] = field(default_factory=dict)
    yo: str = ""                  # C3: login de quien usa esta interfaz (ajuste local, no autoriza nada)
    agentes: dict[str, tuple[str, ...]] = field(default_factory=dict)   # E1: id de instancia -> alias (logins de GitHub)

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
        equipos[eid] = Equipo(eid, _nombre(x.get("nombre"), f"team {eid}"), tuple(ms), _presupuesto(x.get("presupuesto"), eid))
    yo = str(cuerpo.get("yo") or "").strip().lower()
    if yo and not LOGIN.fullmatch(yo):
        raise ValueError(f"Invalid `yo` login: {yo!r}.")
    return Modelo(personas, equipos, yo, _agentes(cuerpo.get("agentes")))


def _agentes(v) -> dict[str, tuple[str, ...]]:
    """E1: bloque opcional `agentes: [{"id": "mac", "alias": ["teoechavarria"]}]` (alias = logins de GitHub de esa instancia)."""
    if v in (None, [], {}):
        return {}
    if not isinstance(v, list):
        raise ValueError("teams file: `agentes` must be a list.")
    out: dict[str, tuple[str, ...]] = {}
    for x in v:
        aid = str(x.get("id") or "").strip().lower() if isinstance(x, dict) else ""
        if not AGENTE.fullmatch(aid) or aid in out:
            raise ValueError(f"Invalid or duplicated agent id: {aid or '(empty)'!r}.")
        alias = x.get("alias") or []
        if not isinstance(alias, list) or not all(isinstance(a, str) and LOGIN.fullmatch(a.strip().lower()) for a in alias):
            raise ValueError(f"Agent {aid}: `alias` must be a list of GitHub logins.")
        out[aid] = tuple(_unicos(a.strip().lower() for a in alias))
    return out


def _presupuesto(v, eid: str) -> dict | None:
    """C6: bloque opcional `presupuesto` de un equipo. Solo `usd_dia` y `usd_corrida`, numeros >= 0 (0 = sin tope)."""
    if v in (None, {}):
        return None
    if not isinstance(v, dict) or set(v) - set(CLAVES_PRESUPUESTO):
        raise ValueError(f"Team {eid}: `presupuesto` only accepts {', '.join(CLAVES_PRESUPUESTO)}.")
    out = {}
    for k, x in v.items():
        if isinstance(x, bool) or not isinstance(x, (int, float)) or x < 0 or x > 10_000:
            raise ValueError(f"Team {eid}: `presupuesto.{k}` must be a number between 0 and 10000 USD.")
        if x:
            out[k] = float(x)
    return out or None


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
            **({"agentes": [{"id": k, "alias": list(v)} for k, v in m.agentes.items()]} if m.agentes else {}),
            "personas": [{"login": p.login, "nombre": p.nombre} for p in m.personas.values()],
            "equipos": [{"id": e.id, "nombre": e.nombre, "miembros": [{"login": x.login, "rol": x.rol} for x in e.miembros]}
                        | ({"presupuesto": dict(e.presupuesto)} if e.presupuesto else {}) for e in m.equipos.values()]}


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
    validadores: list[str]        # C5: solo ellos validan (`puede_validar`)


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


# ------------------------------------------------------------------ E1: identidad de la instancia y «es mío»
def agente_id(env=None) -> str:
    """Quién soy: `AGENTE_ID` o, si falta, el nombre de la máquina (en minúsculas)."""
    import socket
    env = os.environ if env is None else env
    crudo = str(env.get("AGENTE_ID") or "").strip() or socket.gethostname()
    return re.sub(r"[^a-z0-9._-]", "-", crudo.lower())[:40] or "agente"


def alias_de(m: Modelo, aid: str) -> list[str]:
    """Logins que cuentan como «yo»: los de `agentes` en equipos.json; si no hay, el propio id."""
    return list(m.agentes.get(aid) or ()) or [aid]


def etiqueta_agente(etiquetas) -> str | None:
    """El id de la etiqueta `agente:<id>` del ticket, si la tiene."""
    for e in etiquetas or ():
        e = str(e or "").strip().lower()
        if e.startswith("agente:") and e[7:].strip():
            return e[7:].strip()
    return None


class Asignacion(NamedTuple):
    mio: bool
    de: str | None                # a quién pertenece (id de agente o login); None = sin asignar


def asignacion(asignados, etiquetas, aid: str, m: Modelo, toma_sin_asignar: bool = False) -> Asignacion:
    """E1 (pura): un ticket es mío si lleva `agente:<mi id>` o si un assignee es alias mío.
    Una etiqueta de otra instancia manda sobre los assignees. Sin nada: solo si `toma_sin_asignar`."""
    et = etiqueta_agente(etiquetas)
    if et:
        return Asignacion(et == aid, et)
    asig = [str(a or "").strip().lower() for a in (asignados or []) if a]
    if not asig:
        return Asignacion(bool(toma_sin_asignar), None)
    if any(a in set(alias_de(m, aid)) for a in asig):
        return Asignacion(True, aid)
    otro = next((k for k, v in m.agentes.items() if k != aid and any(a in v for a in asig)), None)
    return Asignacion(False, otro or asig[0])


# ------------------------------------------------------------------ permisos por rol (C5, `docs/propuestas/equipos-permisos.md`)
ORDEN = {"viewer": 0, "dev": 1, "lead": 2}          # un rol incluye todo lo del anterior

# Rol mínimo de cada acción (la matriz del documento). Una acción sin fila no la puede nadie (falla cerrada).
MATRIZ = {
    "leer": "viewer", "consultar": "viewer", "reportar": "viewer",
    "ticket": "dev", "mapa": "dev", "pipeline": "dev", "config_validar": "dev",
    "validar": "dev", "mergear": "dev", "job_correr": "dev", "job_pausar": "dev", "job_tarea": "dev",
    "catalogo_crear": "dev", "catalogo_editar": "dev",
    "ticket_borrar": "lead", "autopilot": "lead", "limites": "lead",
    "promover": "lead", "proyecto_editar": "lead", "proyecto_borrar": "lead", "job_editar": "lead",
    "job_ajustes": "lead", "job_clonar": "lead", "conexiones": "lead", "fuentes": "lead", "google": "lead",
    "workspace": "lead", "skills": "lead", "mcp": "lead", "catalogo_borrar": "lead", "equipos": "lead",
}


def puede(rol: str | None, accion: str) -> bool:
    """Pura: ¿el rol alcanza el mínimo de la acción? Sin rol o acción sin fila: no."""
    minimo = MATRIZ.get(accion)
    return rol in ORDEN and minimo is not None and ORDEN[rol] >= ORDEN[minimo]


def _mayor(roles) -> str | None:
    rs = [r for r in roles if r in ORDEN]
    return max(rs, key=ORDEN.__getitem__) if rs else None


def rol_global(m: Modelo, login: str) -> str | None:
    """Ámbito G: el rol más alto de la persona en cualquier equipo."""
    return _mayor(rol_en(m, login, e) for e in m.equipos)


def rol_proyecto(m: Modelo, login: str, eqs) -> str | None:
    """Ámbito P: el rol más alto entre los equipos del proyecto. Proyecto personal (sin equipos): vale el rol global."""
    eqs = [e for e in (eqs or []) if e in m.equipos]
    return _mayor(rol_en(m, login, e) for e in eqs) if eqs else rol_global(m, login)


def puede_validar(d: Dueno, login: str | None) -> bool:
    """C2 pasa a bloqueante: un SI/NO solo vale si lo da un validador. Proyecto personal (sin validadores): como hoy."""
    return not d.validadores or (bool(login) and login in d.validadores)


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


# ------------------------------------------------------------------ vista del líder técnico (C4, `docs/propuestas/equipos-vista-lider.md`)
ORDEN_TABLERO = ("pregunta", "revision", "en_curso", "listo")   # claves de `FuenteTablero.estados`; `hecho` no se muestra
PR_VIEJO_DIAS = 2


# C6 (`docs/propuestas/equipos-multiequipo.md`): varios equipos, proyectos compartidos y presupuesto por equipo. Puras.

def rol_efectivo(m: Modelo, login: str, equipos_recurso) -> str | None:
    """R2: el rol mas alto entre los equipos DEL RECURSO donde la persona es miembro. Nada se hereda de otros equipos."""
    roles = [r for e in equipos_recurso or () if e in m.equipos and (r := rol_en(m, login, e))]
    return min(roles, key=ROLES.index) if roles else None


def equipo_dueno(proyecto, m: Modelo, etiquetas=(), avisos: list | None = None) -> str:
    """R3–R6: a que equipo se imputa una tarea. `equipo:<id>` en las etiquetas manda si ese equipo esta en el proyecto (R5);
    si no, el primer equipo del proyecto que siga existiendo (R3, R6). Sin proyecto o sin equipos vivos → `personal` (R4)."""
    vivos = [e for e in getattr(proyecto, "equipos", ()) or () if e in m.equipos]
    for et in etiquetas or ():
        et = str(et).strip().lower()
        if et.startswith("equipo:"):
            pedido = et.split(":", 1)[1].strip()
            if pedido in vivos:
                return pedido
            msg = f"label equipo:{pedido} ignored: the team is not in the project"
            log.info("%s", msg)
            if avisos is not None:
                avisos.append(msg)
    return vivos[0] if vivos else PERSONAL


def presupuesto(equipo_id: str, m: Modelo) -> dict | None:
    e = m.equipos.get(equipo_id)
    return dict(e.presupuesto) if e and e.presupuesto else None


def gasto_equipo(costes: list[dict], equipo_id: str, desde: str = "") -> float:
    """USD imputados a un equipo en `costes.jsonl` desde `desde` (ISO). Filas sin `equipo` (antes de C6) no cuentan."""
    return round(sum(float(c.get("usd") or 0) for c in costes
                     if c.get("equipo") == equipo_id and str(c.get("fecha", "")) >= desde), 4)


def estado_equipo(equipo_id: str, m: Modelo, costes: list[dict], desde_dia: str, gastado_corrida: float = 0.0) -> dict:
    """R7: {usd_hoy, tope, tope_corrida, restante, permitido, motivo}. `gastado_corrida` = lo del equipo en esta corrida.
    Sin presupuesto (o `personal`): siempre permitido y `restante` None (solo manda el global)."""
    p = presupuesto(equipo_id, m) or {}
    hoy = gasto_equipo(costes, equipo_id, desde_dia)
    restos, motivo = [], ""
    if p.get("usd_dia"):
        restos.append(p["usd_dia"] - hoy)
        if hoy >= p["usd_dia"]:
            motivo = f"tope de {equipo_id} (USD por dia)"
    if p.get("usd_corrida"):
        restos.append(p["usd_corrida"] - gastado_corrida)
        if not motivo and gastado_corrida >= p["usd_corrida"]:
            motivo = f"tope de {equipo_id} (USD por corrida)"
    return {"usd_hoy": hoy, "tope": p.get("usd_dia"), "tope_corrida": p.get("usd_corrida"),
            "restante": round(max(0.0, min(restos)), 4) if restos else None, "permitido": not motivo, "motivo": motivo}


def estado_presupuestos(m: Modelo, costes: list[dict], desde_dia: str) -> dict[str, dict]:
    """Un estado por equipo de `equipos.json` (para Ajustes y `config()`)."""
    return {e: estado_equipo(e, m, costes, desde_dia) for e in m.equipos}


def totales_por_equipo(costes: list[dict], equipos_ids, desde: str = "") -> dict:
    """R8: USD y corridas por equipo dueno; `all` suma los equipos pedidos contando cada coste una sola vez."""
    por = {e: {"usd": 0.0, "runs": 0} for e in equipos_ids}
    vistos, total = set(), {"usd": 0.0, "runs": 0}
    for c in costes:
        e = c.get("equipo")
        if e not in por or str(c.get("fecha", "")) < desde:
            continue
        usd = float(c.get("usd") or 0)
        por[e]["usd"] += usd
        por[e]["runs"] += 1
        k = (str(c.get("tarea_id")), str(c.get("fecha", "")))
        if k not in vistos:
            vistos.add(k)
            total["usd"] += usd
            total["runs"] += 1
    for v in (*por.values(), total):
        v["usd"] = round(v["usd"], 2)
    return {"teams": por, "all": total}


def _clave_tablero(t: dict) -> str:
    """Clave del estado del tablero; sin tablero (Google Tasks, Memo) se clasifica por el estado local."""
    if t.get("state") in ("espera_usuario", "necesita_ok"):
        return "pregunta"
    k = t.get("board_key")
    if k:
        return k
    if t.get("state") in ("hecha", "ya_esta"):
        return "hecho"
    return "en_curso" if t.get("state") in ("respondida", "aprobada") else "listo"


def _dias(desde, ahora: str) -> int | None:
    from datetime import datetime
    try:
        return max(0, (datetime.fromisoformat(str(ahora)[:19]) - datetime.fromisoformat(str(desde)[:19])).days)
    except (TypeError, ValueError):
        return None


def vista_lider(tareas: list[dict], costes: list[dict], m: Modelo, proyectos: dict, scope: str, desde: str, ahora: str,
                yo_login: str = "", dias: int = 7) -> dict:
    """Una columna por persona con lo que la bloquea. Pura: `tareas` son las filas de `actividad()` (ya filtradas por ámbito),
    `costes` las filas de `costes.jsonl`. Sin dueño → lead del equipo; sin equipo (personal, Google Tasks) → `yo`.
    Orden: más bloqueadas, PR en revisión más viejo, más carga."""
    def lideres(pid) -> list[str]:
        p = proyectos.get(pid) if pid else None
        eqs = [e for e in getattr(p, "equipos", ()) if e in m.equipos]
        eqs = [scope] if scope in eqs else eqs
        return _unicos(x for e in eqs for x in leads(m, e))

    if scope in m.equipos:
        base = [(x.login, x.rol) for x in m.equipos[scope].miembros]
    elif scope == MIO:
        base = [(yo_login, None)] if yo_login else []
    else:
        base = [(x.login, x.rol) for e in m.equipos.values() for x in e.miembros]
    gente: dict[str, dict] = {}

    def persona(login: str, rol=None) -> dict:
        if login not in gente:
            p = m.personas.get(login)
            gente[login] = {"login": login, "name": p.nombre if p else login, "role": rol, "open": 0, "blocked": 0, "in_review": 0,
                            "oldest_review_days": None, "review_alert": False, "usd": 0.0, "runs": 0, "tasks": []}
        elif rol and not gente[login]["role"]:
            gente[login]["role"] = rol
        return gente[login]

    for login, rol in base:
        persona(login, rol)
    lead_scope = (leads(m, scope) or [None])[0] if scope in m.equipos else (yo_login or None)
    sin_asignar: list[dict] = []
    dueno_de: dict[str, str] = {}
    for t in tareas:
        owner, sin = str(t.get("owner") or "").strip().lower(), False
        if not owner:
            ls = lideres(t.get("project"))
            owner, sin = (ls[0], True) if ls else (yo_login, False)
        if not owner:
            continue
        dueno_de[str(t.get("id"))] = owner
        k = _clave_tablero(t)
        if k == "hecho":
            continue
        p = persona(owner)
        edad = _dias(t.get("state_since") or t.get("updated"), ahora)
        card = {"id": t.get("id"), "title": t.get("title"), "state": t.get("board_state") or k, "key": k, "days": edad,
                "url": t.get("url"), "pr": t.get("pr"), "project": t.get("project"), "unassigned": sin}
        p["open"] += 1
        if k == "pregunta":
            p["blocked"] += 1
        elif k == "revision":
            p["in_review"] += 1
            if edad is not None and (p["oldest_review_days"] is None or edad > p["oldest_review_days"]):
                p["oldest_review_days"] = edad
            card["alert"] = edad is not None and edad > PR_VIEJO_DIAS
            p["review_alert"] = p["review_alert"] or card["alert"]
        p["tasks"].append(card)
        if sin:
            sin_asignar.append({**card, "lead": owner})
    del_ambito = {pid for pid, p in proyectos.items() if scope in getattr(p, "equipos", ())} if scope in m.equipos else None
    for c in costes:
        if str(c.get("fecha", "")) < desde:
            continue
        login = dueno_de.get(str(c.get("tarea_id"))) or str(c.get("owner") or "").strip().lower()
        if not login or login not in gente or (del_ambito is not None and str(c.get("tarea_id")) not in dueno_de
                                                 and c.get("proyecto") not in del_ambito):
            continue
        gente[login]["usd"] += float(c.get("usd") or 0)
        gente[login]["runs"] += 1
    for p in gente.values():
        p["usd"] = round(p["usd"], 2)
        p["tasks"].sort(key=lambda x: (ORDEN_TABLERO.index(x["key"]) if x["key"] in ORDEN_TABLERO else 9, -(x["days"] or 0)))
    gente_ord = sorted(gente.values(), key=lambda p: (-p["blocked"], -(p["oldest_review_days"] or 0) if p["review_alert"] else 0, -p["open"]))
    return {"scope": scope, "days": dias,
            "totals": {"people": len(gente_ord), "open": sum(p["open"] for p in gente_ord), "blocked": sum(p["blocked"] for p in gente_ord),
                       "in_review": sum(p["in_review"] for p in gente_ord), "usd": round(sum(p["usd"] for p in gente_ord), 2)},
            "people": gente_ord, "unassigned": {"lead": lead_scope, "tasks": sin_asignar}}


# C8: topes de tokens por equipo y por miembro. El global (`agente-config.json`) es el techo. Puras.
# `topes_equipo` = {"tokens_hora", "tokens_dia", "usd_por_corrida"}; `topes_miembro` igual. Ausente o 0 = hereda.
CLAVES_TOPES = ("tokens_hora", "tokens_dia", "usd_por_corrida")


def topes_efectivos(globales: dict, topes_equipo: dict | None, topes_miembro: dict | None) -> dict:
    """{clave: {"valor", "origen"}} con origen `global` | `team` | `your`. Cada nivel solo puede bajar el de arriba."""
    out = {}
    for k in CLAVES_TOPES:
        valor, origen = globales.get(k) or 0, "global"
        for nivel, propio in (("team", (topes_equipo or {}).get(k)), ("your", (topes_miembro or {}).get(k))):
            if propio and (not valor or propio < valor):
                valor, origen = propio, nivel
        out[k] = {"valor": valor, "origen": origen}
    return out


def gasto_tokens(costes: list[dict], desde: str, login: str | None = None, equipo_id: str | None = None) -> int:
    """Tokens anotados en `costes.jsonl` desde `desde`, filtrando por `owner` y/o `equipo`."""
    return sum(int(c.get("tokens") or 0) for c in costes if str(c.get("fecha", "")) >= desde
               and (login is None or c.get("owner") == login) and (equipo_id is None or c.get("equipo") == equipo_id))


def comprobar_topes(globales: dict, topes_equipo: dict | None, topes_miembro: dict | None, equipo_id: str | None,
                    login: str | None, costes: list[dict], desde_hora: str, desde_dia: str, usd_corrida: float = 0.0) -> dict:
    """{"permitido", "etiqueta", "motivo"}; etiqueta `Paused · your limit|team limit|global limit`."""
    ef = topes_efectivos(globales, topes_equipo, topes_miembro)
    gasto = {"your": lambda d: gasto_tokens(costes, d, login, equipo_id),
             "team": lambda d: gasto_tokens(costes, d, None, equipo_id),
             "global": lambda d: gasto_tokens(costes, d)}
    for k, desde in (("tokens_hora", desde_hora), ("tokens_dia", desde_dia)):
        t = ef[k]
        if t["valor"] and gasto[t["origen"]](desde) >= t["valor"]:
            return {"permitido": False, "etiqueta": f"Paused · {t['origen']} limit", "motivo": k}
    t = ef["usd_por_corrida"]
    if t["valor"] and usd_corrida >= t["valor"]:
        return {"permitido": False, "etiqueta": f"Paused · {t['origen']} limit", "motivo": "usd_por_corrida"}
    return {"permitido": True, "etiqueta": "", "motivo": ""}


def puede_ver_topes(m: Modelo, quien: str | None, equipo_id: str, login: str | None = None) -> bool:
    """Un lead ve los de todo su equipo; un miembro solo los suyos y los del equipo."""
    rol = rol_en(m, quien or "", equipo_id)
    return rol == "lead" or (rol is not None and (login is None or login == quien))


def puede_cambiar_topes(m: Modelo, quien: str | None, equipo_id: str) -> bool:
    """Solo un `lead` de ese equipo sube o baja los topes del equipo y de sus miembros (ni un dev ni el lead de otro)."""
    return rol_en(m, quien or "", equipo_id) == "lead"
