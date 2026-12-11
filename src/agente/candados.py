"""Candados de archivo con vencimiento (TTL), como cinturon extra del planificador: si un agente se cuelga, su candado
caduca solo y no bloquea al resto para siempre. Un candado por archivo, en `<dir>/<proyecto>/<hash>.json`."""
from __future__ import annotations

import hashlib
import json
import os
import threading
import time
from pathlib import Path

_cerrojo = threading.Lock()


class Candados:
    def __init__(self, raiz: Path, ttl: int = 1800):
        self.raiz, self.ttl = Path(raiz), ttl

    def _f(self, proyecto: str, archivo: str) -> Path:
        return self.raiz / proyecto / (hashlib.sha256(archivo.encode()).hexdigest()[:24] + ".json")

    def _dueno(self, f: Path) -> str | None:
        try:
            d = json.loads(f.read_text(encoding="utf-8"))
            return d["dueno"] if d["vence"] > time.time() else None
        except (OSError, ValueError, KeyError):
            return None

    def reclamar(self, proyecto: str, archivos: list[str], dueno: str) -> list[str]:
        """Todo o nada. Devuelve los archivos que tiene OTRO dueno (vacio = reclamado)."""
        with _cerrojo:
            ocupados = [a for a in archivos if (o := self._dueno(self._f(proyecto, a))) and o != dueno]
            if ocupados:
                return ocupados
            for a in archivos:
                f = self._f(proyecto, a)
                f.parent.mkdir(parents=True, exist_ok=True)
                tmp = f.with_suffix(".tmp")
                tmp.write_text(json.dumps({"archivo": a, "dueno": dueno, "vence": time.time() + self.ttl}), encoding="utf-8")
                os.replace(tmp, f)
        return []

    def liberar(self, proyecto: str, dueno: str) -> None:
        d = self.raiz / proyecto
        with _cerrojo:
            for f in d.glob("*.json") if d.is_dir() else ():
                if self._dueno(f) == dueno or not self._dueno(f):
                    f.unlink(missing_ok=True)
