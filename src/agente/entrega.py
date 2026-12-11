"""Entrega: commit, push a `claude/*` y PR en BORRADOR. Nunca mergea ni despliega a produccion."""
from __future__ import annotations

from pathlib import Path

import httpx

from . import repos
from .proyectos import Proyecto

API = "https://api.github.com"


def abrir_pr(p: Proyecto, rama: str, titulo: str, cuerpo: str, token: str, cliente: httpx.Client | None = None) -> str:
    """Devuelve la URL del PR en borrador (si ya existe uno para la rama, la de ese). Lanza ErrorGit si GitHub rechaza."""
    c = cliente or httpx.Client(timeout=30)
    h = {"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28"}
    owner = p.repo.split("/")[0]
    try:
        r = c.post(f"{API}/repos/{p.repo}/pulls", headers=h,
                   json={"title": titulo[:200], "head": rama, "base": p.rama_base, "body": cuerpo[:60000], "draft": True})
        if r.status_code == 422:        # ya hay un PR de esa rama: se reutiliza
            l = c.get(f"{API}/repos/{p.repo}/pulls", headers=h, params={"head": f"{owner}:{rama}", "state": "open"})
            if l.status_code == 200 and l.json():
                return l.json()[0]["html_url"]
        r.raise_for_status()
        return r.json()["html_url"]
    except httpx.HTTPError as e:
        raise repos.ErrorGit(f"GitHub rejected the pull request: {str(e)[:200]}") from None


def entregar(worktree: Path, p: Proyecto, rama: str, titulo: str, cuerpo: str, token: str,
             cliente: httpx.Client | None = None) -> dict:
    """Commit + push + PR borrador. Sin token se queda en commit local y lo dice. Devuelve {rama, pr, empujado}."""
    repos.confirmar(worktree, titulo)
    if not token:
        return {"rama": rama, "pr": "", "empujado": False}
    repos.empujar(worktree, rama, token)
    return {"rama": rama, "pr": abrir_pr(p, rama, titulo, cuerpo, token, cliente), "empujado": True}


def actualizar_cuerpo(p: Proyecto, url_pr: str, cuerpo: str, token: str, cliente: httpx.Client | None = None) -> bool:
    """Reescribe la descripcion de un PR (para enlazar los PR de los demas repos). True si GitHub lo acepto."""
    numero = url_pr.rstrip("/").rsplit("/", 1)[-1]
    if not token or not numero.isdigit():
        return False
    c = cliente or httpx.Client(timeout=30)
    r = c.patch(f"{API}/repos/{p.repo}/pulls/{numero}", json={"body": cuerpo[:60000]},
                headers={"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28"})
    return r.status_code == 200
