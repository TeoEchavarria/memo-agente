"""Entrega: commit, push a `claude/*` y PR en BORRADOR. El agente nunca mergea por su cuenta ni despliega a produccion: mergear solo ocurre cuando
lo pides desde la interfaz (`mergear`) o si activaste `auto_merge` en el proyecto, y entonces solo despues de que valides el hilo."""
from __future__ import annotations

import re
import time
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


def promover_cadena(p: Proyecto, desde: str, token: str, worktree: Path | None = None, autorizado: bool = False,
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


_PR_URL = re.compile(r"^https://github\.com/([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)/pull/(\d+)/?$")


def partir_url(url_pr: str) -> tuple[str, int] | None:
    """`https://github.com/owner/repo/pull/3` -> (`owner/repo`, 3); None si no es un PR de GitHub."""
    m = _PR_URL.match(str(url_pr or "").strip())
    return (m.group(1), int(m.group(2))) if m else None


def _h(token: str) -> dict:
    return {"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28"}


def info_pr(url_pr: str, token: str, cliente: httpx.Client | None = None) -> dict:
    """{state: open | draft | merged | closed, base, head, sha, conflicts}; todo vacio si no se puede saber (sin token, red, permisos).
    `conflicts` = GitHub dice que el PR no se puede mergear por conflictos (`mergeable_state == dirty`); mientras GitHub lo calcula (`unknown`) es False."""
    vacio = {"state": "", "base": "", "head": "", "sha": "", "conflicts": False}
    ref = partir_url(url_pr)
    if not ref or not token:
        return vacio
    try:
        r = (cliente or httpx.Client(timeout=20)).get(f"{API}/repos/{ref[0]}/pulls/{ref[1]}", headers=_h(token))
    except httpx.HTTPError:
        return vacio
    if r.status_code != 200:
        return vacio
    d = r.json()
    estado = "merged" if d.get("merged") else "closed" if d.get("state") == "closed" else "draft" if d.get("draft") else "open"
    return {"state": estado, "base": (d.get("base") or {}).get("ref", ""), "head": (d.get("head") or {}).get("ref", ""),
            "sha": (d.get("head") or {}).get("sha", ""), "conflicts": estado in ("open", "draft") and d.get("mergeable_state") == "dirty"}


def checks_pr(url_pr: str, token: str, cliente: httpx.Client | None = None) -> dict:
    """Las comprobaciones del ultimo commit del PR, para saber de inmediato si se puede mergear:
    {state: pending | success | failure | none, pending, failed, total, conflicts, blocked}. `none` = no hay checks ni se pudo saber (se deja mergear)."""
    vacio = {"state": "none", "pending": 0, "failed": 0, "total": 0, "conflicts": False, "blocked": False}
    ref = partir_url(url_pr)
    if not ref or not token:
        return vacio
    c = cliente or httpx.Client(timeout=20)
    try:
        r = c.get(f"{API}/repos/{ref[0]}/pulls/{ref[1]}", headers=_h(token))
        if r.status_code != 200:
            return vacio
        pr = r.json()
        sha = (pr.get("head") or {}).get("sha", "")
        runs, estados = [], []
        if sha:
            a = c.get(f"{API}/repos/{ref[0]}/commits/{sha}/check-runs", headers=_h(token), params={"per_page": 50})
            runs = (a.json().get("check_runs") or []) if a.status_code == 200 else []
            b = c.get(f"{API}/repos/{ref[0]}/commits/{sha}/status", headers=_h(token))
            estados = (b.json().get("statuses") or []) if b.status_code == 200 else []
    except (httpx.HTTPError, ValueError):
        return vacio
    pend = sum(1 for x in runs if x.get("status") != "completed") + sum(1 for x in estados if x.get("state") == "pending")
    mal = sum(1 for x in runs if x.get("status") == "completed" and x.get("conclusion") in ("failure", "timed_out", "cancelled", "action_required")) \
        + sum(1 for x in estados if x.get("state") in ("failure", "error"))
    total = len(runs) + len(estados)
    estado = "failure" if mal else "pending" if pend else "success" if total else "none"
    return {"state": estado, "pending": pend, "failed": mal, "total": total, "conflicts": pr.get("mergeable_state") == "dirty",
            "blocked": pr.get("mergeable_state") == "blocked"}


# ------------------------------------------------------------------ workflows de GitHub Actions (pipelines por ambiente, docs/ambientes.md)
def lanzar_workflow(repo: str, workflow: str, ref: str, inputs: dict | None, token: str, cliente: httpx.Client | None = None) -> None:
    """Lanza un workflow con `workflow_dispatch` sobre la rama `ref`. Lanza ErrorGit con un motivo que se entiende (sin permiso, sin `workflow_dispatch`...)."""
    if not token:
        raise repos.ErrorGit("There is no GitHub token to start the workflow.")
    try:
        r = (cliente or httpx.Client(timeout=20)).post(f"{API}/repos/{repo}/actions/workflows/{workflow}/dispatches", headers=_h(token),
                                                       json={"ref": ref, **({"inputs": dict(inputs)} if inputs else {})})
    except httpx.HTTPError as e:
        raise repos.ErrorGit(f"Could not reach GitHub: {type(e).__name__}.") from None
    if r.status_code == 204:
        return
    motivo = {403: "the token cannot run workflows (it needs the `workflow` scope and write access to the repository)",
              404: f"{workflow} was not found on {ref}, or it has no `workflow_dispatch` trigger",
              422: "GitHub rejected the branch or the inputs"}.get(r.status_code, f"GitHub answered {r.status_code}")
    raise repos.ErrorGit(f"Could not start {workflow}: {motivo}.")


def estado_workflow(repo: str, workflow: str, rama: str, token: str, cliente: httpx.Client | None = None) -> dict:
    """El ultimo run de `workflow` en `rama`: {state: none | queued | running | success | failure, url, sha, id}. `none` = nunca corrio (o no se pudo saber)."""
    vacio = {"state": "none", "url": "", "sha": "", "id": 0}
    if not token:
        return vacio
    try:
        r = (cliente or httpx.Client(timeout=20)).get(f"{API}/repos/{repo}/actions/workflows/{workflow}/runs", headers=_h(token), params={"branch": rama, "per_page": 1})
    except httpx.HTTPError:
        return vacio
    if r.status_code != 200 or not (r.json().get("workflow_runs") or []):
        return vacio
    x = r.json()["workflow_runs"][0]
    if x.get("status") != "completed":
        estado = "running" if x.get("status") == "in_progress" else "queued"
    else:
        estado = "success" if x.get("conclusion") == "success" else "failure"
    return {"state": estado, "url": x.get("html_url", ""), "sha": x.get("head_sha", ""), "id": x.get("id", 0)}


def cabeza_de_rama(repo: str, rama: str, token: str, cliente: httpx.Client | None = None) -> str:
    """El sha del ultimo commit de una rama ("" si no se sabe)."""
    if not token:
        return ""
    try:
        r = (cliente or httpx.Client(timeout=20)).get(f"{API}/repos/{repo}/git/ref/heads/{rama}", headers=_h(token))
    except httpx.HTTPError:
        return ""
    return (r.json().get("object") or {}).get("sha", "") if r.status_code == 200 else ""


def requisito_ok(repo: str, workflow: str, rama: str, token: str, cliente: httpx.Client | None = None) -> tuple[bool, str, dict]:
    """¿Paso `workflow` sobre el ULTIMO commit de `rama`? (ok, motivo, run). Un run viejo (de otro commit) no vale: hay que volver a correrlo."""
    run = estado_workflow(repo, workflow, rama, token, cliente)
    if run["state"] == "none":
        return False, f"{workflow} has not run on {rama} yet", run
    if run["state"] in ("queued", "running"):
        return False, f"{workflow} is still running on {rama}", run
    if run["state"] == "failure":
        return False, f"{workflow} failed on {rama}", run
    cabeza = cabeza_de_rama(repo, rama, token, cliente)
    if cabeza and run["sha"] and cabeza != run["sha"]:
        return False, f"{workflow} passed on an older commit of {rama}: run it again", run
    return True, "", run


def estado_pr(url_pr: str, token: str, cliente: httpx.Client | None = None) -> str:
    """`open` | `draft` | `merged` | `closed`; vacio si no se puede saber."""
    return info_pr(url_pr, token, cliente)["state"]


def mergear(url_pr: str, repo_esperado: str, rama_base: str, token: str, cliente: httpx.Client | None = None, espera=time.sleep,
            rama_prod: str = "", solo_claude: bool = True, metodo: str = "squash", permitidas: tuple = ()) -> dict:
    """Acepta el PR: lo saca de borrador, hace merge (squash por defecto) y borra la rama si es `claude/*`. Solo mergea un PR de este repo, hacia la
    rama base (o, si se indica, la de produccion) y solo el commit que se reviso (`sha`). Con `solo_claude` (el merge automatico) ademas exige una
    rama `claude/*`; el merge manual desde la interfaz acepta cualquier rama del propio repo. Devuelve {merged, already, branch_deleted, sha}.
    Lanza ErrorGit con el motivo si GitHub no lo deja (conflictos, checks requeridos, permisos)."""
    ref = partir_url(url_pr)
    if not ref or ref[0].lower() != repo_esperado.lower():
        raise repos.ErrorGit("That pull request does not belong to this project's repository.")
    if not token:
        raise repos.ErrorGit("Save a GitHub token first: it is needed to merge.")
    c = cliente or httpx.Client(timeout=30)
    base = f"{API}/repos/{ref[0]}/pulls/{ref[1]}"
    try:
        r = c.get(base, headers=_h(token))
        if r.status_code != 200:
            raise repos.ErrorGit(f"GitHub answered {r.status_code} reading the pull request.")
        d = r.json()
        if d.get("merged"):
            return {"merged": True, "already": True, "branch_deleted": False, "sha": d.get("merge_commit_sha") or ""}
        if d.get("state") == "closed":
            raise repos.ErrorGit("The pull request was closed without merging.")
        rama = (d.get("head") or {}).get("ref", "")
        if ((d.get("head") or {}).get("repo") or {}).get("full_name", "").lower() != ref[0].lower():
            raise repos.ErrorGit("Only pull requests from a branch of this same repository can be merged from here (not forks).")
        if solo_claude and not rama.startswith("claude/"):
            raise repos.ErrorGit("Only pull requests from a claude/* branch can be merged automatically.")
        permitidas = {rama_base, rama_prod, *permitidas} - {""}
        if (d.get("base") or {}).get("ref") not in permitidas:
            raise repos.ErrorGit(f"The pull request does not target {' or '.join(sorted(permitidas))}.")
        if d.get("draft"):
            g = c.post(f"{API}/graphql", headers=_h(token), json={"query": "mutation($id:ID!){markPullRequestReadyForReview(input:{pullRequestId:$id}){pullRequest{isDraft}}}",
                                                                   "variables": {"id": d["node_id"]}})
            if g.status_code != 200 or g.json().get("errors"):
                raise repos.ErrorGit("GitHub would not take the pull request out of draft: " + str((g.json().get("errors") or [{}])[0].get("message", g.status_code))[:160])
            espera(2)                                                           # GitHub calcula si se puede mergear justo despues
        for intento in (1, 2):
            m = c.put(f"{base}/merge", headers=_h(token), json={"merge_method": metodo, "sha": (d.get("head") or {}).get("sha")})
            if m.status_code == 200:
                break
            if m.status_code == 405 and intento == 1 and d.get("draft"):
                espera(3)
                continue
            raise repos.ErrorGit(f"GitHub did not merge it ({m.status_code}): " + str(m.json().get("message", ""))[:200])
        borrada = rama.startswith("claude/") and c.delete(f"{API}/repos/{ref[0]}/git/refs/heads/{rama}", headers=_h(token)).status_code == 204
        return {"merged": True, "already": False, "branch_deleted": borrada, "sha": m.json().get("sha", "")}
    except httpx.HTTPError as e:
        raise repos.ErrorGit(f"Could not reach GitHub: {str(e)[:120]}") from None


def adelantados(repo: str, prod: str, dev: str, token: str, cliente: httpx.Client | None = None) -> int | None:
    """Cuantos commits tiene `dev` que `prod` aun no tiene (lo que se promoveria); None si no se puede saber."""
    if not token:
        return None
    try:
        r = (cliente or httpx.Client(timeout=20)).get(f"{API}/repos/{repo}/compare/{prod}...{dev}", headers=_h(token))
    except httpx.HTTPError:
        return None
    return int(r.json().get("ahead_by", 0)) if r.status_code == 200 else None


def promover(repo: str, dev: str, prod: str, token: str, cliente: httpx.Client | None = None, espera=time.sleep) -> dict:
    """Lleva `dev` a produccion: abre (o reutiliza) el PR dev -> prod y lo mergea con un merge commit (sin squash, para no reescribir el historial)
    y SIN borrar `dev`. Solo se llama cuando la persona lo autoriza desde la interfaz. Devuelve {number, url, merged}."""
    if not token:
        raise repos.ErrorGit("Save a GitHub token first: it is needed to promote.")
    c = cliente or httpx.Client(timeout=30)
    try:
        n = adelantados(repo, prod, dev, token, c)
        if n == 0:
            raise repos.ErrorGit(f"Nothing to promote: {prod} already has everything in {dev}.")
        owner = repo.split("/")[0]
        l = c.get(f"{API}/repos/{repo}/pulls", headers=_h(token), params={"head": f"{owner}:{dev}", "base": prod, "state": "open"})
        pr = l.json()[0] if l.status_code == 200 and l.json() else None
        if pr is None:
            r = c.post(f"{API}/repos/{repo}/pulls", headers=_h(token), json={"title": f"Promote {dev} to {prod}", "head": dev, "base": prod,
                                                                           "body": f"Promotes {n if n is not None else 'the'} commit(s) from `{dev}` to `{prod}`. Authorized from the memo-agente interface."})
            if r.status_code != 201:
                raise repos.ErrorGit(f"GitHub did not open the pull request ({r.status_code}): " + str(r.json().get("message", ""))[:200])
            pr = r.json()
            espera(2)                                                              # GitHub calcula si se puede mergear justo despues
        url = pr["html_url"]
    except httpx.HTTPError as e:
        raise repos.ErrorGit(f"Could not reach GitHub: {str(e)[:120]}") from None
    res = mergear(url, repo, prod, token, c, espera, solo_claude=False, metodo="merge")
    return {"number": pr["number"], "url": url, "merged": res["merged"]}
