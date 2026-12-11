"""Lista los repos de GitHub a los que llega un token, para elegirlos al agregar un proyecto (en vez de teclear owner/name)."""
from __future__ import annotations

import httpx

API = "https://api.github.com"
PAGINAS = 3          # 300 repos mas recientes: de sobra para elegir; el resto se teclea


def listar(token: str, q: str = "", cliente: httpx.Client | None = None) -> list[dict]:
    """Repos ordenados por actividad reciente, filtrados por `q`. Lanza httpx.HTTPError si GitHub rechaza el token."""
    c = cliente or httpx.Client(timeout=20)
    h = {"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28"}
    out: list[dict] = []
    for pagina in range(1, PAGINAS + 1):
        r = c.get(f"{API}/user/repos", headers=h, params={"per_page": 100, "page": pagina, "sort": "pushed",
                                                          "affiliation": "owner,collaborator,organization_member"})
        r.raise_for_status()
        lote = r.json()
        for x in lote:
            if x.get("archived") or x.get("disabled"):
                continue
            out.append({"full_name": x["full_name"], "default_branch": x.get("default_branch") or "main", "private": bool(x.get("private")),
                        "description": (x.get("description") or "")[:120], "can_push": bool((x.get("permissions") or {}).get("push")),
                        "pushed_at": (x.get("pushed_at") or "")[:10]})
        if len(lote) < 100:
            break
    q = q.strip().lower()
    return [x for x in out if q in x["full_name"].lower() or q in x["description"].lower()] if q else out


def descubrir_proyecto(pid: str, token: str, cliente: httpx.Client | None = None) -> dict | None:
    """Agrupa tus repos cuyo nombre es `pid` o empieza por `pid-` (fime, fime-backend) en el cuerpo de un proyecto nuevo.
    Solo cuenta los que el token puede escribir. None si no hay ninguno. El de nombre exacto va primero (repo por defecto)."""
    from .proyectos import _alias_por_defecto
    hallados = [x for x in listar(token, cliente=cliente) if x["can_push"] and (lambda n: n == pid or n.startswith(pid + "-"))(x["full_name"].split("/")[1].lower())]
    if not hallados:
        return None
    hallados.sort(key=lambda x: (x["full_name"].split("/")[1].lower() != pid, x["full_name"].lower()))
    return {"repos": [{"alias": pid if i == 0 else _alias_por_defecto(x["full_name"], pid), "repo": x["full_name"], "rama_base": x["default_branch"]}
                      for i, x in enumerate(hallados[:8])]}
