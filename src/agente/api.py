"""Cliente de la API de Memo (`/api/claude`). Es lo unico con lo que habla el agente."""
from __future__ import annotations

import httpx


class TopeAgotado(Exception):
    """El servidor nego la corrida: tope por hora/dia alcanzado o agente pausado."""


class MemoAPI:
    def __init__(self, url: str, token: str = "", cliente: httpx.Client | None = None):
        headers = {"Authorization": f"Bearer {token}"} if token else {}
        self.c = cliente or httpx.Client(base_url=url, headers=headers, timeout=60)

    def _req(self, metodo: str, ruta: str, **kw):
        r = self.c.request(metodo, "/api/claude" + ruta, **kw)
        if r.status_code == 429:
            raise TopeAgotado(r.json().get("detail", "tope alcanzado"))
        r.raise_for_status()
        return r.json() if r.content else None

    # --- trabajo
    def pendientes(self) -> list[dict]:
        return self._req("GET", "/agente/pendientes")["items"]

    def pedido(self) -> bool:
        return bool(self._req("GET", "/agente/pedido")["pedido"])

    def resultado(self, tarea_id: str, cuerpo: dict) -> dict:
        return self._req("POST", f"/agente/tareas/{tarea_id}/resultado", json=cuerpo)

    # --- corridas y tope
    def config(self) -> dict:
        return self._req("GET", "/config")

    def iniciar_corrida(self, disparador: str) -> dict:
        return self._req("POST", "/agente/corridas", json={"disparador": disparador})

    def cerrar_corrida(self, corrida_id: str, **datos) -> None:
        self._req("POST", f"/agente/corridas/{corrida_id}/fin", json=datos)

    # --- memoria compartida
    def memoria(self) -> list[dict]:
        return self._req("GET", "/memoria", params={"contenido": "true"})["items"]

    def memoria_guardar(self, ruta: str, contenido: str, version: int | None) -> dict:
        return self._req("PUT", f"/memoria/{ruta}", json={"contenido": contenido, "version": version})
