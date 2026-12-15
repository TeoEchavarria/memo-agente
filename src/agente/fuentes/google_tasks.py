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
import re
import time
from pathlib import Path
from urllib.parse import urlencode

import httpx

from .base import ErrorFuente, Fuente
from .estados import (ABIERTOS, CERRADOS, PARA_EL_AGENTE, RESPUESTA, RESULTADOS, decision_de, partir_notas, respuesta_de,
                      resumen_de, unir_notas)
from .local import Almacen, ahora, escribir_json, leer_json, recordar_vivo, vivo_vigente

log = logging.getLogger("agente.fuentes.google")
AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
TASKS_API = "https://tasks.googleapis.com/tasks/v1"
USERINFO_URL = "https://openidconnect.googleapis.com/v1/userinfo"
SCOPES = ["openid", "email", "https://www.googleapis.com/auth/tasks"]
PREFIJO = "g-"
MAX_RESUMEN = 900
_STATUS = re.compile(r"status\s*:\s*(\w+)", re.I)
CIERRES = {"close", "closed", "cerrado", "cerrada", "done", "ok", "validado", "validada"}


def titulo_validacion(titulo: str, prs: list) -> str:
    """`[fime] [fime] 3 status : Open`: las etiquetas de la tarea, el numero del PR (varios: `3+5`) y el estado. Cambiar `Open` por `CLOSE` valida."""
    m = re.match(r"^((?:\s*\[[^\]]+\])+)", titulo or "")
    etiquetas = " ".join(re.findall(r"\[[^\]]+\]", m.group(1))) if m else ""
    numeros = "+".join(u.rstrip("/").rsplit("/", 1)[-1] for u in prs if u.rstrip("/").rsplit("/", 1)[-1].isdigit()) or "PR"
    return f"{etiquetas} {numeros} status : Open".strip() if etiquetas else f"PR {numeros} status : Open"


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
    cierra_hilo_al_validar = True      # el hilo de una solicitud entregada sigue ABIERTO hasta que se valide (lo cierra `al_validar`)

    def __init__(self, cfg, spec: dict, local, cliente: httpx.Client | None = None, al_validar=None):
        super().__init__(local)
        self.al_validar = al_validar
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
                    self.almacen.poner(tid, google_id=t["id"], lista_id=lista["id"], titulo=titulo, notas=propias, estado="nueva", resumen="", accion=None, url=t.get("webViewLink") or "")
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
            if t.get("webViewLink") and t["webViewLink"] != loc.get("url"):
                cambios["url"] = t["webViewLink"]                # enlace al ticket en la web de Google Tasks (si la API lo trae)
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
            prs = [str(u) for u in (cuerpo.get("prs") or []) if str(u).startswith("http")][:8]
            if estado == "hecha" and prs:
                self.almacen.poner(tarea_id, entrega={"prs": prs, "resumen": str(cuerpo.get("hilo_resumen") or resumen_de(mensaje))[:1800],
                                                      "titular": str(cuerpo.get("hilo_titular") or "")[:140]})                                      # hay algo que revisar: la tarea de CLAUDE sale y nace una de VALIDAR
                if cuerpo.get("auto_validar"):                       # el proyecto confia en los cambios: sin tarea de validar, se da por validada ya
                    self._cerrar_pendiente(t)
                    self._borrar_original(t)
                    self.almacen.poner(tarea_id, validada=ahora(), auto_validada=True)
                    if self.al_validar:
                        try:
                            self.al_validar(self.almacen.get(tarea_id))
                        except Exception as e:  # noqa: BLE001 - la validacion ya quedo anotada; cerrar el hilo no debe tumbar el resultado
                            log.warning("no pude cerrar el hilo de %s: %s", tarea_id, e)
                elif self._crear_pendiente(t, "validacion", mensaje, prs=prs):
                    self._borrar_original(self.almacen.get(tarea_id))
                else:
                    self._cerrar_pendiente(t)
                    self._borrar_original(t)
            elif estado in ("espera_usuario", "necesita_ok"):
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
    def _crear_pendiente(self, t: dict, tipo: str, pregunta: str, prs: list | None = None) -> bool:
        """Crea en Next Actions la tarea que dice que se pide. True si se creo; False si no hay lista (entonces se pregunta por las notas)."""
        self._cerrar_pendiente(t)
        lista = self._buscar_lista(self.siguientes)
        if lista is None:
            return False
        titulo = ("Responder a Claude: " if tipo == "contexto" else "Validar (Claude): ") + t["titulo"]
        if tipo == "validacion":                                 # minima: el titulo dice que PR y su estado; la descripcion, solo el enlace. Lo demas esta en el PR.
            titulo = titulo_validacion(t["titulo"], prs or [])
            notas = "\n".join(prs or [])
        else:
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
            if not p or (t.get("estado") not in ("espera_usuario", "necesita_ok") and p.get("tipo") != "validacion"):
                continue
            try:
                g = self._req("GET", f"/lists/{p['lista']}/tasks/{p['task']}")
            except ErrorFuente as e:
                if str(e) == "not found":
                    self.almacen.poner(t["id"], pendiente=None)      # la borraste: la pregunta sigue esperando en las notas
                continue
            if p.get("tipo") == "validacion":
                m = _STATUS.search(g.get("title") or "")
                por_titulo = bool(m and m.group(1).lower() in CIERRES)         # cambiaste `status : Open` por `CLOSE`
                if not por_titulo and g.get("status") != "completed":
                    continue                                                   # sigue abierta
                extra = " ".join(l.strip() for l in (g.get("notes") or "").splitlines() if l.strip() and "http" not in l).strip()
                self.almacen.poner(t["id"], pendiente=None)
                if g.get("status") != "completed":
                    self._req("PATCH", f"/lists/{p['lista']}/tasks/{p['task']}", json={"status": "completed"})
                if extra and not por_titulo:                                   # la marcaste hecha con texto: pides cambios, vuelve al agente sobre la misma rama
                    self.almacen.mensaje(t["id"], "usuario", "Changes requested on the pull request: " + extra)
                    self.almacen.poner(t["id"], estado="respondida")
                else:                                                          # validado: se cierra el hilo
                    self.almacen.mensaje(t["id"], "usuario", "Validated." + (f" {extra}" if extra else ""))
                    self.almacen.poner(t["id"], validada=ahora())
                    if self.al_validar:
                        try:
                            self.al_validar(self.almacen.get(t["id"]))
                        except Exception as e:  # noqa: BLE001 - cerrar el hilo es secundario: nunca rompe la sincronizacion
                            log.warning("no pude cerrar el hilo de %s: %s", t["id"], e)
                n += 1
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

    # ------------------------------------------------------------ responder desde la interfaz
    def crear(self, titulo: str, notas: str = "") -> dict:
        """Una tarea nueva en la lista de entrada (CLAUDE): el agente la toma en su siguiente vuelta, igual que si la hubieras escrito en Google Tasks."""
        titulo = " ".join(str(titulo).split())[:200]
        if not titulo:
            raise ValueError("Write a title.")
        lista = self._buscar_lista(self.lista)
        if lista is None:
            raise ErrorFuente(f"The Google Tasks list {self.lista} does not exist.")
        nueva = self._req("POST", f"/lists/{lista['id']}/tasks", json={"title": titulo, "notes": str(notas or "").strip()[:1500]})
        return {"id": PREFIJO + nueva["id"]}

    def responder(self, tarea_id: str, accion: str, texto: str = "") -> dict:
        """Escribe en Google lo que el resolver del agente ya sabe leer: no hay una segunda via. El agente lo recoge en su siguiente vuelta."""
        if accion not in ("answer", "approve", "reject", "validate", "changes"):
            raise ValueError("Unknown action.")
        t = self.almacen.get(tarea_id)
        if t is None:
            raise KeyError(tarea_id)
        texto = (texto or "").strip()[:1500]
        p = t.get("pendiente")
        if not p:                                                          # sin Next Actions la pregunta vive en las notas de la tarea de CLAUDE
            if accion != "answer" or t.get("estado") != "espera_usuario" or t.get("google_borrada") or not texto:
                raise ValueError("Nothing is waiting for you on this request.")
            g = self._req("GET", f"/lists/{t['lista_id']}/tasks/{t['google_id']}")
            propias, agente = partir_notas(g.get("notes"))
            self._req("PATCH", f"/lists/{t['lista_id']}/tasks/{t['google_id']}", json={"notes": unir_notas((propias + "\n" + texto).strip(), agente)})
            return {"ok": True}
        ruta, tipo = f"/lists/{p['lista']}/tasks/{p['task']}", p.get("tipo")
        g = self._req("GET", ruta)
        if tipo == "validacion":
            if accion == "validate":
                titulo = _STATUS.sub("status : CLOSE", g.get("title") or "") if _STATUS.search(g.get("title") or "") else ((g.get("title") or "").strip() + " status : CLOSE")
                self._req("PATCH", ruta, json={"title": titulo, "status": "completed"})
            elif accion == "changes":
                if not texto:
                    raise ValueError("Say what should change.")
                enlaces = "\n".join(l for l in (g.get("notes") or "").splitlines() if "http" in l)
                self._req("PATCH", ruta, json={"notes": (enlaces + "\n" + texto).strip(), "status": "completed"})
            else:
                raise ValueError("This request is waiting for a validation.")
        elif tipo in ("contexto", "aprobacion"):
            if accion in ("approve", "reject"):
                if tipo != "aprobacion":
                    raise ValueError("This request is waiting for an answer, not an approval.")
                respuesta = ("SI" if accion == "approve" else "NO") + (f" {texto}" if texto else "")
            elif accion == "answer":
                if not texto:
                    raise ValueError("Write your answer.")
                respuesta = texto
            else:
                raise ValueError("This request is waiting for an answer.")
            self._req("PATCH", ruta, json={"notes": f"{p.get('pregunta', '')}\n\n{RESPUESTA}\n{respuesta}", "status": "completed"})
        else:
            raise ValueError("Nothing is waiting for you on this request.")
        return {"ok": True}

    # ------------------------------------------------------------ pantalla y tarjeta de conexion
    def tareas(self, sincronizar: bool = False) -> dict:
        if sincronizar:
            try:
                self.sincronizar()
            except OSError:                                      # la interfaz monta /work de solo lectura: se lee Google en vivo y se mezcla
                lista = self._buscar_lista(self.lista)
                remotas = self._tareas_de(lista["id"]) if lista else []
                recordar_vivo(self.id, remotas)
                return {"items": self._vista_en_vivo(remotas)}
        else:
            vivo = vivo_vigente(self.id, self.almacen.meta())    # el Refresh de hace un momento aun no esta en el almacen: no volver a lo viejo
            if vivo is not None:
                return {"items": self._vista_en_vivo(vivo)}
        return {"items": self._vista_local()}

    def _vista_local(self) -> list[dict]:
        ts = list(self.almacen.tareas().values())
        abiertas = sorted((t for t in ts if t["estado"] in ABIERTOS), key=lambda x: x.get("creado", ""))
        cerradas = sorted((t for t in ts if t["estado"] in CERRADOS), key=lambda x: x.get("actualizado", ""), reverse=True)[:8]
        return [self._fila(t) for t in abiertas + cerradas]

    @staticmethod
    def _fila(t: dict) -> dict:
        """Una fila para la pantalla. `awaiting` dice QUE espera de ti: validar un PR, contestar una pregunta o aprobar una accion."""
        p = t.get("pendiente") or {}
        awaiting = {"contexto": "pregunta", "aprobacion": "aprobacion", "validacion": "validacion"}.get(p.get("tipo")) or \
            ({"espera_usuario": "pregunta", "necesita_ok": "aprobacion"}.get(t["estado"]))
        return {"id": t["id"], "titulo": t["titulo"], "estado": t["estado"], "intentos": t.get("intentos", 0), "ultima_corrida": t.get("ultima_corrida"),
                "actualizado": t.get("actualizado"), "resumen": t.get("resumen", ""), "awaiting": awaiting,
                "prs": list((t.get("entrega") or {}).get("prs") or []), "pregunta": str(p.get("pregunta") or "")[:400], "url": t.get("url") or ""}

    def _vista_en_vivo(self, remotas: list[dict]) -> list[dict]:
        """Sin poder escribir en /work: lo que ya hay guardado (incluidos los tickets cuya tarea original se borro al procesarlos) mas lo que
        Google trae de nuevo (`remotas`). Las tareas que el agente creo (validacion, pregunta) no son tickets: son la pregunta de uno que ya esta en la lista."""
        locales = self.almacen.tareas()
        del_agente = {(l.get("pendiente") or {}).get("task") for l in locales.values()}
        out = self._vista_local()
        for t in remotas:
            if not (t.get("title") or "").strip() or t.get("status") == "completed" or PREFIJO + t["id"] in locales or t["id"] in del_agente:
                continue
            out.append({"id": PREFIJO + t["id"], "titulo": t["title"].strip(), "estado": "nueva", "intentos": 0, "ultima_corrida": None, "actualizado": t.get("updated"),
                        "resumen": "", "awaiting": None, "prs": [], "pregunta": "", "url": t.get("webViewLink") or ""})
        return out

    def estado(self) -> dict:
        if not self.auth.configurado():
            return {"connected": False, "error": "Save the Google client ID and secret first."}
        if not self.auth.conectado():
            return {"connected": False, "error": "Not connected: press Connect Google."}
        return {"connected": True, "error": self.almacen.meta().get("error"), "email": self.auth.email(), "synced": self.almacen.meta().get("sincronizado")}
