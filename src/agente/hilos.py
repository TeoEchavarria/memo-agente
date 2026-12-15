"""Hilos de conversacion al estilo git-flow: un hilo universal por proyecto (como `main`) e hilos independientes por
solicitud (como `feature/x`).

- El hilo de la solicitud guarda lo que se hablo mientras se trabaja: preguntas, respuestas, plan, mensajes entre agentes.
- El universal solo se escribe al CERRAR una solicitud con exito, con un unico resumen (squash). Mientras se trabaja es de
  solo lectura: asi lo que entra al contexto de los agentes es corto y confiable.
- `contexto()` arma lo que un agente recibe: los ultimos cierres del universal + la cola de su propio hilo, con tope de
  caracteres, para que la atencion no se diluya en historiales largos."""
from __future__ import annotations

import json
import re
import threading
import time
from pathlib import Path

UNIVERSAL = "universal"
TIPOS = ("mensaje", "pregunta", "respuesta", "plan", "hito", "aviso", "cierre")
_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}")
MAX_TEXTO = 2000
_cerrojo = threading.Lock()


class Hilos:
    def __init__(self, raiz: Path):
        self.raiz = Path(raiz)

    def _ruta(self, proyecto: str, hilo: str) -> Path:
        if not _ID.fullmatch(proyecto) or not _ID.fullmatch(hilo):
            raise ValueError("Invalid thread name.")
        return self.raiz / proyecto / f"{hilo}.jsonl"

    def anadir(self, proyecto: str, hilo: str, de: str, texto: str, tipo: str = "mensaje") -> dict:
        m = {"t": time.strftime("%Y-%m-%dT%H:%M:%S"), "de": str(de)[:40], "tipo": tipo if tipo in TIPOS else "mensaje",
             "texto": str(texto)[:MAX_TEXTO]}
        r = self._ruta(proyecto, hilo)
        with _cerrojo:
            r.parent.mkdir(parents=True, exist_ok=True)
            with r.open("a", encoding="utf-8") as f:
                f.write(json.dumps(m, ensure_ascii=False) + "\n")
        return m

    def abrir(self, proyecto: str, hilo: str, owner: str | None = None) -> None:
        """Crea el hilo con su cabecera (`owner`, C3) si aun no existe. La cabecera no tiene `texto`: `leer()` la ignora."""
        r = self._ruta(proyecto, hilo)
        with _cerrojo:
            if r.exists():
                return
            r.parent.mkdir(parents=True, exist_ok=True)
            r.write_text(json.dumps({"cabecera": 1, "owner": (owner or "").strip().lower() or None}) + "\n", encoding="utf-8")

    def owner(self, proyecto: str, hilo: str) -> str | None:
        try:
            with self._ruta(proyecto, hilo).open(encoding="utf-8") as f:
                c = json.loads(f.readline() or "{}")
        except (OSError, ValueError):
            return None
        return c.get("owner") if isinstance(c, dict) and c.get("cabecera") else None

    def leer(self, proyecto: str, hilo: str, ultimos: int | None = None) -> list[dict]:
        try:
            lineas = self._ruta(proyecto, hilo).read_text(encoding="utf-8").splitlines()
        except (OSError, ValueError):
            return []
        out = []
        for l in lineas:
            try:
                m = json.loads(l)
            except ValueError:
                continue
            if isinstance(m, dict) and "texto" in m:
                out.append(m)
        return out[-ultimos:] if ultimos else out

    def espejar(self, proyecto: str, hilo: str, mensajes: list[dict]) -> int:
        """Copia al hilo los mensajes del hilo de la tarea en Memo que aun no estan (la respuesta de Teo, p. ej.)."""
        ya = {(m["de"], m["texto"]) for m in self.leer(proyecto, hilo)}
        n = 0
        for m in mensajes:
            de = "usuario" if m.get("rol") in ("usuario", "user", "teo") else str(m.get("rol", "memo"))
            texto = str(m.get("texto", ""))[:MAX_TEXTO]
            if texto and (de, texto) not in ya:
                self.anadir(proyecto, hilo, de, texto, "respuesta" if de == "usuario" else "mensaje")
                n += 1
        return n

    def contexto(self, proyecto: str, hilo: str, cierres: int = 4, propios: int = 12, tope: int = 4000) -> str:
        """Lo que recibe un agente: ultimos cierres del universal y cola del hilo de su solicitud. Recorta por el principio."""
        uni = [m for m in self.leer(proyecto, UNIVERSAL) if m.get("tipo") == "cierre"][-cierres:]
        mios = self.leer(proyecto, hilo, propios)
        partes = []
        if uni:
            partes.append("PROJECT HISTORY (closed requests, newest last):\n" + "\n".join(f"- {m['texto']}" for m in uni))
        if mios:
            partes.append("THIS REQUEST'S THREAD:\n" + "\n".join(f"[{m['de']}/{m['tipo']}] {m['texto']}" for m in mios))
        txt = "\n\n".join(partes)
        return txt if len(txt) <= tope else "..." + txt[-tope:]

    def cerrar(self, proyecto: str, hilo: str, resumen: str, enlaces: dict | None = None, ok: bool = True) -> bool:
        """Squash: un resumen al universal solo si la solicitud salio bien. El hilo propio queda entero, marcado como cerrado."""
        extra = "".join(f" [{k}: {v}]" for k, v in (enlaces or {}).items() if v)
        self.anadir(proyecto, hilo, "sistema", resumen + extra, "cierre")
        if ok:
            self.anadir(proyecto, UNIVERSAL, hilo[:12], resumen + extra, "cierre")
        return ok

    def listar(self, proyecto: str) -> list[dict]:
        base = self.raiz / proyecto
        out = []
        if not _ID.fullmatch(proyecto) or not base.is_dir():
            return out
        for p in sorted(base.glob("*.jsonl"), key=lambda x: x.stat().st_mtime, reverse=True):
            ms = self.leer(proyecto, p.stem)
            out.append({"id": p.stem, "mensajes": len(ms), "ultimo": ms[-1]["t"] if ms else "",
                        "cerrado": bool(ms) and ms[-1].get("tipo") == "cierre", "universal": p.stem == UNIVERSAL,
                        "owner": self.owner(proyecto, p.stem)})
        return out
