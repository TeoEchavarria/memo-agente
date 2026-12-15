"""Hilos de conversacion al estilo git-flow: un hilo universal por proyecto (como `main`) e hilos independientes por
solicitud (como `feature/x`).

- El hilo de la solicitud guarda lo que se hablo mientras se trabaja: preguntas, respuestas, plan, mensajes entre agentes.
- El universal solo se escribe al CERRAR una solicitud con exito, con un unico resumen (squash). Mientras se trabaja es de
  solo lectura: asi lo que entra al contexto de los agentes es corto y confiable.
- `contexto()` arma lo que un agente recibe: los ultimos cierres del universal + la cola de su propio hilo, con tope de
  caracteres, para que la atencion no se diluya en historiales largos.
- Cada mensaje tiene un TITULAR de una frase (`resumen`): el que escribio quien lo creo o, si falta, uno calculado con reglas
  (sin llamar a ningun modelo). La pantalla muestra el titular y, al abrir, el texto completo: se reduce lo visible, no la informacion.
- La FICHA (`tipo="ficha"`, con `datos`) es el resumen estructurado de la solicitud (que cambio, avisos, archivos, comprobaciones, PR):
  la usa la pantalla y no entra en `leer()` ni en el contexto del agente."""
from __future__ import annotations

import json
import re
import threading
from datetime import datetime, timezone
from pathlib import Path

UNIVERSAL = "universal"
TIPOS = ("mensaje", "pregunta", "respuesta", "plan", "hito", "aviso", "cierre", "ficha")
_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}")
MAX_TEXTO = 6000
MAX_TITULAR = 120
MAX_DATOS = 20000
_cerrojo = threading.Lock()
_ETIQUETAS = re.compile(r"^(?:\s*\[[^\]]*\])+\s*")
_TALLA = re.compile(r"(?:^|\s)#(?:xs|s|m|l)\b", re.I)


def ahora() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def frase(texto: str, n: int = 70) -> str:
    """Primera frase del texto, sin markdown, recortada por palabra a `n` caracteres."""
    t = re.sub(r"```.*?```", " ", str(texto or ""), flags=re.S)
    lineas = t.splitlines()
    cuerpo = [l for l in lineas if not re.match(r"\s*#{1,6}\s", l)]            # un encabezado es una etiqueta: si hay texto debajo, se usa ese
    t = "\n".join(cuerpo if any(l.strip() for l in cuerpo) else lineas)
    t = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", t)                       # [texto](url) -> texto
    t = re.sub(r"^\s*(?:#{1,6}|[-*>]|\d+[.)])\s+", "", t, flags=re.M)        # titulos, viñetas, citas
    t = re.sub(r"[*_`#>]+", "", t)
    t = " ".join(t.split())
    if not t:
        return ""
    fin = re.search(r"(?<=[.?!…])\s", t)
    corte = t[:fin.start()] if fin else t
    corte = corte.rstrip(".")
    if len(corte) <= n:
        return corte
    return corte[:n].rsplit(" ", 1)[0].rstrip(",;:- ") + "…"


def limpiar_titulo(titulo: str) -> str:
    """El titulo de la tarea sin las `[etiquetas]` de proyecto/repo ni la `#talla`."""
    return " ".join(_TALLA.sub(" ", _ETIQUETAS.sub("", str(titulo or ""))).split())


def _titular(m: dict, primero: bool) -> str:
    """Titular calculado para un mensaje que no trae el suyo."""
    texto, tipo, de = str(m.get("texto", "")), m.get("tipo", "mensaje"), m.get("de", "")
    if primero and de == "usuario":
        return "Request · " + frase(limpiar_titulo(texto.splitlines()[0] if texto else ""), 70)
    if de == "entrega":
        if texto.startswith("PR description"):
            return "PR description"
        pr = re.search(r"/pull/(\d+)", texto)
        archivos = re.search(r"files:\s*([^|]*)", texto)
        n = len([a for a in archivos.group(1).split(",") if a.strip() and a.strip() != "-"]) if archivos else 0
        return "Delivery" + (f" · PR #{pr.group(1)}" if pr else "") + (f" · {n} file{'s' if n != 1 else ''}" if n else "")
    if de == "sistema" and texto.startswith("Waiting for the user to validate"):
        return "Waiting for your validation"
    prefijo = {"pregunta": "Question", "plan": "Plan", "aviso": "Notice", "cierre": "Closed", "respuesta": "Your reply" if de == "usuario" else ""}.get(tipo, "")
    f = frase(texto, 70)
    return f"{prefijo} · {f}" if prefijo and f else (f or prefijo)


class Hilos:
    def __init__(self, raiz: Path):
        self.raiz = Path(raiz)

    def _ruta(self, proyecto: str, hilo: str) -> Path:
        if not _ID.fullmatch(proyecto) or not _ID.fullmatch(hilo):
            raise ValueError("Invalid thread name.")
        return self.raiz / proyecto / f"{hilo}.jsonl"

    def anadir(self, proyecto: str, hilo: str, de: str, texto: str, tipo: str = "mensaje", resumen: str = "", datos: dict | None = None) -> dict:
        m = {"t": ahora(), "de": str(de)[:40], "tipo": tipo if tipo in TIPOS else "mensaje", "texto": str(texto)[:MAX_TEXTO]}
        if resumen:
            m["resumen"] = " ".join(str(resumen).split())[:MAX_TITULAR]
        if isinstance(datos, dict):
            crudo = json.dumps(datos, ensure_ascii=False)
            if len(crudo) <= MAX_DATOS:
                m["datos"] = datos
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

    def _todos(self, proyecto: str, hilo: str) -> list[dict]:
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
        return out

    def leer(self, proyecto: str, hilo: str, ultimos: int | None = None) -> list[dict]:
        """Mensajes del hilo (sin la ficha), cada uno con su titular `resumen` (el guardado o uno calculado)."""
        out, primero = [], True
        for m in self._todos(proyecto, hilo):
            if m.get("tipo") == "ficha":
                continue
            out.append({**m, "resumen": m.get("resumen") or _titular(m, primero)})
            primero = False
        return out[-ultimos:] if ultimos else out

    def ficha(self, proyecto: str, hilo: str) -> dict | None:
        """La ficha estructurada mas reciente de la solicitud, o None."""
        for m in reversed(self._todos(proyecto, hilo)):
            if m.get("tipo") == "ficha" and isinstance(m.get("datos"), dict):
                return m["datos"]
        return None

    def poner_ficha(self, proyecto: str, hilo: str, datos: dict) -> None:
        """Guarda (reemplaza en la practica: manda la ultima) la ficha de la solicitud."""
        self.anadir(proyecto, hilo, "sistema", str(datos.get("resumen") or datos.get("tema") or "summary"), "ficha", datos=datos)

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
        """Lo que recibe un agente: ultimos cierres del universal y cola del hilo de su solicitud (sin la ficha; cada mensaje recortado).
        Recorta por el principio."""
        uni = [m for m in self.leer(proyecto, UNIVERSAL) if m.get("tipo") == "cierre"][-cierres:]
        mios = self.leer(proyecto, hilo, propios)
        partes = []
        if uni:
            partes.append("PROJECT HISTORY (closed requests, newest last):\n" + "\n".join(f"- {m['texto'][:800]}" for m in uni))
        if mios:
            partes.append("THIS REQUEST'S THREAD:\n" + "\n".join(f"[{m['de']}/{m['tipo']}] {m['texto'][:700]}" for m in mios))
        txt = "\n\n".join(partes)
        return txt if len(txt) <= tope else "..." + txt[-tope:]

    def cerrar(self, proyecto: str, hilo: str, resumen: str, enlaces: dict | None = None, ok: bool = True, titular: str = "") -> bool:
        """Squash: un resumen al universal solo si la solicitud salio bien. El hilo propio queda entero, marcado como cerrado."""
        extra = "".join(f" [{k}: {v}]" for k, v in (enlaces or {}).items() if v)
        t = titular or frase(resumen, 90)
        self.anadir(proyecto, hilo, "sistema", resumen + extra, "cierre", resumen=("Closed · " + t) if t else "Closed")
        if ok:
            self.anadir(proyecto, UNIVERSAL, hilo[:12], resumen + extra, "cierre", resumen=t)
        return ok

    def listar(self, proyecto: str) -> list[dict]:
        base = self.raiz / proyecto
        out = []
        if not _ID.fullmatch(proyecto) or not base.is_dir():
            return out
        for p in sorted(base.glob("*.jsonl"), key=lambda x: x.stat().st_mtime, reverse=True):
            ms = self.leer(proyecto, p.stem)
            ficha = self.ficha(proyecto, p.stem) or {}
            primero = next((m["texto"] for m in ms if m.get("de") == "usuario"), "")
            out.append({"id": p.stem, "mensajes": len(ms), "ultimo": ms[-1]["t"] if ms else "",
                        "cerrado": bool(ms) and ms[-1].get("tipo") == "cierre", "universal": p.stem == UNIVERSAL,
                        "tema": ficha.get("tema") or frase(limpiar_titulo(primero.splitlines()[0] if primero else ""), 60),
                        "owner": self.owner(proyecto, p.stem)})
        return out
