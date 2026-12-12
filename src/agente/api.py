"""Cliente de la API de Memo (`/api/claude`). Es lo unico con lo que habla el agente."""
from __future__ import annotations

import httpx

from .fuentes.base import TopeAgotado      # noqa: F401 - se reexporta: antes vivia aqui


class MemoAPI:
    """La fuente Memo: la API de Memo (Google Tasks, hilo, estados y topes viven en su servidor)."""
    id = "memo"
    tipo = "memo"
    etiqueta = "Memo"
    tiene_memoria = True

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

    # --- para la pantalla (Projects > Recent activity) y la tarjeta de conexion
    def tareas(self, sincronizar: bool = False) -> dict:
        return self._req("GET", "/tareas", params={"sincronizar": "true" if sincronizar else "false", "cerradas": 8})

    def responder(self, tarea_id: str, accion: str, texto: str = "") -> dict:
        """Memo recibe la respuesta por sus endpoints; la validacion de un PR no existe aqui (se valida por el titulo en Google)."""
        texto = (texto or "").strip()[:1500]
        if accion in ("answer", "changes"):
            if not texto:
                raise ValueError("Write your answer.")
            return self._req("POST", f"/tareas/{tarea_id}/mensajes", json={"texto": texto})
        if accion in ("approve", "reject"):
            return self._req("POST", f"/tareas/{tarea_id}/{'aprobar' if accion == 'approve' else 'rechazar'}", json={"nota": texto or None})
        raise ValueError("Memo validates through the Google task title.")

    def estado(self) -> dict:
        try:
            self.config()
            return {"connected": True, "error": None}
        except (httpx.HTTPError, TopeAgotado) as e:
            return {"connected": False, "error": str(e)[:200]}
