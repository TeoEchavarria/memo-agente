"""Google Tasks directo (sin pasar por Memo): la lista CLAUDE como BANDEJA DE ENTRADA del agente.

Al procesar una tarea, sale de la lista CLAUDE (se elimina). Si hace falta una respuesta o una validacion tuya, se crea una tarea NUEVA en
"Next Actions" que dice exactamente que se pide (con el contexto), y la tarea original tambien se elimina: la conversacion sigue en el
estado local. Tu respuesta (la tarea nueva marcada como hecha, con lo que escribas bajo `--- Tu respuesta ---`) reactiva el trabajo.

Portado de `memo/backend` (gapi.py + routers/claude.py), sin Mongo: el estado de cada tarea y su hilo viven en `/work/fuentes/<id>.json`
y el login de Google en `conexiones.json` (client_id, client_secret y refresh_token, modo 0600). Lo que escribe el agente en Google va
en las notas de la tarea, tras la marca `--- Claude ---`; lo tuyo (arriba de la marca) nunca se toca. Preguntas y aprobaciones salen
tambien como tarea en la lista "Next Actions" (puente GTD): escribes tu respuesta debajo de `--- Tu respuesta ---` y la marcas hecha."""
from __future__ import annotations

import logging
import time
from pathlib import Path
from urllib.parse import urlencode

import httpx

from .base import ErrorFuente, Fuente
from .estados import (ABIERTOS, CERRADOS, PARA_EL_AGENTE, RESPUESTA, RESULTADOS, decision_de, partir_notas, respuesta_de,
                      resumen_de, unir_notas)
from .local import Almacen, ahora, escribir_json, leer_json

log = logging.getLogger("agente.fuentes.google")
AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
TASKS_API = "https://tasks.googleapis.com/tasks/v1"
USERINFO_URL = "https://openidconnect.googleapis.com/v1/userinfo"
SCOPES = ["openid", "email", "https://www.googleapis.com/auth/tasks"]
PREFIJO = "g-"
MAX_RESUMEN = 900


class GoogleAuth:
    """Credenciales y access token. El refresh token vive en `conexiones.json`; el access token, en un cache de /work (se puede perder)."""

    def __init__(self, ajustes_dir: Path, workdir: Path, cliente: httpx.Client | None = None):
        self.ajustes_dir, self.cache = Path(ajustes_dir), Path(workdir) / "google-access.json"
        self.http = cliente or httpx.Client(timeout=30)

    def _cred(self) -> dict:
        from .. import secretos
        return secretos.leer(self.ajustes_dir).get("google") or {}

    def configurado(self) -> bool:
        c = self._cred()
        return bool(c.get("client_id") and c.get("client_secret"))

    def conectado(self) -> bool:
        return bool(self._cred().get("refresh_token"))

    def email(self) -> str:
        return str(self._cred().get("email") or "")

    def url_login(self, redirect_uri: str, state: str) -> str:
        c = self._cred()
        if not self.configurado():
            raise ErrorFuente("Save the Google client ID and secret first.")
        return AUTH_URL + "?" + urlencode({"client_id": c["client_id"], "redirect_uri": redirect_uri, "response_type": "code", "scope": " ".join(SCOPES),
                                           "access_type": "offline", "include_granted_scopes": "true", "prompt": "consent select_account", "state": state})

    def intercambiar(self, code: str, redirect_uri: str) -> dict:
        c = self._cred()
        r = self.http.post(TOKEN_URL, data={"code": code, "client_id": c.get("client_id"), "client_secret": c.get("client_secret"),
                                            "redirect_uri": redirect_uri, "grant_type": "authorization_code"})
        if r.status_code != 200:
            raise ErrorFuente(f"Google did not accept the login code: {r.text[:200]}")
        tok = r.json()
        info = {}
        try:
            u = self.http.get(USERINFO_URL, headers={"Authorization": f"Bearer {tok['access_token']}"})
            info = u.json() if u.status_code == 200 else {}
        except (httpx.HTTPError, ValueError):
            pass
        return {"refresh_token": tok.get("refresh_token", ""), "email": info.get("email", ""), "access_token": tok["access_token"], "expires_in": tok.get("expires_in", 3600)}

    def token(self) -> str:
        """Un access token vigente; lo renueva con el refresh token. `invalid_grant` = login vencido o revocado: hay que reconectar."""
        c = self._cred()
        if not c.get("refresh_token"):
            raise ErrorFuente("Google is not connected. Connect it in Connections.")
        guardado = leer_json(self.cache, {})
        if guardado.get("access_token") and guardado.get("vence", 0) > time.time() + 30 and guardado.get("para") == c["refresh_token"][-12:]:
            return guardado["access_token"]
        r = self.http.post(TOKEN_URL, data={"client_id": c.get("client_id"), "client_secret": c.get("client_secret"),
                                            "refresh_token": c["refresh_token"], "grant_type": "refresh_token"})
        if r.status_code != 200:
            motivo = "expired or revoked" if "invalid_grant" in r.text else f"error {r.status_code}"
            raise ErrorFuente(f"Google rejected the saved login ({motivo}). Reconnect it in Connections.")
        tok = r.json()
        try:
            escribir_json(self.cache, {"access_token": tok["access_token"], "vence": time.time() + int(tok.get("expires_in", 3600)) - 60, "para": c["refresh_token"][-12:]})
        except OSError:
            pass                                         # volumen de solo lectura (la interfaz): se renueva en cada uso
        return tok["access_token"]


class GoogleTasksFuente(Fuente):
    tipo = "google_tasks"
    etiqueta = "Google Tasks"

    def __init__(self, cfg, spec: dict, local, cliente: httpx.Client | None = None):
        super().__init__(local)
        self.id = str(spec.get("id") or "google")
        self.lista = str(spec.get("lista") or "CLAUDE")
        self.siguientes = str(spec.get("siguientes") or "Next Actions")
        self.http = cliente or httpx.Client(timeout=30)
        self.auth = GoogleAuth(cfg.ajustes_dir, cfg.workdir, self.http)
        self.almacen = Almacen(cfg.workdir, self.id)

    # ------------------------------------------------------------ API de Google
    def _req(self, metodo: str, ruta: str, **kw):
        r = self.http.request(metodo, TASKS_API + ruta, headers={"Authorization": f"Bearer {self.auth.token()}"}, **kw)
        if r.status_code == 401:
            raise ErrorFuente("Google rejected the login (401). Reconnect it in Connections.")
        if r.status_code == 403:
            raise ErrorFuente("Google Tasks refused access (403): enable the Tasks API in your Google Cloud project and accept the permission.")
        if r.status_code == 404:
            raise ErrorFuente("not found")
        if r.status_code >= 400:
            raise ErrorFuente(f"Google Tasks error {r.status_code}: {r.text[:160]}")
        return r.json() if r.content else {}

    def _listas(self) -> list[dict]:
        return self._req("GET", "/users/@me/lists", params={"maxResults": 100}).get("items", [])

    def _buscar_lista(self, nombre: str, crear: bool = False) -> dict | None:
        for l in self._listas():
            if l.get("title", "").strip().lower() == nombre.lower():
                return l
        return self._req("POST", "/users/@me/lists", json={"title": nombre}) if crear else None

    def _tareas_de(self, lista_id: str) -> list[dict]:
        out, pagina = [], None
        while True:
            params = {"showCompleted": "true", "showHidden": "true", "maxResults": 100, **({"pageToken": pagina} if pagina else {})}
            d = self._req("GET", f"/lists/{lista_id}/tasks", params=params)
            out += d.get("items", [])
            pagina = d.get("nextPageToken")
            if not pagina:
                return out

    # ------------------------------------------------------------ sincronizacion Google -> estado local
    def sincronizar(self) -> dict:
        """Trae la lista CLAUDE y la concilia con el estado local. Si Google falla no se toca nada (nunca borra por un fallo parcial)."""
        try:
            lista = self._buscar_lista(self.lista, crear=True)
            remotas = self._tareas_de(lista["id"])
        except ErrorFuente as e:
            self.almacen.modificar(lambda d: d["meta"].update(error=str(e)[:300], error_en=ahora()))
            raise
        nuevas = 0
        vistas = set()
        for t in remotas:
            titulo = (t.get("title") or "").strip()
            if not titulo:
                continue
            tid = PREFIJO + t["id"]
            vistas.add(tid)
            propias, _ = partir_notas(t.get("notes"))
            cerrada = t.get("status") == "completed"
            loc = self.almacen.get(tid)
            if loc is None:
                if not cerrada:                                  # lo ya cerrado no se importa
                    self.almacen.poner(tid, google_id=t["id"], lista_id=lista["id"], titulo=titulo, notas=propias, estado="nueva", resumen="", accion=None)
                    nuevas += 1
                continue
            cambios: dict = {}
            if cerrada and loc["estado"] not in CERRADOS:
                cambios.update(estado="hecha", resumen=loc.get("resumen") or "Closed from Google Tasks")
            elif not cerrada and loc["estado"] in CERRADOS and loc.get("borrar_pendiente"):
                try:
                    self._borrar_original(loc)                   # terminamos pero no se pudo borrar: se reintenta el borrado, NO se rehace el trabajo
                except ErrorFuente as e:                         # un borrado que sigue fallando no debe impedir leer las tareas nuevas
                    log.warning("sigue sin poder borrarse %s: %s", tid, e)
            elif not cerrada and loc["estado"] in CERRADOS:
                cambios["estado"] = "nueva"                      # la reabriste en Google: el agente la retoma
            if titulo != loc.get("titulo"):
                cambios["titulo"] = titulo
            if propias != loc.get("notas", ""):
                cambios["notas"] = propias
                if loc["estado"] == "espera_usuario" and propias:
                    self.almacen.mensaje(tid, "usuario", propias)    # contestaste editando la nota en Google Tasks
                    cambios["estado"] = "respondida"
            if cambios:
                self.almacen.poner(tid, **cambios)
        locales = set(self.almacen.tareas())
        gone = [i for i in locales - vistas if i.startswith(PREFIJO) and not (self.almacen.get(i) or {}).get("google_borrada")]
        if gone and not (not remotas and len(locales) > 3):        # una lista de pronto vacia es sospechosa: no se borra nada
            self.almacen.quitar(gone)
        self.almacen.modificar(lambda d: d["meta"].update(sincronizado=ahora(), lista_id=lista["id"], error=None))
        return {"nuevas": nuevas, "descartadas": len(gone)}

    # ------------------------------------------------------------ lo que ve el agente
    def pendientes(self) -> list[dict]:
        self.sincronizar()
        self.resolver_pendientes()
        out = []
        for t in sorted(self.almacen.tareas().values(), key=lambda x: x.get("creado", "")):
            if t.get("estado") in PARA_EL_AGENTE:
                out.append({"id": t["id"], "titulo": t["titulo"], "notas": t.get("notas", ""), "estado": t["estado"], "accion": t.get("accion"),
                            "intentos": t.get("intentos", 0), "hilo": [{"rol": m["rol"], "texto": m["texto"]} for m in self.almacen.mensajes(t["id"])]})
        return out

    def resultado(self, tarea_id: str, cuerpo: dict) -> dict:
        estado = cuerpo.get("estado")
        t = self.almacen.get(tarea_id)
        if t is None:
            raise ErrorFuente(f"unknown task {tarea_id}")
        if estado not in RESULTADOS:
            raise ValueError(f"invalid result state: {estado}")
        if estado == "necesita_ok" and not cuerpo.get("accion"):
            raise ValueError("necesita_ok needs an `accion`")
        mensaje = str(cuerpo.get("mensaje", ""))[:5500]
        self.almacen.mensaje(tarea_id, "agente", mensaje, corrida_id=cuerpo.get("corrida_id"), avance=bool(cuerpo.get("avance")), accion=cuerpo.get("accion"))
        self.almacen.poner(tarea_id, estado=estado, resumen=resumen_de(mensaje), intentos=int(t.get("intentos", 0)) + 1, ultima_corrida=ahora(),
                           accion=cuerpo.get("accion") if estado == "necesita_ok" else None)
        self.almacen.poner(tarea_id, borrar_pendiente=True)            # hasta que Google confirme el borrado: no se confunde con "reabierta"
        t = self.almacen.get(tarea_id)
        try:
            if estado in ("espera_usuario", "necesita_ok"):
                if self._crear_pendiente(t, "contexto" if estado == "espera_usuario" else "aprobacion", mensaje):
                    self._borrar_original(self.almacen.get(tarea_id))          # la pregunta es ahora otra tarea: la original sale de la lista
                else:                                                          # sin lista "Next Actions" no hay donde preguntar: se queda en CLAUDE con la nota
                    self._escribir_en_google(t, estado, resumen_de(mensaje))
                    self.almacen.poner(tarea_id, borrar_pendiente=False)
            else:
                self._cerrar_pendiente(t)
                self._borrar_original(t)                                       # procesada: sale de la lista CLAUDE
        except ErrorFuente as e:                                 # el resultado ya quedo guardado; Google se reintenta en la proxima vuelta
            log.warning("no pude escribir en Google: %s", e)
        return {"estado": estado}

    def _borrar_original(self, t: dict) -> None:
        if t.get("google_borrada") or not t.get("google_id"):
            return
        try:
            self._req("DELETE", f"/lists/{t['lista_id']}/tasks/{t['google_id']}")
        except ErrorFuente as e:
            if str(e) != "not found":                            # ya no estaba: tambien cuenta como borrada
                raise
        self.almacen.poner(t["id"], google_borrada=True, borrar_pendiente=False)

    def _escribir_en_google(self, t: dict, estado: str, resumen: str) -> None:
        """Respaldo cuando no hay lista "Next Actions": la nota de la tarea en CLAUDE lleva la pregunta y se responde editandola."""
        if t.get("google_borrada"):
            return
        cuerpo = {"notes": unir_notas(t.get("notas", ""), f"[{estado}] {resumen}"[:MAX_RESUMEN])}
        if estado in CERRADOS:
            cuerpo["status"] = "completed"
        self._req("PATCH", f"/lists/{t['lista_id']}/tasks/{t['google_id']}", json=cuerpo)

    # ------------------------------------------------------------ puente con Next Actions
    def _crear_pendiente(self, t: dict, tipo: str, pregunta: str) -> bool:
        """Crea en Next Actions la tarea que dice que se pide. True si se creo; False si no hay lista (entonces se pregunta por las notas)."""
        self._cerrar_pendiente(t)
        lista = self._buscar_lista(self.siguientes)
        if lista is None:
            return False
        titulo = ("Responder a Claude: " if tipo == "contexto" else "Validar (Claude): ") + t["titulo"]
        notas = (f"REQUEST: {t['titulo']}\n\n" + pregunta[:1500] + ("\n\nWrite SI or NO below." if tipo == "aprobacion" else "") + f"\n\n{RESPUESTA}\n")
        nueva = self._req("POST", f"/lists/{lista['id']}/tasks", json={"title": titulo[:200], "notes": notas})
        self.almacen.poner(t["id"], pendiente={"lista": lista["id"], "task": nueva["id"], "tipo": tipo, "pregunta": pregunta[:1500]})
        return True

    def _cerrar_pendiente(self, t: dict) -> None:
        p = t.get("pendiente")
        if not p:
            return
        try:
            self._req("PATCH", f"/lists/{p['lista']}/tasks/{p['task']}", json={"status": "completed"})
        except ErrorFuente:
            pass
        self.almacen.poner(t["id"], pendiente=None)

    def resolver_pendientes(self) -> int:
        """Lee las tareas de Next Actions que ya marcaste como hechas y devuelve tu respuesta al hilo. Un SI/NO dudoso NUNCA aprueba."""
        n = 0
        for t in list(self.almacen.tareas().values()):
            p = t.get("pendiente")
            if not p or t.get("estado") not in ("espera_usuario", "necesita_ok"):
                continue
            try:
                g = self._req("GET", f"/lists/{p['lista']}/tasks/{p['task']}")
            except ErrorFuente as e:
                if str(e) == "not found":
                    self.almacen.poner(t["id"], pendiente=None)      # la borraste: la pregunta sigue esperando en las notas
                continue
            if g.get("status") != "completed":
                continue
            resp = respuesta_de(g.get("notes"), p.get("pregunta", ""))
            if p.get("tipo") == "aprobacion":
                dec = decision_de(resp)
                if dec is None:
                    self._req("PATCH", f"/lists/{p['lista']}/tasks/{p['task']}", json={"status": "needsAction", "completed": None,
                                                                                         "notes": p.get("pregunta", "") + f"\n\nI did not understand that. Write SI or NO below.\n\n{RESPUESTA}\n"})
                    continue
                self.almacen.mensaje(t["id"], "usuario", ("Aprobado." if dec else "Rechazado.") + (f" {resp}" if resp and len(resp.split()) > 1 else ""))
                self.almacen.poner(t["id"], estado="aprobada" if dec else "rechazada", pendiente=None)
            elif resp:
                self.almacen.mensaje(t["id"], "usuario", resp)
                self.almacen.poner(t["id"], estado="respondida", pendiente=None)
            else:
                self._req("PATCH", f"/lists/{p['lista']}/tasks/{p['task']}", json={"status": "needsAction", "completed": None})
                continue
            n += 1
        return n

    # ------------------------------------------------------------ pantalla y tarjeta de conexion
    def tareas(self, sincronizar: bool = False) -> dict:
        if sincronizar:
            try:
                self.sincronizar()
            except OSError:                                      # la interfaz monta /work de solo lectura: se lee Google en vivo y se mezcla
                return {"items": self._vista_en_vivo()}
        ts = list(self.almacen.tareas().values())
        abiertas = sorted((t for t in ts if t["estado"] in ABIERTOS), key=lambda x: x.get("creado", ""))
        cerradas = sorted((t for t in ts if t["estado"] in CERRADOS), key=lambda x: x.get("actualizado", ""), reverse=True)[:8]
        return {"items": [self._fila(t) for t in abiertas + cerradas]}

    @staticmethod
    def _fila(t: dict) -> dict:
        return {"id": t["id"], "titulo": t["titulo"], "estado": t["estado"], "intentos": t.get("intentos", 0), "ultima_corrida": t.get("ultima_corrida"),
                "actualizado": t.get("actualizado"), "resumen": t.get("resumen", "")}

    def _vista_en_vivo(self) -> list[dict]:
        lista = self._buscar_lista(self.lista)
        locales = self.almacen.tareas()
        out = []
        for t in self._tareas_de(lista["id"]) if lista else []:
            if not (t.get("title") or "").strip() or t.get("status") == "completed":
                continue
            loc = locales.get(PREFIJO + t["id"])
            out.append(self._fila(loc) if loc else {"id": PREFIJO + t["id"], "titulo": t["title"].strip(), "estado": "nueva", "intentos": 0,
                                                    "ultima_corrida": None, "actualizado": t.get("updated"), "resumen": ""})
        return out

    def estado(self) -> dict:
        if not self.auth.configurado():
            return {"connected": False, "error": "Save the Google client ID and secret first."}
        if not self.auth.conectado():
            return {"connected": False, "error": "Not connected: press Connect Google."}
        return {"connected": True, "error": self.almacen.meta().get("error"), "email": self.auth.email(), "synced": self.almacen.meta().get("sincronizado")}
