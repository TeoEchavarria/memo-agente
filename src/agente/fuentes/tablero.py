"""Logica comun de las fuentes tipo tablero (GitHub Projects, Azure DevOps): una columna/estado "listo" es la bandeja del agente.

- Un item en el estado `listo` es una tarea nueva. El resultado se deja como COMENTARIO del item (con una marca para reconocerlo,
  porque el token suele ser tuyo) y el item se mueve de estado: hecha -> `revision` (con el PR), pregunta o aprobacion -> `pregunta`,
  ya estaba -> `hecho`. Un estado sin nombre en la configuracion simplemente no se mueve.
- Tu respuesta es un comentario nuevo en el item, despues del ultimo del agente. Una aprobacion dudosa NUNCA aprueba: se vuelve a preguntar.
- Un item movido a `hecho` por ti se cierra; movido de vuelta a `listo`, se reabre.
Cada adaptador solo pone el transporte: `_items`, `_mover`, `_comentar`."""
from __future__ import annotations

import hashlib
import json
import logging
import re
import uuid
from datetime import datetime, timedelta, timezone

from .. import autopilot, dependencias
from .base import ErrorFuente, Fuente
from .estados import ABIERTOS, CERRADOS, PARA_EL_AGENTE, RESULTADOS, decision_de, resumen_de
from ..ejecutor import detectar_limite_plan
from .local import Almacen, ahora, limite_plan, recordar_vivo, vivo_vigente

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
        self.al_validar = None                  # callback al validar (cerrar el hilo, mergear): lo pone `fuentes.construir`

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

    @staticmethod
    def _jerarquia(it: dict) -> dict:
        """Epica (padre) e hijos del item, si el tablero los tiene (GitHub: sub-issues). `contenido` es el id del propio item para que sus hijos lo encuentren."""
        return {"contenido": it.get("contenido") or "", "padre": it.get("padre") or "", "hijos": int(it.get("hijos") or 0), "hijos_hechos": int(it.get("hijos_hechos") or 0)}

    def _lista_estados(self) -> list[str]:
        """Los estados que tiene ESTE tablero, en orden (lo que la pantalla ofrece para filtrar). Cada adaptador puede dar los reales del tablero."""
        return list(dict.fromkeys(v for v in self.estados.values() if v))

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
        self._purgar_eliminados()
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
            dueno["depende"] = dependencias.refs(it.get("cuerpo"), it.get("url"))      # `Depends on #12`: el orden (dependencias.py)
            if self.compartido:
                dueno["asignados"] = list(it.get("asignados") or [])
            if ctx is not None:                                 # se recalcula en cada lectura: una reasignacion se ve en la siguiente
                d = self._dueno(titulo, it.get("asignados"), ctx)
                dueno.update(owner=d.owner, owner_origen=d.origen, asignados=list(it.get("asignados") or []))
            coms = self._coments(it) if self.compartido and nombre == en_curso else []
            libre = bool(coms) and caducado(coms, self.reclamo_minutos)   # E2: su instancia cayo
            if self.compartido:                                 # E3: quien lo tiene en curso (y su ultimo latido), para la interfaz
                v = next(iter(vigentes(coms, self.reclamo_minutos)), None) if coms else None
                dueno.update(reclamado_por=v["agente"] if v else None, latido=v["ultimo"] if v else None)
            if libre:
                log.info("%s: claim expired, %s is free again", self.id, tid)
            if loc is None:
                dueno["iteracion"] = it.get("iteracion")
                dueno["cerrado"], dueno["razon_cierre"] = bool(it.get("cerrado")), it.get("razon_cierre")
                if nombre == listo or nombre != hecho or libre:             # todo el tablero se guarda para verlo; solo `listo` lo trabaja el agente
                    self.almacen.poner(tid, key=it["key"], titulo=titulo, notas=(it.get("cuerpo") or "")[:2000], repo=it.get("repo"), url=it.get("url"),
                                       estado="nueva" if nombre == listo or libre else "fuera", resumen="", accion=None, estado_tablero=nombre,
                                       estado_nombre=(it.get("estado") or "").strip(), estado_desde=ahora(), visto=lectura, **dueno, **self._jerarquia(it))
                    nuevas += nombre == listo or libre
                continue
            dueno["iteracion"] = it.get("iteracion")   # D3: iteracion (los sub-tickets los refresca `_jerarquia`), en cada lectura
            dueno["cerrado"], dueno["razon_cierre"] = bool(it.get("cerrado")), it.get("razon_cierre")      # el issue esta CERRADO en GitHub (Done no basta)
            cambios: dict = {k: v for k, v in dueno.items() if loc.get(k) != v}
            previo = (loc.get("estado_tablero") or "").strip().lower()      # el ultimo estado que se vio del item en el tablero
            if nombre != previo:
                cambios.update(estado_tablero=nombre, estado_desde=ahora())     # C4: la «edad» en el estado actual
            if (it.get("estado") or "").strip() != loc.get("estado_nombre", ""):
                cambios["estado_nombre"] = (it.get("estado") or "").strip()
            jer = self._jerarquia(it)
            if any(loc.get(k) != v for k, v in jer.items()):
                cambios.update(jer)                                         # el item cambio de epica o gano/perdio hijos
            if loc["estado"] == "espera_usuario" and detectar_limite_plan(loc.get("resumen")) and not limite_plan(self.local.ruta_corridas.parent):
                cambios["estado"] = "nueva"                                 # se pauso por el limite del plan de Claude (no por una pregunta tuya): ya paso, vuelve a la cola
            if loc["estado"] == "fuera" and nombre == listo:
                cambios["estado"] = "nueva"                                 # lo moviste a listo: el agente lo toma
            en_cola = (cambios.get("estado") or loc["estado"]) == "nueva"
            aviso_viejo = detectar_limite_plan(loc.get("resumen")) or str(loc.get("resumen") or "").startswith("No pude procesar")      # un fallo AUTOMATICO, no un bloqueo tuyo
            pregunta_est = (self.estados.get("pregunta") or "").strip().lower()
            if en_cola and aviso_viejo and pregunta_est and nombre == pregunta_est:      # en cola pero la tarjeta sigue en «Needs info» (quedo asi tras una pausa): no pregunta nada, vuelve a Ready
                try:
                    self._mover(loc, self.estados["listo"])
                    cambios.update(estado_tablero=listo, estado_nombre=self.estados["listo"], estado_desde=ahora())
                except Exception as e:  # noqa: BLE001 - la tarjeta se corrige en la siguiente lectura
                    log.warning("no pude devolver %s a %s: %s", tid, self.estados["listo"], e)
            if en_cola and aviso_viejo:
                cambios["resumen"] = "Queued: the agent continues on its next run."      # el aviso de fallo de antes ya no aplica
            validar_ahora = False
            if nombre == hecho and (loc.get("entrega") or {}).get("prs") and not loc.get("validada"):
                cambios["validada"] = ahora()                       # moviste la tarjeta a Done teniendo un PR entregado: eso ES validar (desde aqui o desde la interfaz)
                validar_ahora = True
            if nombre == hecho and loc["estado"] not in CERRADOS:
                cambios.update(estado="hecha", resumen=loc.get("resumen") or "Closed on the board")
            elif libre and loc["estado"] in (*CERRADOS, "fuera"):
                cambios["estado"] = "nueva"
            elif nombre == listo and previo and previo != listo and loc["estado"] in CERRADOS:
                self._ingerir_feedback(loc, it, cambios)            # lo moviste de vuelta a listo: el agente la retoma con tu feedback (si nunca salio de listo, no)
            if titulo != loc.get("titulo"):
                cambios["titulo"] = titulo
            if cambios:
                self.almacen.poner(tid, **cambios)
            if validar_ahora and self.al_validar:                   # cierra el hilo y mergea segun las ramas del proyecto
                try:
                    self.al_validar(self.almacen.get(tid))
                except Exception as e:  # noqa: BLE001 - la validacion ya quedo anotada; no debe romper la lectura del tablero
                    log.warning("no pude cerrar el hilo de %s: %s", tid, e)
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
        nombrados = {r for t in self.almacen.tareas().values() for r in t.get("depende") or []}
        previas = {k: v for k, v in (self.almacen.meta().get("dependencias") or {}).items() if k in nombrados}       # lo que ya no sale en el tablero conserva lo ultimo que se supo
        for it in items if nombrados else []:
            ref = dependencias.clave(it.get("url"))
            if ref in nombrados:
                nombre = (it.get("estado") or "").strip().lower()
                previas[ref] = {"id": self._tid(it["key"]), "hecho": nombre == hecho, "cerrado": bool(it.get("cerrado")), "razon": it.get("razon_cierre"),
                                "sin_empezar": nombre in ("", "backlog", "todo", listo)}
        self.almacen.modificar(lambda d: d["meta"].update(sincronizado=ahora(), error=None, lectura=lectura, estados=self._lista_estados(), dependencias=previas))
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

    # --- modo autonomo por epica (ver autopilot.py)
    def _fallos(self) -> dict:
        try:
            return json.loads((self.cfg.workdir / "estado.json").read_text(encoding="utf-8")).get("fallos", {})
        except (OSError, ValueError):
            return {}

    def _hijas(self, cid: str, tareas: dict, fallos: dict) -> list[dict]:
        hermanas = {dependencias.clave(t.get("url")) for t in tareas.values() if t.get("padre") == cid and t["estado"] not in autopilot.CERRADAS}
        return [{"id": t["id"], "estado": t["estado"], "despues": bool(hermanas & set(t.get("depende") or [])), "awaiting": self._fila(t)["awaiting"], "fallos": int(fallos.get(t["id"], 0)), "gasto": float(t.get("gasto_usd") or 0),
                 "num": autopilot.numero(t.get("url")), "fuera": t["estado"] == "fuera"} for t in tareas.values() if t.get("padre") == cid]

    def _autopilot_liberar(self, lectura: str | None) -> None:
        """Por cada epica en modo autonomo, suelta UNA tarea (la siguiente por numero de issue) cuando no hay otra en marcha, ni pausa, ni tope: la mueve a `listo`
        en el tablero (se ve) y queda como pendiente de esta vuelta. Lo demas se comporta como siempre (solo se trabaja lo que esta en `listo`)."""
        conf = {k: v for k, v in autopilot.cargar(self.cfg.ajustes_dir).items() if v.get("activo")}
        if not conf:
            return
        tareas, fallos = self.almacen.tareas(), self._fallos()
        for cid, c in conf.items():
            epica = next((t for t in tareas.values() if t.get("contenido") == cid), None)
            if epica is None:
                continue
            st = autopilot.estado_epica(self._hijas(cid, tareas, fallos), c)
            if st["status"] == "capped" and epica.get("autopilot_nota") != f"capped:{st['cap']:.2f}":
                try:
                    self._comentar(epica, f"{self.marca}\n**Autopilot paused:** {st['reason']}")
                except ErrorFuente as e:
                    log.warning("no pude avisar del tope en %s: %s", self.id, e)
                self.almacen.poner(epica["id"], autopilot_nota=f"capped:{st['cap']:.2f}")
            if not st["libre"]:
                continue
            sig = tareas[st["siguiente"]]
            try:
                self._mover(sig, self.estados["listo"])
            except ErrorFuente as e:                                # no se pudo mover en el tablero: no se suelta (se reintenta en la siguiente vuelta)
                log.warning("autopilot: no pude mover %s a listo: %s", sig["id"], e)
                continue
            self.almacen.poner(sig["id"], estado="nueva", estado_tablero=self.estados["listo"].lower(), estado_nombre=self.estados["listo"], visto=lectura)
            log.info("autopilot: %s -> %s", epica.get("titulo", "")[:40], sig.get("titulo", "")[:50])

    def autopilot_pendiente(self) -> bool:
        """Despues de una corrida: queda una tarea de una epica autonoma por soltar (para encadenar otra corrida)."""
        conf = {k: v for k, v in autopilot.cargar(self.cfg.ajustes_dir).items() if v.get("activo")}
        if not conf:
            return False
        tareas, fallos = self.almacen.tareas(), self._fallos()
        return any(autopilot.estado_epica(self._hijas(cid, tareas, fallos), c)["libre"] for cid, c in conf.items())

    def anotar_gasto(self, tarea_id: str, usd: float) -> None:
        """Suma lo que costo esta tarea (el gasto de una epica es la suma de sus hijas)."""
        t = self.almacen.get(tarea_id)
        if t is not None and usd > 0:
            self.almacen.marcar([tarea_id], gasto_usd=round(float(t.get("gasto_usd") or 0) + float(usd), 4))

    def vigilar_conflictos(self) -> list[str]:
        """Los PR entregados con merge conflict vuelven a la cola para resolverse en su misma rama (`conflictos.py`). Solo el agente (la interfaz no escribe en /work)."""
        from .. import conflictos
        return conflictos.vigilar(self)

    def vigilar_dependencias(self) -> list[str]:
        """Los tickets que esperaban a otro (`Depends on #12`) y ya pueden empezar. Solo el agente."""
        return dependencias.vigilar(self, PARA_EL_AGENTE)

    def pendientes(self) -> list[dict]:
        self.sincronizar()
        self.vigilar_conflictos()
        lectura = self.almacen.meta().get("lectura")
        self._autopilot_liberar(lectura)
        dependencias.revisar(self, PARA_EL_AGENTE)
        mio = self._filtro_compartido()
        out = []
        for t in sorted(self.almacen.tareas().values(), key=lambda x: x.get("creado", "")):
            if t.get("estado") in PARA_EL_AGENTE and t.get("visto") == lectura:           # solo lo que el tablero devolvio en ESTA lectura
                if mio is not None and not mio(t):
                    continue
                if t.get("espera"):                                                            # va despues de otro ticket que aun no se fusiona
                    continue
                out.append({"id": t["id"], "titulo": t["titulo"], "notas": t.get("notas", ""), "estado": t["estado"], "accion": t.get("accion"),
                            "intentos": t.get("intentos", 0), "owner": t.get("owner"), "asignados": list(t.get("asignados") or []),
                            "hilo": [{"rol": m["rol"], "texto": m["texto"]} for m in self.almacen.mensajes(t["id"])], "iteracion": int(t.get("feedback_n") or 0),                # n.º de iteraciones de feedback (no es el campo Iteration/sprint del tablero)
                            "prs": list((t.get("entrega") or {}).get("prs") or []), "conflicto": t.get("conflicto") or None,
                            "adjuntos": [u for m in self.almacen.mensajes(t["id"]) if m.get("rol") == "usuario" for u in (m.get("adjuntos") or [])][-10:]})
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

    def iniciar(self, tarea_id: str, corrida_id: str = "") -> dict:
        """Empieza a trabajar el item. En un tablero compartido reclama el ticket ANTES de gastar (`{"ok": False, "ya_iniciado_por": <id>}` si otra instancia lo tiene;
        si dos reclaman a la vez gana el mas antiguo, empate: id menor). Despues la tarjeta pasa a `en_curso` (In progress): sin esto, una tarea que ya contestaste seguia en
        «Needs info» y una nueva en «Ready» mientras se trabajaba. Si el tablero no tiene ese estado o falla la escritura, no se detiene el trabajo."""
        t = self.almacen.get(tarea_id)
        if t is None:
            return {"ok": True}
        if self.compartido:
            from .. import equipos
            aid = equipos.agente_id()
            otros = [r for r in vigentes(self._releer(t), self.reclamo_minutos) if r["agente"] != aid]
            if otros:
                return self._ceder(t, otros[0]["agente"])
            self._comentar(t, self._marca_reclamo(aid, corrida_id))
            ganador = next(iter(vigentes(self._releer(t), self.reclamo_minutos)), None)
            if ganador and ganador["agente"] != aid:              # carrera: el otro reclamo es mas antiguo; me retiro sin gastar
                self._comentar(t, self._marca_reclamo(aid, corrida_id, fin=True))
                return self._ceder(t, ganador["agente"])
            self.almacen.poner(tarea_id, reclamo={"corrida": corrida_id, "agente": aid}, ya_iniciado_por=None)
        nuevo = self.estados.get("en_curso")
        if nuevo and (t.get("estado_nombre") or "").strip().lower() != nuevo.lower():
            try:
                self._mover(t, nuevo)
                self.almacen.poner(tarea_id, estado_tablero=nuevo.lower(), estado_nombre=nuevo, estado_desde=ahora())            # para no tomarlo como un movimiento tuyo
            except Exception as e:  # noqa: BLE001 - es informativo: el trabajo sigue aunque el tablero no se deje
                log.warning("no pude pasar %s a %s: %s", tarea_id, nuevo, e)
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
        prs = [str(u) for u in (cuerpo.get("prs") or []) if str(u).startswith("http")][:8]
        if estado == "hecha" and prs:
            previa = t.get("entrega") or {}                         # una iteracion sin descripcion nueva (p. ej. resolver un conflicto) conserva la de la entrega
            self.almacen.poner(tarea_id, entrega={"prs": prs, "resumen": str(cuerpo.get("hilo_resumen") or previa.get("resumen") or "")[:1800],
                                                  "titular": str(cuerpo.get("hilo_titular") or previa.get("titular") or "")[:140]})
        self.almacen.mensaje(tarea_id, "agente", mensaje, corrida_id=cuerpo.get("corrida_id"), avance=bool(cuerpo.get("avance")), accion=cuerpo.get("accion"))
        self.almacen.poner(tarea_id, estado=estado, resumen=resumen_de(mensaje), intentos=int(t.get("intentos", 0)) + 1, ultima_corrida=ahora(),
                           accion=cuerpo.get("accion") if estado == "necesita_ok" else None, conflicto=None,       # el conflicto se resolvio (o se dijo por que no)
                           **({"pr": str(cuerpo["pr"])[:300]} if cuerpo.get("pr") else {}))      # C4: el PR entregado, para la vista del lider
        t = self.almacen.get(tarea_id)
        extra = "\n\nReply SI or NO in a comment." if estado == "necesita_ok" else ("\n\nAnswer in a comment." if estado == "espera_usuario" else "")
        auto = bool(cuerpo.get("auto_validar")) and estado == "hecha" and bool(prs) and bool(self.estados.get("hecho"))      # el proyecto confia en los cambios
        destino = "hecho" if auto else {"hecha": "revision", "ya_esta": "hecho", "espera_usuario": "pregunta", "necesita_ok": "pregunta"}[estado]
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
            self.almacen.poner(tarea_id, estado_tablero=final.lower(), estado_nombre=final,          # para no reabrir lo que no movimos
                               **({"estado_desde": ahora()} if final.strip().lower() != previo else {}))
        except ErrorFuente as e:                                # el resultado ya quedo guardado; el tablero se reintenta en la proxima vuelta
            log.warning("no pude escribir en %s: %s", self.id, e)
        sugerencias = [str(x).strip()[:200] for x in (cuerpo.get("siguientes") or []) if str(x).strip()][:5]
        if sugerencias and t.get("padre"):                      # trabajo extra que vio: no crea issues, lo deja como comentario en la epica
            epica = next((x for x in self.almacen.tareas().values() if x.get("contenido") == t["padre"]), None)
            if epica:
                try:
                    self._comentar(epica, f"{self.marca}\n**Suggested follow-ups** (from {t.get('titulo', '')[:70]}):\n" + "\n".join(f"- {x}" for x in sugerencias))
                except ErrorFuente as e:
                    log.warning("no pude comentar las sugerencias en %s: %s", self.id, e)
        if auto:                                                # validada sin esperarte: se anota y se cierra el hilo (que mergea segun las ramas del proyecto)
            self.almacen.poner(tarea_id, validada=ahora(), auto_validada=True)
            if self.al_validar:
                try:
                    self.al_validar(self.almacen.get(tarea_id))
                except Exception as e:  # noqa: BLE001
                    log.warning("no pude cerrar el hilo de %s: %s", tarea_id, e)
        return {"estado": estado}

    def tareas(self, sincronizar: bool = False) -> dict:
        if sincronizar:
            try:
                self.sincronizar()
            except OSError:                                     # la interfaz monta /work de solo lectura: se lee el tablero en vivo y se recuerda
                items, estados = self._items(), self._lista_estados()
                recordar_vivo(self.id, {"items": items, "estados": estados})
                return {"items": self._vista_en_vivo(items), "estados": estados}
        else:
            vivo = vivo_vigente(self.id, self.almacen.meta())   # el Refresh de hace un momento aun no esta en el almacen (el agente esta ocupado): no volver a lo viejo
            if vivo is not None:
                return {"items": self._vista_en_vivo(vivo["items"]), "estados": vivo["estados"]}
        ts = list(self.almacen.tareas().values())
        abiertas = sorted((t for t in ts if t["estado"] in ABIERTOS or t["estado"] == "fuera"), key=lambda x: x.get("creado", ""))
        todas_cerradas = sorted((t for t in ts if t["estado"] in CERRADOS), key=lambda x: x.get("actualizado", ""), reverse=True)
        cerradas = todas_cerradas[:8] + [t for t in todas_cerradas[8:] if t.get("padre")]        # las ultimas 8, y siempre las tareas de una epica (si no, su avance no se ve)
        return {"items": [self._fila(t) for t in abiertas + cerradas], "estados": self.almacen.meta().get("estados") or self._lista_estados()}

    def clave_estado(self, nombre: str | None) -> str | None:
        """`listo|en_curso|pregunta|revision|hecho` segun los nombres configurados en `self.estados` (nunca en duro)."""
        n = (nombre or "").strip().lower()
        return next((k for k, v in self.estados.items() if v.strip().lower() == n), None) if n else None

    def _fila(self, t: dict) -> dict:
        clave = self.clave_estado(t.get("estado_tablero"))
        awaiting = {"espera_usuario": "pregunta", "necesita_ok": "aprobacion"}.get(t["estado"]) or ("validacion" if t["estado"] == "hecha" and (t.get("entrega") or {}).get("prs") and not t.get("validada") else None)
        return {"id": t["id"], "titulo": t["titulo"], "estado": t["estado"], "intentos": t.get("intentos", 0), "ultima_corrida": t.get("ultima_corrida"),
                "actualizado": t.get("actualizado"), "resumen": t.get("resumen", ""), "awaiting": awaiting,
                "prs": list((t.get("entrega") or {}).get("prs") or []), "pregunta": str(t.get("resumen") or "")[:400] if awaiting == "pregunta" else "", "url": t.get("url") or "",
                "nativo": t.get("estado_nombre") or t.get("estado_tablero") or "",
                "contenido": t.get("contenido") or "", "padre": t.get("padre") or "", "hijos": t.get("hijos", 0), "hijos_hechos": t.get("hijos_hechos", 0),
                "gasto": float(t.get("gasto_usd") or 0),
                "owner": t.get("owner"), "owner_origen": t.get("owner_origen"), "asignados": list(t.get("asignados") or []),
                "estado_tablero": self.estados[clave] if clave else t.get("estado_tablero"), "estado_tablero_clave": clave,
                "estado_desde": t.get("estado_desde"), "pr": t.get("pr"), "iteracion": t.get("iteracion"),
                "cerrado": bool(t.get("cerrado")), "conflicto": bool(t.get("conflicto")),
                "depende": [dependencias.corta(r) for r in t.get("depende") or []], "espera": t.get("espera"),
                # E3: quien lo tiene (reclamo vigente) y a quien pertenece (E1); solo con `compartido`
                "compartido": self.compartido, "reclamado_por": t.get("reclamado_por"), "latido": t.get("latido"),
                "motivo": t.get("motivo"), "de": t.get("de")}

    def responder(self, tarea_id: str, accion: str, texto: str = "") -> dict:
        """En un tablero se responde comentando en el item (sin la marca del agente); validar es mover la tarjeta a Done."""
        if accion not in ("answer", "approve", "reject", "validate", "changes", "start", "close", "reopen"):
            raise ValueError("Unknown action.")
        t = self.almacen.get(tarea_id)
        if t is None:
            raise KeyError(tarea_id)
        texto = (texto or "").strip()[:1500]
        if accion == "start":                                       # mandarlo al agente = moverlo al estado `listo` del tablero
            if t["estado"] != "fuera":
                raise ValueError("Only an item that has not been started can be sent to the agent.")
            self._mover(t, self.estados["listo"])
            try:
                self.almacen.poner(tarea_id, estado="nueva", estado_tablero=self.estados["listo"].lower(), estado_nombre=self.estados["listo"])
            except OSError:                                         # la interfaz monta /work de solo lectura: el agente lo ve en la tarjeta al sincronizar
                pass
            return {"ok": True}
        if accion in ("close", "reopen"):                            # aceptar el ticket (cerrar el issue) o reabrirlo: solo GitHub lo sabe hacer
            cerrar = accion == "close"
            if cerrar and t.get("cerrado"):
                raise ValueError("This ticket is already closed.")
            if not cerrar and not t.get("cerrado"):
                raise ValueError("This ticket is not closed.")
            self._estado_issue(t, cerrar)
            try:
                self.almacen.poner(tarea_id, cerrado=cerrar)
            except OSError:                                          # la interfaz monta /work de solo lectura: el agente lo ve en GitHub al sincronizar
                pass
            return {"ok": True}
        if accion == "validate":
            if not self.estados.get("hecho"):
                raise ValueError("This board has no Done state configured.")
            self._mover(t, self.estados["hecho"])
            try:
                self.almacen.poner(tarea_id, validada=ahora())
            except OSError:                                         # /work es de solo lectura en la interfaz: no pasa nada, la tarjeta ya esta en Done y el agente
                pass                                                # lo reconoce al sincronizar (Done + PR entregado sin validar = validado)
            return {"ok": True}
        if accion in ("approve", "reject"):
            texto = ("SI" if accion == "approve" else "NO") + (f" {texto}" if texto else "")
        if not texto:
            raise ValueError("Write your answer.")
        self._comentar(t, texto)
        return {"ok": True}

    def _estado_issue(self, tarea: dict, cerrado: bool) -> None:
        raise ErrorFuente("This source cannot close or reopen tickets.")

    def _subir_adjunto(self, tarea: dict, nombre: str, datos: bytes) -> dict:
        raise ErrorFuente("This source cannot store attachments.")

    def crear_ticket(self, repo: str, titulo: str, cuerpo: str, estado: str, padre: str | None = None) -> dict:
        raise ErrorFuente("This source cannot create tickets from here.")

    def editar_ticket(self, tarea_id: str, titulo: str, cuerpo: str) -> None:
        raise ErrorFuente("This source cannot edit tickets from here.")

    def cuerpo_ticket(self, tarea_id: str) -> dict:
        raise ErrorFuente("This source cannot read the ticket body.")

    def eliminar_ticket(self, tarea_id: str) -> None:
        raise ErrorFuente("This source cannot delete tickets from here.")

    def _purgar_eliminados(self) -> None:
        """La interfaz (volumen de solo lectura) deja una lapida en `/ajustes/eliminados.json` al borrar un ticket: aqui se limpia su tarea, mensajes e hilo."""
        try:
            lapidas = json.loads((self.cfg.ajustes_dir / "eliminados.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        ids = [k for k in (lapidas if isinstance(lapidas, dict) else {}) if k.startswith(self.prefijo) and self.almacen.get(k)]
        if not ids:
            return
        self.almacen.quitar(ids)
        for k in ids:
            for f in (self.cfg.workdir / "hilos").glob(f"*/{k}.jsonl"):
                try:
                    f.unlink()
                except OSError:
                    pass

    def feedback(self, tarea_id: str, texto: str, adjuntos: list[dict] | None = None) -> dict:
        """Feedback sobre un ticket (aunque este Done o Cerrado): sube los adjuntos, lo comenta en el issue, lo REABRE si estaba cerrado y devuelve la tarjeta a
        `listo` para que el agente itere sobre lo ya entregado con ese feedback. El agente lo ingiere en su siguiente sincronizacion (`_ingerir_feedback`)."""
        t = self.almacen.get(tarea_id)
        if t is None:
            raise KeyError(tarea_id)
        texto = (texto or "").strip()
        if not texto and not adjuntos:
            raise ValueError("Write what you expect to change, or attach a file.")
        if len(texto) > 4000:
            raise ValueError("The feedback must be at most 4000 characters.")
        subidos = [self._subir_adjunto(t, a["nombre"], a["datos"]) for a in (adjuntos or [])]
        lineas = [f"**Feedback**\n\n{texto}".rstrip()]
        if subidos:
            lineas.append("**Attachments**\n" + "\n".join(f"- {'!' if a['imagen'] else ''}[{s['nombre']}]({s['raw'] if a['imagen'] else s['html']})" for s, a in zip(subidos, adjuntos)))
        self._comentar(t, "\n\n".join(lineas))
        if t.get("cerrado"):
            self._estado_issue(t, False)
        if (t.get("estado_nombre") or "").strip().lower() != self.estados["listo"].lower():
            self._mover(t, self.estados["listo"])
        try:
            self.almacen.poner(tarea_id, cerrado=False)                  # el estado del tablero NO se anota: el agente debe ver el paso a `listo` en su sincronizacion para ingerir el feedback
        except OSError:                                                   # la interfaz monta /work de solo lectura: el agente lo ve en el tablero al sincronizar
            pass
        return {"ok": True, "attachments": [{"name": s["nombre"], "url": s["html"], "public": s["publico"]} for s in subidos]}

    def _ingerir_feedback(self, t: dict, it: dict, cambios: dict) -> None:
        """La tarjeta de un ticket ya entregado volvio a `listo`: los comentarios tuyos posteriores al ultimo del agente son el FEEDBACK de una iteracion nueva.
        Entran al hilo (con sus adjuntos) y la tarea pasa a `respondida`; si no hay comentarios (solo moviste la tarjeta), se reabre tal cual."""
        from .. import adjuntos
        coments = sorted(it.get("comentarios") or [], key=lambda c: c.get("creado", ""))
        ult = max((i for i, c in enumerate(coments) if self.marca in (c.get("texto") or "")), default=-1)
        mios = [c["texto"].strip() for c in coments[ult + 1:] if self.marca not in (c.get("texto") or "") and (c.get("texto") or "").strip()]
        if not mios:
            cambios["estado"] = "nueva"
            return
        texto = "\n\n".join(mios)
        urls = [f"https://github.com/{r}/blob/{adjuntos.RAMA}/{ruta}" for r, ruta in adjuntos.urls_en(texto)]
        self.almacen.mensaje(t["id"], "usuario", texto, adjuntos=urls)
        cambios.update(estado="respondida", feedback_n=int(t.get("feedback_n") or 0) + 1, validada=None)
    def _vista_en_vivo(self, items: list[dict] | None = None) -> list[dict]:
        """Sin poder escribir en /work: lo guardado mas lo que el tablero trae ahora (todo, salvo lo ya hecho que el agente no conoce)."""
        locales, listo, hecho = self.almacen.tareas(), self.estados["listo"].lower(), self.estados["hecho"].lower()
        out = []
        for it in (items if items is not None else self._items()):
            tid = self._tid(it["key"])
            loc = locales.get(tid)
            nombre = (it.get("estado") or "").strip()
            if loc:
                fila = self._fila(loc)
                fila["nativo"] = nombre or fila["nativo"]               # el estado de ahora en el tablero, no el de la ultima vuelta del agente
                fila.update(self._jerarquia(it))
                fila["iteracion"] = it.get("iteracion")
                fila["cerrado"] = bool(it.get("cerrado"))
                out.append(fila)
            elif nombre.lower() != hecho:
                out.append({"id": tid, "titulo": self._titulo(it), "estado": "nueva" if nombre.lower() == listo else "fuera", "intentos": 0, "ultima_corrida": None,
                            "actualizado": None, "resumen": "", "awaiting": None, "prs": [], "pregunta": "", "url": it.get("url") or "", "nativo": nombre, **self._jerarquia(it), "iteracion": it.get("iteracion"),
                            "cerrado": bool(it.get("cerrado")), "depende": [dependencias.corta(r) for r in dependencias.refs(it.get("cuerpo"), it.get("url"))], "espera": None})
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
