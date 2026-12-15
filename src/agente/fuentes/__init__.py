"""Fuentes de tareas y su compuesto. `cargar(cfg)` lee `/ajustes/fuentes.json` y arma los adaptadores.

    {"fuentes": [{"id": "google", "tipo": "google_tasks", "lista": "CLAUDE"},
                 {"id": "gh", "tipo": "github_projects", "owner": "TeoEchavarria", "numero": 1},
                 {"id": "ado", "tipo": "azure_devops", "organizacion": "org", "proyecto": "Proyecto"},
                 {"id": "memo", "tipo": "memo"}]}

Sin ese archivo se conserva el comportamiento de siempre: si hay conexion Memo, esa es la unica fuente."""
from __future__ import annotations

import logging
import re
from pathlib import Path

from .base import ErrorFuente, Fuente, TopeAgotado
from .local import Local, leer_json

__all__ = ["ErrorFuente", "Fuente", "Fuentes", "Local", "TopeAgotado", "TIPOS", "cargar", "construir", "leer_config", "validar_spec", "guardar_spec", "borrar_spec"]

log = logging.getLogger("agente.fuentes")
TIPOS = ("memo", "google_tasks", "github_projects", "azure_devops")
ID = re.compile(r"[a-z][a-z0-9]{0,14}")        # sin guiones: el prefijo de las tareas va separado por `-`


class Fuentes:
    """Las fuentes activas y el presupuesto compartido. Lo que piden el planificador y el runner (config, pedido, iniciar_corrida...)
    va a la fuente primaria: Memo si esta conectada (su servidor impone el tope) o, si no, el presupuesto local."""

    def __init__(self, lista: list, local: Local):
        self.lista, self.local = lista, local

    @property
    def primaria(self):
        return next((f for f in self.lista if f.tipo == "memo"), self.local)

    def config(self) -> dict:
        return self.primaria.config()

    def pedido(self) -> bool:
        return any(f.pedido() for f in self.lista if f.tipo == "memo") or self.local.pedido()

    def iniciar_corrida(self, disparador: str) -> dict:
        return self.primaria.iniciar_corrida(disparador)

    def cerrar_corrida(self, corrida_id: str, **datos) -> None:
        self.primaria.cerrar_corrida(corrida_id, **datos)

    def memoria(self) -> list[dict]:
        return self.primaria.memoria() if self.primaria is not self.local else []

    def memoria_guardar(self, ruta, contenido, version):
        return self.primaria.memoria_guardar(ruta, contenido, version)

    def por_id(self, fid: str):
        return next((f for f in self.lista if f.id == fid), None)


def leer_config(ajustes_dir: Path) -> list[dict]:
    datos = leer_json(Path(ajustes_dir) / "fuentes.json", None)
    if isinstance(datos, dict) and isinstance(datos.get("fuentes"), list):
        return [d for d in datos["fuentes"] if isinstance(d, dict)]
    return []


def _cerrar_hilo(cfg):
    def f(tarea: dict):
        from .. import flujo
        flujo.cerrar_validada(cfg, tarea)
    return f


def construir(spec: dict, cfg, local: Local):
    """Un adaptador a partir de su ficha; None si la ficha no es valida."""
    tipo, fid = str(spec.get("tipo", "")), str(spec.get("id", ""))
    if tipo not in TIPOS or not ID.fullmatch(fid):
        log.warning("fuente invalida ignorada: %s", {k: v for k, v in spec.items() if "token" not in k})
        return None
    if tipo == "memo":
        from ..api import MemoAPI
        return MemoAPI(cfg.memo_url, cfg.memo_token) if cfg.memo_url else None
    if tipo == "google_tasks":
        from .google_tasks import GoogleTasksFuente
        return GoogleTasksFuente(cfg, spec, local, al_validar=_cerrar_hilo(cfg))
    if tipo == "github_projects":
        from .github_projects import GithubProjectsFuente
        f = GithubProjectsFuente(cfg, spec, local)
    else:
        from .azure_devops import AzureDevopsFuente
        f = AzureDevopsFuente(cfg, spec, local)
    f.al_validar = _cerrar_hilo(cfg)
    return f


def cargar(cfg) -> Fuentes:
    local = Local(cfg.workdir, cfg.ajustes_dir)
    specs = leer_config(cfg.ajustes_dir) or ([{"id": "memo", "tipo": "memo"}] if cfg.memo_url else [])
    lista = [f for f in (construir(s, cfg, local) for s in specs) if f is not None]
    return Fuentes(lista, local)


# ------------------------------------------------------------------ edicion de /ajustes/fuentes.json (la usa la interfaz)
_CAMPOS = {
    "memo": (),
    "google_tasks": ("lista", "siguientes"),
    "github_projects": ("owner", "numero", "tipo_owner", "campo_estado", "estados", "proyecto", "compartido", "toma_sin_asignar", "reclamo_minutos", "limite_item"),
    "azure_devops": ("organizacion", "proyecto", "wiql", "estados", "proyecto_agente", "repo_defecto"),
}
_ESTADOS = ("listo", "en_curso", "pregunta", "revision", "hecho")
MAX_FUENTES = 10


def validar_spec(fid: str, cuerpo: dict) -> dict:
    """Valida lo que manda la interfaz y devuelve la ficha limpia. Lanza ValueError con un mensaje legible."""
    if not isinstance(cuerpo, dict):
        raise ValueError("Invalid request body.")
    if not ID.fullmatch(fid):
        raise ValueError("The id must be lowercase letters and digits (up to 15), starting with a letter.")
    tipo = str(cuerpo.get("tipo", ""))
    if tipo not in TIPOS:
        raise ValueError("The type must be one of: " + ", ".join(TIPOS) + ".")
    spec: dict = {"id": fid, "tipo": tipo}
    for k in _CAMPOS[tipo]:
        v = cuerpo.get(k)
        if v in (None, "", {}):
            continue
        if k in ("compartido", "toma_sin_asignar"):        # E1: interruptores del proyecto compartido (apagados por defecto)
            if v is True or str(v).strip().lower() in ("1", "true", "si", "sí", "yes", "on"):
                spec[k] = True
            continue
        if k == "estados":
            if not isinstance(v, dict) or not all(a in _ESTADOS and isinstance(b, str) and len(b) <= 60 for a, b in v.items()):
                raise ValueError("States must map " + ", ".join(_ESTADOS) + " to a column or state name.")
            spec[k] = {a: b.strip() for a, b in v.items()}
        elif k == "reclamo_minutos":                       # E2: minutos sin latido para que un reclamo caduque
            try:
                spec[k] = max(1, min(int(v), 24 * 60))
            except (TypeError, ValueError):
                raise ValueError("Claim minutes must be a number.") from None
        elif k == "numero":
            try:
                spec[k] = int(v)
            except (TypeError, ValueError):
                raise ValueError("The project number must be a number.") from None
            if spec[k] < 1:
                raise ValueError("The project number must be 1 or more.")
        else:
            if not isinstance(v, str) or len(v.strip()) > 300 or "\n" in v:
                raise ValueError(f"Invalid value for {k}.")
            spec[k] = v.strip()
    if tipo == "github_projects" and not (spec.get("owner") and spec.get("numero")):
        raise ValueError("GitHub Projects needs the owner (user or organization) and the project number.")
    if tipo == "azure_devops" and not (spec.get("organizacion") and spec.get("proyecto")):
        raise ValueError("Azure DevOps needs the organization and the project.")
    return spec


def guardar_spec(ajustes_dir: Path, spec: dict, memo_implicito: bool = False) -> list[dict]:
    """Agrega o reemplaza una ficha. Si aun no habia `fuentes.json` y Memo estaba conectada, se conserva como fuente (no se pierde en silencio)."""
    from .local import escribir_json
    actual = leer_config(ajustes_dir) or ([{"id": "memo", "tipo": "memo"}] if memo_implicito else [])
    nuevas = [s for s in actual if s.get("id") != spec["id"]] + [spec]
    if len(nuevas) > MAX_FUENTES:
        raise ValueError(f"Up to {MAX_FUENTES} sources.")
    escribir_json(Path(ajustes_dir) / "fuentes.json", {"fuentes": nuevas})
    return nuevas


def borrar_spec(ajustes_dir: Path, fid: str, memo_implicito: bool = False) -> list[dict]:
    from .local import escribir_json
    actual = leer_config(ajustes_dir) or ([{"id": "memo", "tipo": "memo"}] if memo_implicito else [])
    if not any(s.get("id") == fid for s in actual):
        raise KeyError(fid)
    nuevas = [s for s in actual if s.get("id") != fid]
    escribir_json(Path(ajustes_dir) / "fuentes.json", {"fuentes": nuevas})
    return nuevas
