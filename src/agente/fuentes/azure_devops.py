"""Azure DevOps (Boards) como fuente: los work items en el estado `listo` son la bandeja del agente.

Auth: PAT con el scope Work Items (lectura y escritura), en Connections como "Azure DevOps". Los estados dependen del proceso del proyecto
(Basic: To Do / Doing / Done; Agile: New / Active / Closed): se configuran en `estados` y un estado vacio no mueve el item.
El repo de un work item sale de una etiqueta `repo:<alias>` (o de `repo_defecto`); el proyecto del agente, de `proyecto`.
NOTA: probado solo con una API simulada. Verificar el api-version de comentarios (`7.1-preview.4`) contra tu organizacion."""
from __future__ import annotations

import base64
import os

import httpx

from .base import ErrorFuente
from .tablero import FuenteTablero

ESTADOS = {"listo": "To Do", "en_curso": "Doing", "pregunta": "", "revision": "", "hecho": "Done"}
V = "7.1"
V_COMENTARIOS = "7.1-preview.4"


class AzureDevopsFuente(FuenteTablero):
    tipo = "azure_devops"
    etiqueta = "Azure DevOps"
    prefijo = "ado-"
    marca = "[memo-agente]"

    def __init__(self, cfg, spec: dict, local, cliente: httpx.Client | None = None):
        spec = {**spec, "estados": {**ESTADOS, **(spec.get("estados") or {})}}
        super().__init__(cfg, spec, local)
        self.estados = {**ESTADOS, **{k: str(v) for k, v in spec["estados"].items() if k in ESTADOS}}
        self.org = str(spec.get("organizacion", ""))
        self.proyecto = str(spec.get("proyecto", ""))
        self.wiql = str(spec.get("wiql") or "")
        self.http = cliente or httpx.Client(timeout=30)

    def _token(self) -> str:
        from .. import secretos
        return (secretos.leer(self.cfg.ajustes_dir).get("azure") or {}).get("token") or os.environ.get("AZURE_DEVOPS_TOKEN", "")

    def _configurado(self) -> str | None:
        if not self.org or not self.proyecto:
            return "Set the Azure DevOps organization and project."
        return None if self._token() else "Add an Azure DevOps personal access token in Connections."

    def _req(self, metodo: str, ruta: str, version: str = V, **kw):
        tk = self._token()
        if not tk:
            raise ErrorFuente("No Azure DevOps token. Add one in Connections.")
        cab = {"Authorization": "Basic " + base64.b64encode(f":{tk}".encode()).decode(), **kw.pop("headers", {})}
        r = self.http.request(metodo, f"https://dev.azure.com/{self.org}/{self.proyecto}/_apis{ruta}", params={"api-version": version, **kw.pop("params", {})}, headers=cab, **kw)
        if r.status_code in (401, 203):
            raise ErrorFuente("Azure DevOps rejected the token (401): it may be expired or lack the Work Items scope.")
        if r.status_code == 403:
            raise ErrorFuente("Azure DevOps refused access (403): the token needs Work Items read and write.")
        if r.status_code >= 400:
            raise ErrorFuente(f"Azure DevOps error {r.status_code}: {r.text[:160]}")
        return r.json() if r.content else {}

    def _consulta(self) -> str:
        if self.wiql:
            return self.wiql
        nombres = ", ".join("'" + n.replace("'", "''") + "'" for n in dict.fromkeys(v for k, v in self.estados.items() if v))
        return f"SELECT [System.Id] FROM WorkItems WHERE [System.TeamProject] = @project AND [System.State] IN ({nombres}) ORDER BY [System.ChangedDate] DESC"

    def _items(self) -> list[dict]:
        ids = [w["id"] for w in self._req("POST", "/wit/wiql", json={"query": self._consulta()}).get("workItems", [])][:200]
        out = []
        for i in range(0, len(ids), 100):
            lote = ids[i:i + 100]
            for w in self._req("GET", "/wit/workitems", params={"ids": ",".join(map(str, lote)), "$expand": "none"}).get("value", []):
                f = w.get("fields", {})
                etiquetas = [x.strip() for x in str(f.get("System.Tags", "")).split(";") if x.strip()]
                alias = next((x.split(":", 1)[1].strip().lower() for x in etiquetas if x.lower().startswith("repo:")), "") or str(self.spec.get("repo_defecto") or "")
                etiqueta = (f"[{self.spec['proyecto_agente']}]" + (f"[{alias}]" if alias else "")) if self.spec.get("proyecto_agente") else ""
                out.append({"key": str(w["id"]), "titulo": f.get("System.Title", ""), "cuerpo": _texto(f.get("System.Description", "")), "estado": f.get("System.State"),
                            "url": (w.get("_links") or {}).get("html", {}).get("href") or w.get("url"), "repo": None, "etiqueta": etiqueta, "comentarios": None,
                            "contenido": str(w["id"]), "padre": str(f["System.Parent"]) if f.get("System.Parent") else None,
                            "iteracion": {"titulo": f["System.IterationPath"], "inicio": None, "dias": None} if f.get("System.IterationPath") else None})
        return out

    def _comentarios(self, key) -> list[dict]:
        try:
            d = self._req("GET", f"/wit/workItems/{key}/comments", version=V_COMENTARIOS)
        except ErrorFuente:
            return []
        return [{"id": str(c.get("id")), "autor": (c.get("createdBy") or {}).get("uniqueName"), "texto": _texto(c.get("text", "")), "creado": c.get("createdDate", "")}
                for c in d.get("comments", [])]

    def _mover(self, tarea: dict, estado: str) -> None:
        self._req("PATCH", f"/wit/workitems/{tarea['key']}", json=[{"op": "add", "path": "/fields/System.State", "value": estado}],
                  headers={"Content-Type": "application/json-patch+json"})

    def _comentar(self, tarea: dict, texto: str) -> None:
        self._req("POST", f"/wit/workItems/{tarea['key']}/comments", version=V_COMENTARIOS, json={"text": texto[:30000]})


def _texto(html: str) -> str:
    import re
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html or "")).strip()
