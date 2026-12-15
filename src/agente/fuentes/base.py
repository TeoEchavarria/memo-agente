"""Fuentes de tareas: de donde le llega trabajo al agente (Google Tasks, GitHub Projects, Azure DevOps, Memo).

Todas dan lo mismo a `corrida.correr`: tareas pendientes con su hilo, un lugar donde dejar el resultado y el control del gasto.
Las fuentes directas (Google, GitHub, Azure) usan el presupuesto local (`local.Local`); la fuente Memo usa el del servidor de Memo."""
from __future__ import annotations


class TopeAgotado(Exception):
    """Se nego la corrida: tope por hora/dia alcanzado o agente pausado."""


class ErrorFuente(Exception):
    """La fuente no pudo leer o escribir (token vencido, red, permisos)."""


class Fuente:
    """Base de las fuentes directas. Memo (`api.MemoAPI`) cumple la misma forma sin heredar de aqui."""
    id = ""
    tipo = ""
    etiqueta = ""
    tiene_memoria = False            # solo Memo guarda la memoria compartida fuera del equipo; en las demas manda /work/memoria

    def __init__(self, local):
        self.local = local

    # --- trabajo
    def pendientes(self) -> list[dict]:
        raise NotImplementedError

    def resultado(self, tarea_id: str, cuerpo: dict) -> dict:
        raise NotImplementedError

    def tareas(self, sincronizar: bool = False) -> dict:
        """Para la pantalla: {"items": [{id, titulo, estado, intentos, ultima_corrida, actualizado, resumen}]}."""
        return {"items": []}

    def estado(self) -> dict:
        """{connected: bool, error: str|None}: lo que muestra la tarjeta de la conexion."""
        return {"connected": True, "error": None}

    def responder(self, tarea_id: str, accion: str, texto: str = "") -> dict:
        """Responde desde la interfaz: accion = answer | approve | reject | validate | changes. Escribe donde el agente ya sabe leer."""
        raise ValueError("This source cannot be answered from here.")

    def crear(self, titulo: str, notas: str = "") -> dict:
        """Crea una tarea nueva en la fuente (un thread desde la interfaz): `titulo` ya trae `[proyecto] #talla`. Devuelve {id}."""
        raise ValueError("New threads cannot be created in this source.")

    # --- presupuesto, horarios y "ejecutar ahora": compartidos por todas las fuentes directas
    def config(self) -> dict:
        return self.local.config()

    def pedido(self) -> bool:
        return self.local.pedido()

    def iniciar_corrida(self, disparador: str) -> dict:
        return self.local.iniciar_corrida(disparador)

    def cerrar_corrida(self, corrida_id: str, **datos) -> None:
        self.local.cerrar_corrida(corrida_id, **datos)

    def memoria(self) -> list[dict]:
        return []

    def memoria_guardar(self, ruta: str, contenido: str, version: int | None) -> dict:
        return {"version": (version or 0) + 1}
