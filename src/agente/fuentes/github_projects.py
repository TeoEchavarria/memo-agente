"""GitHub Projects (v2) como fuente: los items del proyecto en el estado `listo` son la bandeja del agente.

Token: Projects v2 no admite fine-grained PAT de usuario. Hace falta un PAT *classic* con el scope `project` (o `gh auth refresh -s project`
para el token de `gh`), o, en una organizacion, un fine-grained con el permiso "Projects" en lectura y escritura. Se guarda en
Connections como "GitHub Projects"; si falta, se usa el token de GitHub general. Los items "draft" solo cambian de estado (no admiten comentarios)."""
from __future__ import annotations

import os

import httpx

from .base import ErrorFuente
from .tablero import FuenteTablero

API = "https://api.github.com/graphql"
FRAGMENTO = """id
        fieldValueByName(name: $campo) { ... on ProjectV2ItemFieldSingleSelectValue { name } }
        fieldValues(first: 20) { nodes { ... on ProjectV2ItemFieldIterationValue { title startDate duration } } }
        content { __typename
          ... on Issue { id number title body url repository { nameWithOwner } parent { id } subIssuesSummary { total completed } assignees(first: 5) { nodes { login } } author { login }
                         comments(last: 30) { nodes { id body createdAt author { login } } } }
          ... on PullRequest { id number title body url repository { nameWithOwner } assignees(first: 5) { nodes { login } } author { login }
                               comments(last: 30) { nodes { id body createdAt author { login } } } }
          ... on DraftIssue { title body assignees(first: 5) { nodes { login } } creator { login } } }"""
Q_ITEMS = """query($owner: String!, $numero: Int!, $campo: String!, $despues: String) {
  %s(login: $owner) { projectV2(number: $numero) { id
    fields(first: 40) { nodes { ... on ProjectV2SingleSelectField { id name options { id name } } } }
    items(first: 50, after: $despues) { pageInfo { hasNextPage endCursor } nodes { %s } } } } }"""
M_ESTADO = """mutation($proyecto: ID!, $item: ID!, $campo: ID!, $opcion: String!) {
  updateProjectV2ItemFieldValue(input: {projectId: $proyecto, itemId: $item, fieldId: $campo, value: {singleSelectOptionId: $opcion}}) { projectV2Item { id } } }"""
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
                            "iteracion": _iteracion(n), "padre": (c.get("parent") or {}).get("id"),
                            "hijos": (c.get("subIssuesSummary") or {}).get("total"), "hijos_hechos": (c.get("subIssuesSummary") or {}).get("completed"),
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

    def _comentar(self, tarea: dict, texto: str) -> None:
        it = self._item(tarea)
        if not it or not it.get("contenido") or it.get("tipo_contenido") == "DraftIssue":
            return                                              # un draft no admite comentarios: solo cambia de estado
        self._gql(M_COMENTARIO, id=it["contenido"], texto=texto[:60000])
