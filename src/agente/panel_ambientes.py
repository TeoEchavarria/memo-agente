"""D4 · Panel Ambientes: la cadena de ramas (D2) de un proyecto, una seccion por repo, con los commits que le faltan
a cada ambiente respecto al anterior, y la promocion desde la interfaz. Las reglas se cambian con `PUT /projects/<id>`
(manda `ramas`); aqui solo se lee y se promueve."""
from __future__ import annotations

from pathlib import Path

import httpx

from . import proyectos, secretos

API = "https://api.github.com"


def token(d: Path, env: dict, pid: str) -> str:
    tk = secretos.token_proyecto(d, pid) or (secretos.leer(d).get("github") or {}).get("token") or env.get("GITHUB_TOKEN", "")
    tk = (tk or "").strip()
    return "" if not tk or secretos.es_ejemplo(tk) else tk


def pendientes(repo: str, base: str, head: str, tk: str, cliente: httpx.Client | None = None) -> int | None:
    """Commits de `head` (el ambiente anterior) que aun no estan en `base`. None si no se pudo saber (sin token, error)."""
    if not tk:
        return None
    c = cliente or httpx.Client(timeout=15)
    try:
        r = c.get(f"{API}/repos/{repo}/compare/{base}...{head}",
                  headers={"Authorization": f"Bearer {tk}", "Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28"})
        return int(r.json().get("ahead_by", 0)) if r.status_code == 200 else None
    except (httpx.HTTPError, ValueError, AttributeError):
        return None


def _fila(cadena: tuple, k: int) -> dict:
    r = cadena[k]
    persona = r.autorizacion == "persona" or r.ambiente == "prod" or (len(cadena) > 1 and k == len(cadena) - 1)
    return {"nombre": r.nombre, "ambiente": r.ambiente or "dev", "auto_validate": r.auto_validate,
            "auto_merge": r.auto_merge and not persona, "requires_authorization": persona}


def vista(d: Path, semillas: Path, env: dict, pid: str, cliente: httpx.Client | None = None) -> dict:
    ps = proyectos.cargar_proyectos(semillas, d)
    if pid not in ps:
        raise KeyError(pid)
    p = ps[pid]
    tk = token(d, env, pid)
    out = []
    for i, rp in enumerate(p.repos):
        cadena = p.cadena if i == 0 else (proyectos.Rama(rp.rama_base, "dev"),)   # la cadena de D2 es la del repo principal
        filas = []
        for k in range(len(cadena)):
            f = _fila(cadena, k)
            f["pending"] = pendientes(rp.repo, cadena[k].nombre, cadena[k - 1].nombre, tk, cliente) if k else None
            f["next"] = cadena[k + 1].nombre if i == 0 and k + 1 < len(cadena) else None
            filas.append(f)
        out.append({"alias": rp.alias, "repo": rp.repo, "principal": i == 0, "configured": bool(p.ramas) and i == 0, "branches": filas})
    return {"project": pid, "repos": out}


def promover(d: Path, semillas: Path, env: dict, pid: str, cuerpo: dict, cliente: httpx.Client | None = None) -> dict:
    """Una persona promueve desde el panel: `authorized` es su confirmacion (la exige prod). Las reglas de D2 siguen
    mandando (p. ej. `pruebas` necesita checks que aqui no se corren)."""
    from . import entrega
    ps = proyectos.cargar_proyectos(semillas, d)
    if pid not in ps:
        raise KeyError(pid)
    desde = str((cuerpo or {}).get("from") or "").strip()
    if not desde or all(r.nombre != desde for r in ps[pid].cadena):
        raise ValueError("Unknown branch to promote from.")
    return entrega.promover(ps[pid], desde, token(d, env, pid), autorizado=bool(cuerpo.get("authorized")), cliente=cliente)
