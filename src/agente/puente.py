"""Puente con la app movil: `python -m agente.puente` (servicio `puente` de docker-compose, perfil `movil`).

El equipo no se expone a internet: es este proceso el que LLAMA a Memo (Vercel), deja una foto del estado del agente y recoge las
ordenes de la app. Cada orden se traduce a una llamada al servicio `ajustes`, el mismo que usa la interfaz, asi que valen sus mismas reglas.

Lista cerrada: aunque alguien tuviera el token de Memo, por aqui solo se puede correr un job que ya existe, contestar o validar
una solicitud, leer su hilo y refrescar. No se fusionan PR, no se editan jobs ni archivos y no se leen ni escriben credenciales."""
from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import time
from collections import deque
from pathlib import Path

import httpx

from . import secretos
from .ajustes import CABECERA, memo_efectivo

log = logging.getLogger("puente")
ACTIVO, REPOSO = 4, 30                 # segundos entre turnos: con la app abierta / sin nadie mirando
FOTO_ACTIVA, FOTO_REPOSO = 15, 120     # cada cuanto se rehace la foto
MAX_ESPERA = 300                       # tope de la espera cuando Memo no responde
MAX_SOLICITUDES, MAX_RUNS, MAX_EVENTOS, MAX_MENSAJES = 80, 25, 15, 60
ACCIONES = {"answer", "approve", "reject", "validate", "changes", "start"}
_PROYECTO, _TICKET, _JOB = re.compile(r"[a-z][a-z0-9_-]{0,40}"), re.compile(r"[A-Za-z0-9_-]{1,64}"), re.compile(r"[A-Za-z0-9_\-]{1,60}")


class Rechazada(Exception):
    """La orden no se ejecuto; el mensaje es para la persona."""


def _vale(patron: re.Pattern, x) -> str:
    if not isinstance(x, str) or not patron.fullmatch(x):
        raise Rechazada("Invalid order.")
    return x


def llamada(orden: dict) -> tuple[str, str, dict | None]:
    """(metodo, ruta, cuerpo) en `ajustes` para una orden permitida."""
    k = orden.get("kind")
    if k == "run_job":
        return "POST", f"/jobs/{_vale(_JOB, orden.get('job'))}/run", None
    if k == "refresh":
        return "GET", "/projects/activity?sync=1", None
    if k in ("thread", "reply"):
        ruta = f"/projects/{_vale(_PROYECTO, orden.get('project'))}/requests/{_vale(_TICKET, orden.get('ticket'))}"
        if k == "thread":
            return "GET", ruta, None
        texto = orden.get("text") or ""
        if orden.get("action") not in ACCIONES or not isinstance(texto, str) or len(texto) > 1500:
            raise Rechazada("Invalid order.")
        return "POST", ruta + "/reply", {"action": orden["action"], "text": texto}
    raise Rechazada("Invalid order.")


# ------------------------------------------------------------------ la foto
def _solicitud(r: dict) -> dict:
    campos = ("id", "key", "title", "state", "summary", "question", "updated", "repo", "size", "url", "failures", "epic", "spent")
    det = r.get("stopped") or {}
    return {**{c: r.get(c) for c in campos}, "stopped": det.get("label") or "", "messages": (r.get("thread") or {}).get("messages", 0),
            "prs": [{"url": p["url"], "number": p.get("number"), "repo": p.get("alias") or "", "state": p.get("state") or "",
                     "checks": (p.get("checks") or {}).get("state") or ""} for p in r.get("prs") or []]}


def _run(clave: str, nombre: str, r: dict) -> dict:
    error = next((t.get("error") for t in r.get("tareas") or [] if t.get("error")), None)
    return {"id": r.get("id"), "job": clave, "name": nombre, "start": r.get("inicio"), "end": r.get("fin"), "state": r.get("estado"), "trigger": r.get("disparador"),
            "usd": r.get("usd") or 0, "tokens": r.get("tokens") or 0, "error": str(error)[:300] if error else "",
            "events": [{"t": e.get("t"), "text": str(e.get("texto") or "")[:200]} for e in (r.get("eventos") or [])[-MAX_EVENTOS:]]}


class Puente:
    def __init__(self, ajustes: httpx.Client, memo: httpx.Client, work: Path):
        self.aj, self.memo, self.work = ajustes, memo, work
        self.resultados: list[dict] = []           # lo que falta entregar: si Memo no responde, sale en el turno siguiente
        self.hechas: deque[str] = deque(maxlen=500)
        self.huella, self.foto_en, self.activo = "", 0.0, False

    def _ajustes(self, metodo: str, ruta: str, cuerpo: dict | None = None) -> dict:
        try:
            r = self.aj.request(metodo, ruta, json=cuerpo)
        except httpx.HTTPError:
            raise Rechazada("The agent's local service did not answer.") from None
        try:
            datos = r.json()
        except ValueError:
            datos = {}
        if r.status_code >= 400:
            raise Rechazada(str(datos.get("detail") or f"The agent answered {r.status_code}.")[:300])
        return datos

    def foto(self) -> dict:
        """Lo que ve la app. Un proyecto que falla no tumba el resto."""
        lim = self._ajustes("GET", "/agent/limits")
        plan = self._ajustes("GET", "/plan-limit")
        pro, errores = [], []
        for p in self._ajustes("GET", "/projects")["projects"]:
            try:
                reqs = self._ajustes("GET", f"/projects/{p['id']}/requests")
            except Rechazada as e:
                errores.append(f"{p['id']}: {e}")
                continue
            errores += [f"{s.get('label') or s.get('id')}: {s['error']}" for s in reqs.get("sources") or [] if s.get("error")]
            pro.append({"id": p["id"], "requests": [_solicitud(r) for r in reqs["requests"][:MAX_SOLICITUDES]]})
        try:
            estado = json.loads((self.work / "jobs-estado.json").read_text(encoding="utf-8")).get("jobs", {})
        except (OSError, ValueError):
            estado = {}
        jobs, runs = [], []
        for j in self._ajustes("GET", "/jobs")["jobs"]:
            e = estado.get(j["key"]) or {}
            propios = [_run(j["key"], j["name"], r) for r in e.get("runs") or []]
            runs += propios
            jobs.append({"key": j["key"], "name": j["name"], "description": j["description"], "paused": j["paused"], "broken": bool(j["errors"]),
                         "next": e.get("proximo"), "last_state": propios[0]["state"] if propios else None, "last_start": propios[0]["start"] if propios else None})
        runs.sort(key=lambda r: str(r["start"] or ""), reverse=True)
        ag = lim.get("agent") or {}
        return {"agent": {"alive": bool(ag.get("alive")), "running": bool(ag.get("running"))},
                "budget": {"allowed": bool(lim.get("permitido", True)), "resume_at": lim.get("reanuda"), "plan_paused": bool(plan.get("paused")), "plan_until": plan.get("until"),
                           "tokens_day": (lim.get("ultimas_24h") or {}).get("tokens", 0)},
                "projects": pro, "jobs": jobs, "runs": runs[:MAX_RUNS], "errors": sorted(set(errores))[:5]}

    def ejecutar(self, orden: dict) -> dict:
        oid = str(orden.get("id"))
        try:
            datos = self._ajustes(*llamada(orden))
        except Rechazada as e:
            return {"id": oid, "ok": False, "error": str(e)}
        if orden["kind"] == "thread":
            datos = {"messages": [{"t": m.get("t"), "from": m.get("de"), "type": m.get("tipo"), "text": str(m.get("texto") or "")[:4000]}
                                  for m in (datos.get("messages") or [])[-MAX_MENSAJES:]]}
        elif orden["kind"] == "refresh":
            datos = None                              # lo nuevo viaja en la foto
        return {"id": oid, "ok": True, "data": datos}

    def turno(self) -> int:
        """Una vuelta. Devuelve cuantos segundos esperar hasta la siguiente."""
        foto, huella = None, self.huella
        if time.monotonic() - self.foto_en >= (FOTO_ACTIVA if self.activo else FOTO_REPOSO) or not self.foto_en:
            try:
                foto = self.foto()
                huella = hashlib.sha256(json.dumps(foto, sort_keys=True).encode()).hexdigest()
                if huella == self.huella:
                    foto = None
            except (Rechazada, KeyError) as e:
                log.warning("no pude armar la foto: %s", e)
            self.foto_en = time.monotonic()
        lote = self.resultados[:50]
        r = self.memo.post("/api/movil/puente/turno", json={"snapshot": foto, "results": lote})
        r.raise_for_status()
        self.huella, self.resultados = huella, self.resultados[len(lote):]
        d = r.json()
        self.activo = bool(d.get("active"))
        if not d.get("has_snapshot"):
            self.huella, self.foto_en = "", 0.0        # Memo perdio la foto: se manda de nuevo
        for o in d.get("orders") or []:
            oid = str(o.get("id"))
            if oid in self.hechas:
                continue
            self.hechas.append(oid)
            res = self.ejecutar(o)
            log.info("orden %s: %s", o.get("kind"), "ok" if res["ok"] else res["error"])
            self.resultados.append(res)
            if o.get("kind") != "thread":
                self.foto_en = 0.0                    # algo cambio: la foto siguiente ya lo cuenta
        return 0 if self.resultados else (ACTIVO if self.activo else REPOSO)


def _clientes(env: dict) -> tuple[httpx.Client, httpx.Client] | None:
    url, token = memo_efectivo(secretos.directorio(env), env)
    if not url or not token:
        return None
    cab = {CABECERA[0]: CABECERA[1]}
    if env.get("AJUSTES_TOKEN"):
        cab["Authorization"] = f"Bearer {env['AJUSTES_TOKEN']}"
    return (httpx.Client(base_url=env.get("AJUSTES_URL") or "http://ajustes:8000", headers=cab, timeout=60),
            httpx.Client(base_url=url, headers={"Authorization": f"Bearer {token}"}, timeout=30))


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    env, espera, p = dict(os.environ), 5, None
    while True:
        if p is None:
            c = _clientes(env)
            if c is None:
                log.warning("falta la conexion con Memo (MEMO_URL y MEMO_TOKEN); reintento en un minuto")
                time.sleep(60)
                continue
            p = Puente(*c, Path(env.get("WORKDIR", "/work")))
        try:
            pausa = p.turno()
            espera = 5
        except httpx.HTTPStatusError as e:
            log.warning("Memo respondio %s", e.response.status_code)
            if e.response.status_code in (401, 403):
                nuevos = _clientes(env)               # el token pudo cambiar en la interfaz
                if nuevos:
                    p.aj, p.memo = nuevos
            pausa, espera = espera, min(espera * 2, MAX_ESPERA)
        except (httpx.HTTPError, ValueError) as e:
            log.warning("sin conexion con Memo: %s", type(e).__name__)
            pausa, espera = espera, min(espera * 2, MAX_ESPERA)
        time.sleep(pausa)


if __name__ == "__main__":
    main()
