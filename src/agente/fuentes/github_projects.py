"""GitHub Projects (v2) como fuente: los items del proyecto en el estado `listo` son la bandeja del agente.

Token: Projects v2 no admite fine-grained PAT de usuario. Hace falta un PAT *classic* con el scope `project` (o `gh auth refresh -s project`
para el token de `gh`), o, en una organizacion, un fine-grained con el permiso "Projects" en lectura y escritura. Se guarda en
Connections como "GitHub Projects"; si falta, se usa el token de GitHub general. Los items "draft" solo cambian de estado (no admiten comentarios)."""
from __future__ import annotations

import os
import re
import time

import httpx

from .base import ErrorFuente
from .tablero import FuenteTablero

API = "https://api.github.com/graphql"
FRAGMENTO = """id
        fieldValueByName(name: $campo) { ... on ProjectV2ItemFieldSingleSelectValue { name } }
        fieldValues(first: 20) { nodes { ... on ProjectV2ItemFieldIterationValue { title startDate duration } } }
        content { __typename
          ... on Issue { id number title body url state stateReason repository { nameWithOwner } assignees(first: 5) { nodes { login } } author { login }
                         labels(first: 20) { nodes { name } } parent { id } subIssuesSummary { total completed }
                         comments(last: 30) { nodes { id body createdAt author { login } } } }
          ... on PullRequest { id number title body url repository { nameWithOwner } assignees(first: 5) { nodes { login } } author { login }
                               labels(first: 20) { nodes { name } } comments(last: 30) { nodes { id body createdAt author { login } } } }
          ... on DraftIssue { title body assignees(first: 5) { nodes { login } } creator { login } } }"""
Q_ITEMS = """query($owner: String!, $numero: Int!, $campo: String!, $despues: String) {
  %s(login: $owner) { projectV2(number: $numero) { id
    fields(first: 40) { nodes { ... on ProjectV2SingleSelectField { id name options { id name } } } }
    items(first: 50, after: $despues) { pageInfo { hasNextPage endCursor } nodes { %s } } } } }"""
M_ESTADO = """mutation($proyecto: ID!, $item: ID!, $campo: ID!, $opcion: String!) {
  updateProjectV2ItemFieldValue(input: {projectId: $proyecto, itemId: $item, fieldId: $campo, value: {singleSelectOptionId: $opcion}}) { projectV2Item { id } } }"""
M_ANADIR_ITEM = """mutation($proyecto: ID!, $contenido: ID!) { addProjectV2ItemById(input: {projectId: $proyecto, contentId: $contenido}) { item { id } } }"""
M_SUB_ISSUE = """mutation($padre: ID!, $hijo: ID!) { addSubIssue(input: {issueId: $padre, subIssueId: $hijo}) { subIssue { id } } }"""
M_BORRAR_ISSUE = """mutation($id: ID!) { deleteIssue(input: {issueId: $id}) { clientMutationId } }"""
M_COMENTARIO = """mutation($id: ID!, $texto: String!) { addComment(input: {subjectId: $id, body: $texto}) { commentEdge { node { id } } } }"""


def _iteracion(n: dict) -> dict | None:
    """Valor del campo Iteration del item (D3). None si el tablero no tiene ese campo o el item no lo tiene asignado."""
    v = next((x for x in ((n.get("fieldValues") or {}).get("nodes") or []) if x and x.get("title")), None)
    return {"titulo": v["title"], "inicio": v.get("startDate"), "dias": v.get("duration")} if v else None


class GithubProjectsFuente(FuenteTablero):
    tipo = "github_projects"
    etiqueta = "GitHub Projects"
    prefijo = "gh-"
    con_dueno = True                                           # owner = primer assignee (C2)

    def __init__(self, cfg, spec: dict, local, cliente: httpx.Client | None = None):
        super().__init__(cfg, spec, local)
        self.owner = str(spec.get("owner", ""))
        self.numero = int(spec.get("numero") or 0)
        self.es_org = str(spec.get("tipo_owner", "user")).lower().startswith("org")
        self.campo = str(spec.get("campo_estado") or "Status")
        self.http = cliente or httpx.Client(timeout=30)
        self._meta: dict = {}                                  # id del proyecto, id del campo y opciones (se leen con los items)

    def _token(self) -> str:
        from .. import secretos
        g = secretos.leer(self.cfg.ajustes_dir)
        return (g.get("ghprojects") or {}).get("token") or (g.get("github") or {}).get("token") or os.environ.get("GITHUB_PROJECTS_TOKEN") or os.environ.get("GITHUB_TOKEN", "")

    def _configurado(self) -> str | None:
        if not self.owner or not self.numero:
            return "Set the project owner and number."
        return None if self._token() else "Add a GitHub token with the `project` scope in Connections."

    def _gql(self, consulta: str, **variables) -> dict:
        tk = self._token()
        if not tk:
            raise ErrorFuente("No GitHub token with the `project` scope. Add one in Connections.")
        r = self.http.post(API, json={"query": consulta, "variables": variables}, headers={"Authorization": f"Bearer {tk}", "GraphQL-Features": "sub_issues"})
        if r.status_code == 401:
            raise ErrorFuente("GitHub rejected the token (401).")
        if r.status_code >= 400:
            raise ErrorFuente(f"GitHub error {r.status_code}: {r.text[:160]}")
        d = r.json()
        if d.get("errors"):
            msg = "; ".join(str(e.get("message", "")) for e in d["errors"])[:240]
            raise ErrorFuente(msg + (" (does the token have the `project` scope?)" if "scope" in msg.lower() or "resource" in msg.lower() else ""))
        return d["data"]

    def _items(self) -> list[dict]:
        out, despues, consulta = [], None, Q_ITEMS % ("organization" if self.es_org else "user", FRAGMENTO)
        while True:
            d = self._gql(consulta, owner=self.owner, numero=self.numero, campo=self.campo, despues=despues)
            raiz = d.get("organization" if self.es_org else "user") or {}
            proy = raiz.get("projectV2")
            if not proy:
                raise ErrorFuente(f"Project {self.owner}/#{self.numero} not found or not visible to this token.")
            campo = next((f for f in proy["fields"]["nodes"] if f and f.get("name") == self.campo), None)
            self._meta = {"proyecto": proy["id"], "campo": campo["id"] if campo else None, "opciones": {o["name"].lower(): o["id"] for o in (campo or {}).get("options", [])},
                          "nombres": [o["name"] for o in (campo or {}).get("options", [])]}
            for n in proy["items"]["nodes"]:
                c = n.get("content") or {}
                out.append({"key": n["id"], "titulo": c.get("title") or "", "cuerpo": c.get("body") or "", "url": c.get("url"), "repo": (c.get("repository") or {}).get("nameWithOwner"),
                            "estado": (n.get("fieldValueByName") or {}).get("name"), "contenido": c.get("id"), "tipo_contenido": c.get("__typename"),
                            "padre": (c.get("parent") or {}).get("id"), "hijos": (c.get("subIssuesSummary") or {}).get("total", 0), "hijos_hechos": (c.get("subIssuesSummary") or {}).get("completed", 0),
                            "asignados": [str(a["login"]).lower() for a in (c.get("assignees") or {}).get("nodes", []) if a and a.get("login")],
                            "etiquetas": [str(x["name"]).lower() for x in (c.get("labels") or {}).get("nodes", []) if x and x.get("name")],
                            "iteracion": _iteracion(n),
                            "cerrado": c.get("__typename") == "Issue" and c.get("state") == "CLOSED", "razon_cierre": (c.get("stateReason") or "").lower() or None,
                            "autor": ((c.get("author") or c.get("creator")) or {}).get("login"),
                            "comentarios": [{"id": x["id"], "autor": (x.get("author") or {}).get("login"), "texto": x["body"], "creado": x["createdAt"]}
                                            for x in (c.get("comments") or {}).get("nodes", [])]})
            if not proy["items"]["pageInfo"]["hasNextPage"]:
                return out
            despues = proy["items"]["pageInfo"]["endCursor"]

    def _lista_estados(self) -> list[str]:
        """Los estados reales del campo de estado del proyecto, en el orden del tablero."""
        return self._meta.get("nombres") or super()._lista_estados()

    def _item(self, tarea: dict) -> dict | None:
        return next((i for i in self._items() if i["key"] == tarea["key"]), None)

    def _mover(self, tarea: dict, estado: str) -> None:
        if not self._meta:
            self._items()
        opcion = self._meta.get("opciones", {}).get(estado.lower())
        if not (self._meta.get("campo") and opcion):
            raise ErrorFuente(f"The project has no '{estado}' option in the {self.campo} field.")
        self._gql(M_ESTADO, proyecto=self._meta["proyecto"], item=tarea["key"], campo=self._meta["campo"], opcion=opcion)

    # ------------------------------------------------------------ issues (REST): cerrar y reabrir
    def _rest(self, metodo: str, ruta: str, **kw) -> httpx.Response:
        tk = self._token()
        if not tk:
            raise ErrorFuente("No GitHub token. Add one in Connections.")
        try:
            r = self.http.request(metodo, "https://api.github.com" + ruta, headers={"Authorization": f"Bearer {tk}", "Accept": "application/vnd.github+json",
                                                                                     "X-GitHub-Api-Version": "2022-11-28"}, **kw)
        except httpx.HTTPError as e:
            raise ErrorFuente(f"Could not reach GitHub: {type(e).__name__}.") from None
        if r.status_code == 401:
            raise ErrorFuente("GitHub rejected the token (401).")
        if r.status_code == 403:
            raise ErrorFuente("GitHub refused: the token needs write access to the repository (403).")
        if r.status_code == 404:
            raise ErrorFuente("GitHub could not find that issue (404): it may have been deleted, or the token cannot see the repository.")
        if r.status_code >= 400:
            raise ErrorFuente(f"GitHub error {r.status_code}: {r.text[:160]}")
        return r

    @staticmethod
    def _ref_issue(tarea: dict) -> tuple[str, int]:
        m = re.search(r"github\.com/([^/]+/[^/]+)/issues/(\d+)", str(tarea.get("url") or ""))
        if not m:
            raise ErrorFuente("This item is not a GitHub issue (a draft or a pull request cannot be closed here).")
        return m.group(1), int(m.group(2))

    def _estado_issue(self, tarea: dict, cerrado: bool) -> None:
        """Cierra (`completed`) o reabre el issue: un ticket solo esta COMPLETO cuando esta cerrado; `Done` en el tablero es solo que el agente termino."""
        repo, n = self._ref_issue(tarea)
        self._rest("PATCH", f"/repos/{repo}/issues/{n}", json={"state": "closed", "state_reason": "completed"} if cerrado else {"state": "open", "state_reason": "reopened"})

    def _subir_adjunto(self, tarea: dict, nombre: str, datos: bytes) -> dict:
        """Sube un adjunto a la rama `memo-adjuntos` del repo del issue (se crea desde la rama por defecto; NUNCA se escribe en la de entrada) y devuelve sus enlaces."""
        import base64
        from .. import adjuntos
        repo, n = self._ref_issue(tarea)
        info = self._rest("GET", f"/repos/{repo}").json()
        r = self.http.request("GET", f"https://api.github.com/repos/{repo}/git/ref/heads/{adjuntos.RAMA}", headers=self._cab_rest())
        if r.status_code == 404:                                           # primera vez: nace del ultimo commit de la rama por defecto
            base = self._rest("GET", f"/repos/{repo}/git/ref/heads/{info.get('default_branch', 'main')}").json()["object"]["sha"]
            self._rest("POST", f"/repos/{repo}/git/refs", json={"ref": f"refs/heads/{adjuntos.RAMA}", "sha": base})
        elif r.status_code >= 400:
            raise ErrorFuente(f"GitHub error {r.status_code} reading the attachments branch.")
        ruta = f"{adjuntos.CARPETA}/{n}/{time.strftime('%Y%m%d-%H%M%S', time.gmtime())}-{nombre}"
        self._rest("PUT", f"/repos/{repo}/contents/{ruta}", json={"message": f"memo-agente: attachment for #{n}", "branch": adjuntos.RAMA,
                                                                  "content": base64.b64encode(datos).decode()})
        return {"nombre": nombre, "html": f"https://github.com/{repo}/blob/{adjuntos.RAMA}/{ruta}", "raw": f"https://github.com/{repo}/raw/{adjuntos.RAMA}/{ruta}",
                "publico": not info.get("private", False)}

    # ------------------------------------------------------------ crear / editar / eliminar issues
    def crear_ticket(self, repo: str, titulo: str, cuerpo: str, estado: str, padre: str | None = None) -> dict:
        """Un issue nuevo en `repo`, agregado al tablero en `estado` (Backlog o Ready = al agente ya) y, si hay `padre` (id del contenido de la epica), como su sub-issue."""
        if not self._meta:
            self._items()
        r = self._rest("POST", f"/repos/{repo}/issues", json={"title": titulo, "body": cuerpo}).json()
        try:
            item = self._gql(M_ANADIR_ITEM, proyecto=self._meta["proyecto"], contenido=r["node_id"])["addProjectV2ItemById"]["item"]["id"]
            self._mover({"key": item}, estado)
            if padre:
                self._gql(M_SUB_ISSUE, padre=padre, hijo=r["node_id"])
        except ErrorFuente as e:                               # el issue ya existe: se dice que quedo a medias en vez de ocultarlo
            raise ErrorFuente(f"The issue #{r['number']} was created, but it could not be fully set up on the board: {e}") from None
        return {"id": self._tid(item), "number": r["number"], "url": r["html_url"]}

    def editar_ticket(self, tarea_id: str, titulo: str, cuerpo: str) -> None:
        t = self.almacen.get(tarea_id)
        if t is None:
            raise KeyError(tarea_id)
        repo, n = self._ref_issue(t)
        self._rest("PATCH", f"/repos/{repo}/issues/{n}", json={"title": titulo, "body": cuerpo})

    def cuerpo_ticket(self, tarea_id: str) -> dict:
        """El titulo y la descripcion COMPLETOS del issue, leidos ahora (el almacen los guarda recortados): lo que se edita nunca se trunca sin querer."""
        t = self.almacen.get(tarea_id)
        if t is None:
            raise KeyError(tarea_id)
        repo, n = self._ref_issue(t)
        r = self._rest("GET", f"/repos/{repo}/issues/{n}").json()
        return {"title": r.get("title") or "", "body": r.get("body") or ""}

    def eliminar_ticket(self, tarea_id: str) -> None:
        """Borra el issue de GitHub PARA SIEMPRE (con sus comentarios). Necesita ser admin del repositorio."""
        t = self.almacen.get(tarea_id)
        if t is None:
            raise KeyError(tarea_id)
        if not t.get("contenido"):
            raise ErrorFuente("This item is not a GitHub issue.")
        self._ref_issue(t)
        try:
            self._gql(M_BORRAR_ISSUE, id=t["contenido"])
        except ErrorFuente as e:
            if "permission" in str(e).lower() or "admin" in str(e).lower() or "not accessible" in str(e).lower() or "resource" in str(e).lower():
                raise ErrorFuente("GitHub does not let this token delete issues: it must belong to an admin of the repository.") from None
            raise

    def _cab_rest(self) -> dict:
        return {"Authorization": f"Bearer {self._token()}", "Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28"}

    def _repo_privado(self, tarea: dict) -> bool:
        repo, _ = self._ref_issue(tarea)
        return bool(self._rest("GET", f"/repos/{repo}").json().get("private", False))

    def _comentar(self, tarea: dict, texto: str) -> None:
        it = self._item(tarea)
        if not it or not it.get("contenido") or it.get("tipo_contenido") == "DraftIssue":
            return                                              # un draft no admite comentarios: solo cambia de estado
        self._gql(M_COMENTARIO, id=it["contenido"], texto=texto[:60000])
