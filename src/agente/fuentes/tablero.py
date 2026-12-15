"""Logica comun de las fuentes tipo tablero (GitHub Projects, Azure DevOps): una columna/estado "listo" es la bandeja del agente.

- Un item en el estado `listo` es una tarea nueva. El resultado se deja como COMENTARIO del item (con una marca para reconocerlo,
  porque el token suele ser tuyo) y el item se mueve de estado: hecha -> `revision` (con el PR), pregunta o aprobacion -> `pregunta`,
  ya estaba -> `hecho`. Un estado sin nombre en la configuracion simplemente no se mueve.
- Tu respuesta es un comentario nuevo en el item, despues del ultimo del agente. Una aprobacion dudosa NUNCA aprueba: se vuelve a preguntar.
- Un item movido a `hecho` por ti se cierra; movido de vuelta a `listo`, se reabre.
Cada adaptador solo pone el transporte: `_items`, `_mover`, `_comentar`."""
from __future__ import annotations

import hashlib
import logging
import re
import uuid
from datetime import datetime, timedelta, timezone

from .base import ErrorFuente, Fuente
from .estados import ABIERTOS, CERRADOS, PARA_EL_AGENTE, RESULTADOS, decision_de, resumen_de
from .local import Almacen, ahora

log = logging.getLogger("agente.fuentes.tablero")
MARCA = "<!-- memo-agente -->"
RECLAMO_RE = re.compile(r"<!-- memo-agente:claim(-fin)? id=(\S+) corrida=(\S+)(?: ts=(\S+))? -->")
RECLAMO_MINUTOS = 15                   # E2: sin latido en este tiempo el reclamo caduca y el ticket se libera
LATIDO_SEGUNDOS = 300


def _utc() -> datetime:
    """Hora UTC (los tests la sustituyen)."""
    return datetime.now(timezone.utc)


def _ts(d: datetime) -> str:
    return d.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def reclamos(comentarios) -> dict:
    """E2: {(agente, corrida): {agente, corrida, desde, ultimo, cerrado}} desde las marcas `memo-agente:claim` de los comentarios.
    `desde` (quien reclamo primero) usa la hora del comentario en el tablero si la hay: es un reloj comun a las dos instancias."""
    out: dict = {}
    for c in comentarios or []:
        for fin, aid, cid, ts in RECLAMO_RE.findall(c.get("texto") or ""):
            r = out.setdefault((aid, cid), {"agente": aid, "corrida": cid, "desde": None, "ultimo": None, "cerrado": False})
            if fin:
                r["cerrado"] = True
            elif ts:
                orden = str(c.get("creado") or ts)
                r["desde"] = min(x for x in (r["desde"], orden) if x)
                r["ultimo"] = max(x for x in (r["ultimo"], ts) if x)
    return out


def vigentes(comentarios, minutos: float) -> list[dict]:
    """Reclamos abiertos con latido reciente; el primero gana (el mas antiguo; empate: el id menor)."""
    corte = _ts(_utc() - timedelta(minutes=minutos))
    vivos = [r for r in reclamos(comentarios).values() if not r["cerrado"] and r["ultimo"] and r["ultimo"] > corte]
    return sorted(vivos, key=lambda r: (r["desde"], r["agente"]))


def caducado(comentarios, minutos: float) -> bool:
    """Hay un reclamo abierto sin latido (su instancia murio) y ninguno vigente."""
    abiertos = [r for r in reclamos(comentarios).values() if not r["cerrado"] and r["ultimo"]]
    return bool(abiertos) and not vigentes(comentarios, minutos)

ESTADOS_DEFECTO = {"listo": "Ready", "en_curso": "In progress", "pregunta": "Needs info", "revision": "In review", "hecho": "Done"}

def _si(v) -> bool:
    return v is True or str(v).strip().lower() in ("1", "true", "si", "sí", "yes", "on")


CAMPOS_AVANCE = ("iteracion", "padre", "contenido", "hijos", "hijos_hechos")   # D3: lo que guarda sincronizar() para el panel de activos


class FuenteTablero(Fuente):
    prefijo = "x-"
    etiqueta = "Board"
    marca = MARCA                      # texto que identifica los comentarios del agente (Azure DevOps borra los comentarios HTML: usa uno visible)
    con_dueno = False                  # el adaptador lee `asignados` y se calcula `owner` (C2); Azure DevOps aun no

    def __init__(self, cfg, spec: dict, local):
        super().__init__(local)
        self.cfg, self.spec = cfg, spec
        self.id = str(spec.get("id") or self.tipo[:3])
        self.estados = {**ESTADOS_DEFECTO, **{k: str(v) for k, v in (spec.get("estados") or {}).items() if k in ESTADOS_DEFECTO}}
        self.almacen = Almacen(cfg.workdir, self.id)

    # --- transporte (lo implementa cada adaptador)
    def _items(self) -> list[dict]:
        """[{key, titulo, cuerpo, estado, comentarios:[{id, autor, texto, creado}], repo, url, etiquetas}]"""
        raise NotImplementedError

    def _mover(self, tarea: dict, estado: str) -> None:
        raise NotImplementedError

    def _comentar(self, tarea: dict, texto: str) -> None:
        raise NotImplementedError

    def _comentarios(self, key: str) -> list[dict]:
        return []

    def _configurado(self) -> str | None:
        """None si todo esta; si no, el motivo para mostrar en la tarjeta."""
        return None

    # --- comun
    def _tid(self, key: str) -> str:
        t = self.prefijo + str(key)
        return t if len(t) <= 60 and all(c.isalnum() or c in "_-" for c in t) else self.prefijo + hashlib.sha1(str(key).encode()).hexdigest()[:20]

    def _titulo(self, it: dict) -> str:
        """Si el item no trae etiqueta de proyecto, se la pone: `[proyecto][repo]` si el repo esta registrado, o `[nombre-del-repo]`."""
        titulo = (it.get("titulo") or "").strip()
        if titulo.startswith("["):
            return titulo
        etiqueta = it.get("etiqueta") or self._etiqueta_de_repo(it.get("repo"))
        return f"{etiqueta} {titulo}".strip()

    def _etiqueta_de_repo(self, repo: str | None) -> str:
        if not repo:
            return f"[{self.spec['proyecto']}]" if self.spec.get("proyecto") else ""
        from .. import proyectos
        for p in proyectos.cargar_proyectos(self.cfg.config_dir, self.cfg.ajustes_dir).values():
            r = next((x for x in p.repos if x.repo.lower() == repo.lower()), None)
            if r:
                return f"[{p.id}]" if r.alias == p.alias_principal else f"[{p.id}][{r.alias}]"
        return f"[{repo.split('/')[-1].lower()}]"

    def _contexto_dueno(self) -> tuple[dict, object]:
        from .. import equipos, proyectos
        return proyectos.cargar_proyectos(self.cfg.config_dir, self.cfg.ajustes_dir), equipos.cargar_equipos(self.cfg.ajustes_dir)

    def _dueno(self, titulo: str, asignados, ctx=None):
        from .. import equipos, proyectos
        ps, m = ctx or self._contexto_dueno()
        return equipos.dueno(asignados or [], proyectos.resolver(titulo or "", ps).proyecto, m, self.spec.get("owner"))

    def sincronizar(self) -> dict:
        try:
            items = self._items()
        except ErrorFuente as e:
            self.almacen.modificar(lambda d: d["meta"].update(error=str(e)[:300], error_en=ahora()))
            raise
        if self.compartido:
            self._adoptar_limite(items)
        ctx = self._contexto_dueno() if self.con_dueno else None
        listo, hecho = self.estados["listo"].lower(), self.estados["hecho"].lower()
        en_curso = (self.estados.get("en_curso") or "").lower()
        nuevas, vistos = 0, set()
        lectura = uuid.uuid4().hex[:10]                         # identifica ESTA lectura: lo que no aparece en ella no se trabaja, pero tampoco se borra
        for it in items:
            tid = self._tid(it["key"])
            vistos.add(tid)
            nombre = (it.get("estado") or "").strip().lower()
            loc = self.almacen.get(tid)
            titulo = self._titulo(it)
            dueno: dict = {"etiquetas": list(it.get("etiquetas") or [])}   # E1: `agente:<id>` dice que instancia lo trabaja
            if self.compartido:
                dueno["asignados"] = list(it.get("asignados") or [])
            if ctx is not None:                                 # se recalcula en cada lectura: una reasignacion se ve en la siguiente
                d = self._dueno(titulo, it.get("asignados"), ctx)
                dueno = {"owner": d.owner, "owner_origen": d.origen, "asignados": list(it.get("asignados") or [])}
            coms = self._coments(it) if self.compartido and nombre == en_curso else []
            libre = bool(coms) and caducado(coms, self.reclamo_minutos)   # E2: su instancia cayo
            if self.compartido:                                 # E3: quien lo tiene en curso (y su ultimo latido), para la interfaz
                v = next(iter(vigentes(coms, self.reclamo_minutos)), None) if coms else None
                dueno.update(reclamado_por=v["agente"] if v else None, latido=v["ultimo"] if v else None)
            if libre:
                log.info("%s: claim expired, %s is free again", self.id, tid)
            if loc is None:
                dueno.update({k: it.get(k) for k in CAMPOS_AVANCE})
                if nombre == listo or libre:
                    self.almacen.poner(tid, key=it["key"], titulo=titulo, notas=(it.get("cuerpo") or "")[:2000], repo=it.get("repo"), url=it.get("url"),
                                       estado="nueva", resumen="", accion=None, estado_tablero=nombre, estado_desde=ahora(), visto=lectura, **dueno)
                    nuevas += 1
                continue
            dueno.update({k: it.get(k) for k in CAMPOS_AVANCE})   # D3: iteracion y sub-tickets, se refrescan en cada lectura
            cambios: dict = {k: v for k, v in dueno.items() if loc.get(k) != v}
            previo = (loc.get("estado_tablero") or "").strip().lower()      # el ultimo estado que se vio del item en el tablero
            if nombre != previo:
                cambios.update(estado_tablero=nombre, estado_desde=ahora())     # C4: la «edad» en el estado actual
            if nombre == hecho and loc["estado"] not in CERRADOS:
                cambios.update(estado="hecha", resumen=loc.get("resumen") or "Closed on the board")
            elif libre and loc["estado"] in CERRADOS:
                cambios["estado"] = "nueva"
            elif nombre == listo and previo and previo != listo and loc["estado"] in CERRADOS:
                cambios["estado"] = "nueva"                         # lo moviste de vuelta a listo: el agente la retoma (si nunca salio de listo, no)
            if titulo != loc.get("titulo"):
                cambios["titulo"] = titulo
            if cambios:
                self.almacen.poner(tid, **cambios)
            if loc["estado"] in ("espera_usuario", "necesita_ok"):
                self._leer_respuesta(self.almacen.get(tid), it)
        self.almacen.marcar([i for i in vistos if self.almacen.get(i)], visto=lectura)
        # Un item que ya no sale (mas de 200 resultados, un WIQL que solo trae algunos estados, movido de proyecto) NO se borra: su pregunta y su
        # hilo siguen ahi por si vuelve. Solo se limpian las ya cerradas y viejas.
        corte = (datetime.now(timezone.utc) - timedelta(days=90)).replace(tzinfo=None).isoformat(timespec="seconds")
        viejas = [k for k, t in self.almacen.tareas().items() if k.startswith(self.prefijo) and k not in vistos and t.get("estado") in CERRADOS
                  and t.get("actualizado", "") < corte]
        if viejas:
            self.almacen.quitar(viejas)
        self.almacen.modificar(lambda d: d["meta"].update(sincronizado=ahora(), error=None, lectura=lectura))
        return {"nuevas": nuevas, "descartadas": len(viejas)}

    def _coments(self, it: dict) -> list[dict]:
        coments = it.get("comentarios")
        if coments is None:                                         # algunos tableros solo dan los comentarios bajo demanda
            coments = self._comentarios(it["key"])
        return coments or []

    def _leer_respuesta(self, t: dict, it: dict) -> None:
        coments = self._coments(it)
        coments = sorted(coments, key=lambda c: c.get("creado", ""))
        ult = max((i for i, c in enumerate(coments) if self.marca in (c.get("texto") or "")), default=-1)
        mios = [c["texto"].strip() for c in coments[ult + 1:] if self.marca not in (c.get("texto") or "") and c.get("texto", "").strip()]
        if not mios:
            return
        texto = "\n\n".join(mios)
        if t["estado"] == "necesita_ok":
            dec = decision_de(mios[0])
            if dec is None:
                self._comentar(t, f"{self.marca}\nI did not understand that. Reply SI or NO.")
                return
            self.almacen.mensaje(t["id"], "usuario", ("Aprobado." if dec else "Rechazado.") + (f" {texto}" if len(texto.split()) > 1 else ""))
            self.almacen.poner(t["id"], estado="aprobada" if dec else "rechazada")
        else:
            self.almacen.mensaje(t["id"], "usuario", texto)
            self.almacen.poner(t["id"], estado="respondida")

    def pendientes(self) -> list[dict]:
        self.sincronizar()
        lectura = self.almacen.meta().get("lectura")
        mio = self._filtro_compartido()
        out = []
        for t in sorted(self.almacen.tareas().values(), key=lambda x: x.get("creado", "")):
            if t.get("estado") in PARA_EL_AGENTE and t.get("visto") == lectura:           # solo lo que el tablero devolvio en ESTA lectura
                if mio is not None and not mio(t):
                    continue
                out.append({"id": t["id"], "titulo": t["titulo"], "notas": t.get("notas", ""), "estado": t["estado"], "accion": t.get("accion"),
                            "intentos": t.get("intentos", 0), "owner": t.get("owner"), "asignados": list(t.get("asignados") or []), "hilo":[{"rol": m["rol"], "texto": m["texto"]} for m in self.almacen.mensajes(t["id"])]})
        return out

    @property
    def compartido(self) -> bool:
        return _si(self.spec.get("compartido"))

    def _filtro_compartido(self):
        """E1: en un tablero compartido, una funcion `t -> bool` que dice si el ticket es de esta instancia; None = modo de siempre.
        Lo que no es mio no se toca (ni tarjeta ni tokens): solo queda `motivo: no_asignado` y `de` (a quien pertenece)."""
        if not self.compartido:
            return None
        from .. import equipos
        m, aid, sin = equipos.cargar_equipos(self.cfg.ajustes_dir), equipos.agente_id(), _si(self.spec.get("toma_sin_asignar"))

        def mio(t: dict) -> bool:
            a = equipos.asignacion(t.get("asignados"), t.get("etiquetas"), aid, m, sin)
            motivo = None if a.mio else "no_asignado"
            if t.get("motivo") != motivo or (motivo and t.get("de") != a.de):
                self.almacen.poner(t["id"], motivo=motivo, de=a.de if motivo else None)
                if motivo:
                    log.info("%s: not mine (%s belongs to %s)", aid, t["id"], a.de or "nobody")
                    self.almacen.mensaje(t["id"], "sistema", f"Skipped: assigned to {a.de}" if a.de else "Skipped: not assigned")   # E3
            return a.mio
        return mio

    # --- E2: reclamo de un ticket en un tablero compartido (el canal es el propio tablero, sin servidor aparte)
    @property
    def reclamo_minutos(self) -> float:
        try:
            return max(1.0, float(self.spec.get("reclamo_minutos") or RECLAMO_MINUTOS))
        except (TypeError, ValueError):
            return float(RECLAMO_MINUTOS)

    def _releer(self, t: dict) -> list[dict]:
        """Comentarios frescos del item: se relee el tablero, lo guardado puede estar viejo."""
        it = next((i for i in self._items() if str(i["key"]) == str(t.get("key"))), None)
        return self._coments(it) if it else []

    def _marca_reclamo(self, aid: str, corrida_id: str, fin: bool = False) -> str:
        if fin:
            return f"{self.marca}\n<!-- memo-agente:claim-fin id={aid} corrida={corrida_id} -->"
        return f"{self.marca}\n<!-- memo-agente:claim id={aid} corrida={corrida_id} ts={_ts(_utc())} -->"

    def iniciar(self, tarea_id: str, corrida_id: str) -> dict:
        """Reclama el ticket antes de gastar: `{"ok": True}` o `{"ok": False, "ya_iniciado_por": <id>}`.
        Sin `compartido` no hace nada. Si dos reclaman a la vez gana el mas antiguo (empate: id menor) y el otro se retira."""
        t = self.almacen.get(tarea_id)
        if not self.compartido or t is None:
            return {"ok": True}
        from .. import equipos
        aid = equipos.agente_id()
        otros = [r for r in vigentes(self._releer(t), self.reclamo_minutos) if r["agente"] != aid]
        if otros:
            return self._ceder(t, otros[0]["agente"])
        self._comentar(t, self._marca_reclamo(aid, corrida_id))
        if self.estados.get("en_curso"):
            self._mover(t, self.estados["en_curso"])
        ganador = next(iter(vigentes(self._releer(t), self.reclamo_minutos)), None)
        if ganador and ganador["agente"] != aid:              # carrera: el otro reclamo es mas antiguo; me retiro sin gastar
            self._comentar(t, self._marca_reclamo(aid, corrida_id, fin=True))
            return self._ceder(t, ganador["agente"])
        self.almacen.poner(tarea_id, reclamo={"corrida": corrida_id, "agente": aid}, ya_iniciado_por=None)
        return {"ok": True}

    def _ceder(self, t: dict, otro: str) -> dict:
        log.info("%s: %s is already being worked by %s", self.id, t["id"], otro)
        self.almacen.poner(t["id"], ya_iniciado_por=otro)
        self.almacen.mensaje(t["id"], "sistema", f"Skipped: running on {otro}")   # E3
        return {"ok": False, "ya_iniciado_por": otro}

    # --- E4: limite del plan compartido (misma suscripcion): se avisa en la epica o en `limite_item`
    def _item_limite(self, items: list[dict]) -> dict | None:
        """El item donde se publica el limite: `limite_item` (key, URL o numero de issue) o, si no, la epica (el item con mas
        sub-issues; empate: la URL menor). Las dos instancias leen el mismo tablero, asi que eligen el mismo."""
        fijo = str(self.spec.get("limite_item") or "").strip()
        if fijo:
            return next((i for i in items if fijo in (str(i.get("key")), str(i.get("url") or ""))
                         or str(i.get("url") or "").rstrip("/").endswith("/" + fijo.lstrip("#"))), None)
        epicas = [i for i in items if int(i.get("hijos") or 0) > 0]
        return min(epicas, key=lambda i: (-int(i.get("hijos") or 0), str(i.get("url") or i.get("key")))) if epicas else None

    def _adoptar_limite(self, items: list[dict]) -> None:
        from .. import limite_plan
        it = self._item_limite(items)
        if it:
            try:
                limite_plan.adoptar(self.cfg.workdir, self._coments(it))
            except ErrorFuente as e:
                log.warning("%s: could not read the plan-limit marker: %s", self.id, e)

    def publicar_limite(self, hasta: str, agente: str) -> bool:
        """Comenta la marca `plan-limit` si no hay ya una vigente igual o mas tardia (dos instancias no se pisan ni duplican)."""
        if not self.compartido:
            return False
        from .. import limite_plan
        it = self._item_limite(self._items())
        if it is None:
            log.warning("%s: no epic or `limite_item` to publish the plan limit on", self.id)
            return False
        previo = limite_plan.de_comentarios(self._coments(it))
        if previo and limite_plan._ts(previo["hasta"]) >= hasta:
            return False
        self._comentar(it, f"{self.marca}\n{limite_plan.marca(hasta, agente)}\nPlan limit reached on {agente}: paused until {hasta} (UTC).")
        return True

    def latido(self, tarea_id: str) -> None:
        """Renueva el reclamo mientras se trabaja (cada `LATIDO_SEGUNDOS`)."""
        t = self.almacen.get(tarea_id)
        r = (t or {}).get("reclamo")
        if self.compartido and r:
            self._comentar(t, self._marca_reclamo(r["agente"], r["corrida"]))

    def soltar(self, tarea_id: str) -> None:
        """Cierra el reclamo si sigue abierto (la tarea fallo sin escribir resultado): el ticket queda libre al instante."""
        t = self.almacen.get(tarea_id)
        if t:
            self._cerrar_reclamo(t)

    def _cerrar_reclamo(self, t: dict) -> None:
        r = t.get("reclamo")
        if self.compartido and r:
            self._comentar(t, self._marca_reclamo(r["agente"], r["corrida"], fin=True))
            self.almacen.poner(t["id"], reclamo=None)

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
                           accion=cuerpo.get("accion") if estado == "necesita_ok" else None,
                           **({"pr": str(cuerpo["pr"])[:300]} if cuerpo.get("pr") else {}))      # C4: el PR entregado, para la vista del lider
        t = self.almacen.get(tarea_id)
        extra = "\n\nReply SI or NO in a comment." if estado == "necesita_ok" else ("\n\nAnswer in a comment." if estado == "espera_usuario" else "")
        destino = {"hecha": "revision", "ya_esta": "hecho", "espera_usuario": "pregunta", "necesita_ok": "pregunta"}[estado]
        menciones = ""
        if self.con_dueno and estado in ("espera_usuario", "necesita_ok") and (t.get("asignados") or t.get("owner_origen")):
            # solo logins que salieron de `assignees` o de equipos.json (los valida `equipos.dueno`), nunca texto libre
            menciones = "".join(f"@{x} " for x in self._dueno(t.get("titulo", ""), t.get("asignados")).notificar)
        try:
            self._comentar(t, f"{self.marca}\n{menciones}**[{estado}]** {mensaje}{extra}")
            self._cerrar_reclamo(t)                               # E2: el resultado ya esta escrito; el ticket queda libre
            nuevo = self.estados.get(destino)
            if nuevo:
                self._mover(t, nuevo)
            final = nuevo or self.estados["listo"]
            previo = (t.get("estado_tablero") or "").strip().lower()
            self.almacen.poner(tarea_id, estado_tablero=final,         # para no reabrir lo que no movimos
                               **({"estado_desde": ahora()} if final.strip().lower() != previo else {}))
        except ErrorFuente as e:                                # el resultado ya quedo guardado; el tablero se reintenta en la proxima vuelta
            log.warning("no pude escribir en %s: %s", self.id, e)
        return {"estado": estado}

    def tareas(self, sincronizar: bool = False) -> dict:
        if sincronizar:
            try:
                self.sincronizar()
            except OSError:                                     # la interfaz monta /work de solo lectura: se lee el tablero en vivo
                return {"items": self._vista_en_vivo()}
        ts = list(self.almacen.tareas().values())
        abiertas = sorted((t for t in ts if t["estado"] in ABIERTOS), key=lambda x: x.get("creado", ""))
        cerradas = sorted((t for t in ts if t["estado"] in CERRADOS), key=lambda x: x.get("actualizado", ""), reverse=True)[:8]
        return {"items": [self._fila(t) for t in abiertas + cerradas]}

    def clave_estado(self, nombre: str | None) -> str | None:
        """`listo|en_curso|pregunta|revision|hecho` segun los nombres configurados en `self.estados` (nunca en duro)."""
        n = (nombre or "").strip().lower()
        return next((k for k, v in self.estados.items() if v.strip().lower() == n), None) if n else None

    def _fila(self, t: dict) -> dict:
        clave = self.clave_estado(t.get("estado_tablero"))
        return {"id": t["id"], "titulo": t["titulo"], "estado": t["estado"], "intentos": t.get("intentos", 0), "ultima_corrida": t.get("ultima_corrida"),
                "actualizado": t.get("actualizado"), "resumen": t.get("resumen", ""),
                "owner": t.get("owner"), "owner_origen": t.get("owner_origen"), "asignados": list(t.get("asignados") or []),
                "estado_tablero": self.estados[clave] if clave else t.get("estado_tablero"), "estado_tablero_clave": clave,
                "estado_desde": t.get("estado_desde"), "pr": t.get("pr"), "url": t.get("url"), "iteracion": t.get("iteracion"),
                # E3: quien lo tiene (reclamo vigente) y a quien pertenece (E1); solo con `compartido`
                "compartido": self.compartido, "reclamado_por": t.get("reclamado_por"), "latido": t.get("latido"),
                "motivo": t.get("motivo"), "de": t.get("de")}

    def _vista_en_vivo(self) -> list[dict]:
        locales, listo = self.almacen.tareas(), self.estados["listo"].lower()
        out = []
        for it in self._items():
            tid = self._tid(it["key"])
            loc = locales.get(tid)
            if loc:
                out.append(self._fila(loc))
            elif (it.get("estado") or "").strip().lower() == listo:
                out.append({"id": tid, "titulo": self._titulo(it), "estado": "nueva", "intentos": 0, "ultima_corrida": None, "actualizado": None, "resumen": "",
                            "iteracion": it.get("iteracion")})
        return out

    def filas_avance(self) -> list[dict]:
        """Todos los items del tablero (no solo los de `listo`) con lo que usa `avance.activos` (D3). En vivo; sin red, lo del almacen."""
        locales = self.almacen.tareas()
        try:
            items = self._items()
        except Exception:  # noqa: BLE001 - sin red o sin token: lo ultimo sincronizado
            return [{**t, "clave": self.clave_estado(t.get("estado_tablero")), "spent": int(t.get("tokens") or 0)}
                    for k, t in locales.items() if k.startswith(self.prefijo)]
        ctx = self._contexto_dueno() if self.con_dueno else None
        out = []
        for it in items:
            tid, titulo = self._tid(it["key"]), self._titulo(it)
            loc = locales.get(tid) or {}
            owner = self._dueno(titulo, it.get("asignados"), ctx).owner if ctx is not None else loc.get("owner")
            out.append({"id": tid, "titulo": titulo, "url": it.get("url"), "clave": self.clave_estado(it.get("estado")), "estado_tablero": it.get("estado"),
                        "estado": loc.get("estado"), "owner": owner, "spent": int(loc.get("tokens") or 0), **{k: it.get(k) for k in CAMPOS_AVANCE}})
        return out

    def estado(self) -> dict:
        motivo = self._configurado()
        if motivo:
            return {"connected": False, "error": motivo}
        return {"connected": True, "error": self.almacen.meta().get("error"), "synced": self.almacen.meta().get("sincronizado")}
