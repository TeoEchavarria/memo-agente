"""Cadena logica resumida de un run: solo los pasos importantes (no cada llamada a una herramienta).

Quien trabaja (corrida, pipeline) llama `emitir(...)`; si el runner dejo `AGENTE_EVENTOS` apuntando a un archivo, el evento
se agrega como una linea JSON y el runner lo copia al run para que la interfaz lo muestre mientras ocurre."""
from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path

VARIABLE = "AGENTE_EVENTOS"
TIPOS = ("proyecto", "talla", "valoracion", "pregunta", "plan", "agente_inicia", "rama", "archivo_modificado",
         "pr", "despliegue", "validacion", "resultado", "error")
MAX_EVENTOS = 200
MAX_TEXTO = 300


def emitir(tipo: str, texto: str, recurso: str = "", tarea: str = "", agente: str = "") -> None:
    ruta = os.environ.get(VARIABLE)
    if not ruta or tipo not in TIPOS:
        return
    ev = {"t": datetime.now(timezone.utc).isoformat(timespec="seconds"), "tipo": tipo, "texto": str(texto)[:MAX_TEXTO]}
    for k, v in (("recurso", recurso), ("tarea", tarea), ("agente", agente)):
        if v:
            ev[k] = str(v)[:200]
    try:
        Path(ruta).parent.mkdir(parents=True, exist_ok=True)
        with open(ruta, "a", encoding="utf-8") as f:           # una linea por evento: el append es atomico para lineas cortas
            f.write(json.dumps(ev, ensure_ascii=False) + "\n")
    except OSError:
        pass                                                    # la trazabilidad nunca tumba el trabajo


def leer(ruta: Path, desde: int = 0) -> tuple[list[dict], int]:
    """Eventos nuevos desde la linea `desde` y la linea siguiente a leer. Ignora lineas rotas o de tipo desconocido."""
    try:
        lineas = ruta.read_text(encoding="utf-8").splitlines()
    except OSError:
        return [], desde
    out = []
    for ln in lineas[desde:]:
        try:
            ev = json.loads(ln)
        except ValueError:
            continue
        if isinstance(ev, dict) and ev.get("tipo") in TIPOS:
            out.append(ev)
    return out, len(lineas)


def recursos(eventos: list[dict]) -> dict:
    """Resumen de lo que uso, creo o modifico un run, para el panel Resources."""
    r: dict = {"archivos": [], "ramas": [], "prs": [], "ambientes": [], "agentes": [], "proyectos": []}
    for e in eventos:
        v = e.get("recurso") or ""
        clave = {"archivo_modificado": "archivos", "rama": "ramas", "pr": "prs", "despliegue": "ambientes",
                 "agente_inicia": "agentes", "proyecto": "proyectos"}.get(e.get("tipo"))
        if clave and v and v not in r[clave]:
            r[clave].append(v)
    r["archivos"] = r["archivos"][:100]
    return r


class Seguimiento:
    """Hilo que copia los eventos de un archivo al run mientras corre una task (la interfaz los ve en vivo)."""
    def __init__(self, ruta: Path, run: dict, guardar, cada: float = 2.0):
        import threading
        self.ruta, self.run, self.guardar, self.cada = ruta, run, guardar, cada
        self.pos = 0
        self._parar = threading.Event()
        self._hilo = threading.Thread(target=self._bucle, daemon=True)

    def _volcar(self) -> None:
        nuevos, self.pos = leer(self.ruta, self.pos)
        if nuevos:
            lista = self.run.setdefault("eventos", [])
            lista.extend(nuevos)
            del lista[:-MAX_EVENTOS]
            self.run["recursos"] = recursos(lista)
            self.guardar()

    def _bucle(self) -> None:
        while not self._parar.wait(self.cada):
            self._volcar()

    def __enter__(self):
        self._hilo.start()
        return self

    def __exit__(self, *a):
        self._parar.set()
        self._hilo.join(timeout=5)
        self._volcar()
