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


def autoria(owner: str | None, equipo: str | None = None, leads: list[str] | None = None, ticket: str = "") -> dict:
    """C7: quien pidio el trabajo, dicho de tres formas porque el PR lo abre el token del bot.
    `linea` va en el cuerpo del PR y en el hilo, `revisores` se piden en GitHub y `trailer` va en el commit."""
    owner = (owner or "").strip().lstrip("@").lower() or None
    leads = [x for x in (leads or []) if x]
    if owner:
        linea = f"Pedido por: @{owner}"
        revisores = [owner]
        trailer = f"Requested-by: {owner} <{owner}@users.noreply.github.com>"
    else:
        linea = f"Pedido por: leads de {equipo}" if equipo and leads else "Pedido por: (sin dueño)"
        revisores, trailer = [], ""
    for l in leads:                         # si el owner no valida (C2), revisan los lead
        if l not in revisores and not owner:
            revisores.append(l)
    if ticket:
        linea += f" · ticket {ticket}"
    return {"linea": linea, "revisores": revisores, "trailer": trailer}


def pedir_revision(p: Proyecto, url_pr: str, revisores: list[str], token: str, cliente: httpx.Client | None = None) -> bool:
    """Pide revision a `revisores`. Nunca falla la entrega: GitHub rechaza (422) a quien no es colaborador o abrio el PR."""
    numero = url_pr.rstrip("/").rsplit("/", 1)[-1]
    if not token or not revisores or not numero.isdigit():
        return False
    c = cliente or httpx.Client(timeout=30)
    try:
        r = c.post(f"{API}/repos/{p.repo}/pulls/{numero}/requested_reviewers", json={"reviewers": revisores[:10]},
                   headers={"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28"})
        return r.status_code in (200, 201)
    except httpx.HTTPError:
        return False


def entregar(worktree: Path, p: Proyecto, rama: str, titulo: str, cuerpo: str, token: str,
             cliente: httpx.Client | None = None, aut: dict | None = None) -> dict:
    """Commit + push + PR borrador. Sin token se queda en commit local y lo dice. Devuelve {rama, pr, empujado}.
    Con `aut` (de `autoria`): la linea `Pedido por` encabeza el cuerpo, el commit lleva el trailer y se piden revisores."""
    if aut and aut.get("linea") and aut["linea"] not in cuerpo:
        cuerpo = f"{aut['linea']}\n\n{cuerpo}"
    repos.confirmar(worktree, titulo, (aut or {}).get("trailer", ""))
    if not token:
        return {"rama": rama, "pr": "", "empujado": False}
    repos.empujar(worktree, rama, token)
    url = abrir_pr(p, rama, titulo, cuerpo, token, cliente)
    if aut and aut.get("revisores"):
        pedir_revision(p, url, aut["revisores"], token, cliente)
    return {"rama": rama, "pr": url, "empujado": True}


def promover(p: Proyecto, desde: str, token: str, worktree: Path | None = None, autorizado: bool = False,
             comprobar=None, cliente: httpx.Client | None = None) -> dict:
    """Promueve `desde` a la rama siguiente segun las reglas de su ambiente (D2). Un ambiente `pruebas` corre antes los
    comandos `validar` en `worktree`; la ultima rama (prod) solo con `autorizado=True`. El motivo queda en el evento.
    Devuelve {promovida, motivo, hacia}."""
    from . import eventos, proyectos, validacion
    destino = proyectos.siguiente(p, desde)
    origen = next((r for r in p.cadena if r.nombre == desde), None)
    checks_ok: bool | None = None
    if origen is not None and destino is not None and (origen.ambiente == "pruebas" or destino.auto_validate):
        if worktree is not None:
            res = (comprobar or validacion.comprobar)(worktree, p)
            checks_ok = res.ok
            if not res.ok:
                eventos.emitir("validacion", f"Checks failed on {desde}: {res.resumen()[:300]}", recurso=desde)
    ok, motivo = proyectos.puede_promover(p, desde, checks_ok, autorizado)
    hacia = destino.nombre if destino else ""
    if ok and token:
        c = cliente or httpx.Client(timeout=30)
        try:
            r = c.post(f"{API}/repos/{p.repo}/merges", json={"base": hacia, "head": desde, "commit_message": f"Promote {desde} -> {hacia}"},
                       headers={"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28"})
            ok = r.status_code in (201, 204)
            if not ok:
                motivo = f"GitHub rejected the merge {desde} -> {hacia} ({r.status_code})"
        except httpx.HTTPError as e:
            ok, motivo = False, f"GitHub rejected the merge: {str(e)[:200]}"
    elif ok:
        ok, motivo = False, "no GitHub token, nothing was promoted"
    eventos.emitir("promocion", ("Promoted: " if ok else "Not promoted: ") + motivo, recurso=hacia or desde)
    return {"promovida": ok, "motivo": motivo, "hacia": hacia}


def actualizar_cuerpo(p: Proyecto, url_pr: str, cuerpo: str, token: str, cliente: httpx.Client | None = None) -> bool:
    """Reescribe la descripcion de un PR (para enlazar los PR de los demas repos). True si GitHub lo acepto."""
    numero = url_pr.rstrip("/").rsplit("/", 1)[-1]
    if not token or not numero.isdigit():
        return False
    c = cliente or httpx.Client(timeout=30)
    r = c.patch(f"{API}/repos/{p.repo}/pulls/{numero}", json={"body": cuerpo[:60000]},
                headers={"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28"})
    return r.status_code == 200
