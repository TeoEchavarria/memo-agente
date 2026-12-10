"""Catalog del workspace: catalogo -> esquema -> volumenes (carpetas con archivos) y tablas (definidas sobre un archivo).

Los volumenes viven en `/Volumes/<catalogo>/<esquema>/<volumen>/...` (un volumen de Docker compartido con el agente, asi un
script de un job ve las mismas rutas que en Databricks). Los metadatos (descripciones, tablas) van en un JSON aparte.
El esquema `agent` (volumenes `memoria` y `espacio`) es de SISTEMA: se ve, pero es de solo lectura y no se puede tocar."""
from __future__ import annotations

import csv
import io
import json
import os
import re
import shutil
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

NOMBRE = re.compile(r"[a-z][a-z0-9_]{0,62}")
SEGMENTO = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_. \-]{0,120}")
CATALOGO_BASE = "memo_agente"
ESQUEMA_SISTEMA = "agent"
KINDS = ("catalog", "schema", "volume", "table")
MAX_ARCHIVO = 10 * 1024 * 1024
MAX_TOTAL = 500 * 1024 * 1024
MAX_PREVIEW = 300 * 1024
MAX_FILAS = 5000
FORMATOS = {".csv": "csv", ".json": "json", ".jsonl": "jsonl"}


class Filas(list):
    """Lista de filas que recuerda sus columnas (un CSV solo con cabecera sigue teniendo columnas)."""
    columnas: list[str] = []


class CatalogoError(ValueError):
    """Mensaje legible (en ingles) para mostrar tal cual en la interfaz."""


class NoExiste(FileNotFoundError):
    pass


def _ahora() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _nombre(n: str, que: str = "name") -> str:
    n = (n or "").strip()
    if not NOMBRE.fullmatch(n):
        raise CatalogoError(f"The {que} must start with a lowercase letter and use only lowercase letters, digits and '_' (up to 63 characters).")
    return n


class Catalogo:
    def __init__(self, volumenes: Path, meta: Path, work: Path):
        self.vol, self.meta_ruta, self.work = Path(volumenes), Path(meta), Path(work)
        self.lock = threading.RLock()

    # ------------------------------------------------------------ metadatos
    def _meta(self) -> dict:
        try:
            d = json.loads(self.meta_ruta.read_text(encoding="utf-8"))
            if isinstance(d, dict):
                d.setdefault("comments", {}); d.setdefault("created", {}); d.setdefault("tables", {})
                return d
        except (OSError, ValueError):
            pass
        return {"comments": {}, "created": {}, "tables": {}}

    def _guardar_meta(self, m: dict) -> None:
        self.meta_ruta.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.meta_ruta.with_suffix(".tmp")
        tmp.write_text(json.dumps(m), encoding="utf-8")
        os.replace(tmp, self.meta_ruta)

    def sembrar(self) -> None:
        with self.lock:
            (self.vol / CATALOGO_BASE / "default").mkdir(parents=True, exist_ok=True)

    # ------------------------------------------------------------ sistema
    def _sistema(self, cat: str, sch: str, vol: str) -> Path | None:
        if cat == CATALOGO_BASE and sch == ESQUEMA_SISTEMA and vol in ("memoria", "espacio"):
            return self.work / vol
        return None

    @staticmethod
    def _es_sistema_esquema(cat: str, sch: str) -> bool:
        return cat == CATALOGO_BASE and sch == ESQUEMA_SISTEMA

    # ------------------------------------------------------------ arbol
    def _dirs(self, p: Path) -> list[str]:
        try:
            return sorted(x.name for x in p.iterdir() if x.is_dir() and not x.is_symlink() and NOMBRE.fullmatch(x.name))
        except OSError:
            return []

    def arbol(self) -> list[dict]:
        m = self._meta()
        out = []
        cats = set(self._dirs(self.vol)) | {CATALOGO_BASE}
        for c in sorted(cats):
            esquemas = []
            nombres = set(self._dirs(self.vol / c)) | ({ESQUEMA_SISTEMA} if c == CATALOGO_BASE else set())
            for s in sorted(nombres):
                sis = self._es_sistema_esquema(c, s)
                vols = ["memoria", "espacio"] if sis else self._dirs(self.vol / c / s)
                tablas = [] if sis else [t.split(".")[2] for t in sorted(m["tables"]) if t.startswith(f"{c}.{s}.")]
                esquemas.append({"name": s, "system": sis, "comment": m["comments"].get(f"{c}.{s}", "Auto-created system schema." if sis else ""),
                                 "volumes": [{"name": v, "system": sis, "comment": m["comments"].get(f"{c}.{s}.{v}", "")} for v in vols],
                                 "tables": [{"name": t, "comment": m["tables"][f"{c}.{s}.{t}"].get("comment", ""), "source": m["tables"][f"{c}.{s}.{t}"]["source"]} for t in tablas]})
            out.append({"name": c, "protected": c == CATALOGO_BASE, "comment": m["comments"].get(c, ""), "schemas": esquemas})
        return out

    # ------------------------------------------------------------ CRUD de objetos
    def _partes(self, kind: str, full: str) -> list[str]:
        partes = full.split(".")
        esperado = {"catalog": 1, "schema": 2, "volume": 3, "table": 3}.get(kind)
        if esperado is None or len(partes) != esperado or not all(NOMBRE.fullmatch(p) for p in partes):
            raise CatalogoError("Invalid object name.")
        return partes

    def _dir(self, kind: str, partes: list[str]) -> Path:
        return self.vol.joinpath(*partes)

    def existe(self, kind: str, full: str) -> bool:
        p = self._partes(kind, full)
        if kind == "table":
            return full in self._meta()["tables"]
        if kind == "volume" and self._sistema(*p) is not None:
            return True
        if kind == "schema" and self._es_sistema_esquema(*p):
            return True
        if kind == "catalog" and p[0] == CATALOGO_BASE:
            return True
        return self._dir(kind, p).is_dir()

    def _bloquear_sistema(self, kind: str, partes: list[str]) -> None:
        if kind == "catalog" and partes[0] == CATALOGO_BASE:
            raise CatalogoError(f"'{CATALOGO_BASE}' is the default catalog and can't be renamed or deleted.")
        if kind in ("schema", "volume") and self._es_sistema_esquema(partes[0], partes[1]):
            raise CatalogoError("System objects are read-only.")

    def crear(self, kind: str, parent: str, name: str, comment: str = "", source: str = "") -> dict:
        name = _nombre(name)
        with self.lock:
            m = self._meta()
            if kind == "catalog":
                full = name
                if self.existe("catalog", full) or (self.vol / name).exists():
                    raise CatalogoError("A catalog with that name already exists.")
                (self.vol / name).mkdir(parents=True)
            elif kind == "schema":
                (c,) = self._partes("catalog", parent)
                if not self.existe("catalog", c):
                    raise NoExiste("The catalog doesn't exist.")
                if self._es_sistema_esquema(c, name) or (self.vol / c / name).exists():
                    raise CatalogoError("A schema with that name already exists.")
                full = f"{c}.{name}"
                (self.vol / c / name).mkdir(parents=True)
            elif kind == "volume":
                c, s = self._partes("schema", parent)
                self._bloquear_sistema("volume", [c, s, name])
                if not (self.vol / c / s).is_dir():
                    raise NoExiste("The schema doesn't exist.")
                if (self.vol / c / s / name).exists():
                    raise CatalogoError("A volume with that name already exists.")
                full = f"{c}.{s}.{name}"
                (self.vol / c / s / name).mkdir()
            elif kind == "table":
                c, s = self._partes("schema", parent)
                self._bloquear_sistema("table", [c, s, name])
                if not (self.vol / c / s).is_dir():
                    raise NoExiste("The schema doesn't exist.")
                full = f"{c}.{s}.{name}"
                if full in m["tables"]:
                    raise CatalogoError("A table with that name already exists.")
                fmt, filas = self._validar_origen(source)
                m["tables"][full] = {"source": source, "format": fmt, "comment": comment[:500], "created": _ahora()}
                self._guardar_meta(m)
                return {"kind": kind, "name": full}
            else:
                raise CatalogoError("Unknown object kind.")
            if comment:
                m["comments"][full] = comment[:500]
            m["created"][full] = _ahora()
            self._guardar_meta(m)
            return {"kind": kind, "name": full}

    def _contenido(self, kind: str, partes: list[str], m: dict) -> int:
        full = ".".join(partes)
        if kind == "catalog":
            return len(self._dirs(self.vol / partes[0]))
        if kind == "schema":
            return len(self._dirs(self.vol / partes[0] / partes[1])) + sum(1 for t in m["tables"] if t.startswith(full + "."))
        if kind == "volume":
            return sum(1 for _ in (self.vol / partes[0] / partes[1] / partes[2]).iterdir())
        return 0

    def borrar(self, kind: str, full: str, confirmar: str = "") -> None:
        partes = self._partes(kind, full)
        with self.lock:
            self._bloquear_sistema(kind, partes)
            m = self._meta()
            if kind == "table":
                if full not in m["tables"]:
                    raise NoExiste("The table doesn't exist.")
                del m["tables"][full]
                m["comments"].pop(full, None)
                self._guardar_meta(m)
                return
            d = self._dir(kind, partes)
            if not d.is_dir():
                raise NoExiste("That object doesn't exist.")
            if self._contenido(kind, partes, m) and confirmar != partes[-1]:
                raise CatalogoError(f"It isn't empty. Type its name ({partes[-1]}) to delete it with everything inside.")
            shutil.rmtree(d)
            for tabla in [t for t in m["tables"] if t == full or t.startswith(full + ".")]:
                del m["tables"][tabla]
            for k in [k for k in list(m["comments"]) + list(m["created"]) if k == full or k.startswith(full + ".")]:
                m["comments"].pop(k, None); m["created"].pop(k, None)
            self._guardar_meta(m)

    def renombrar(self, kind: str, full: str, nuevo: str) -> str:
        partes = self._partes(kind, full)
        nuevo = _nombre(nuevo)
        with self.lock:
            self._bloquear_sistema(kind, partes)
            m = self._meta()
            destino = partes[:-1] + [nuevo]
            nfull = ".".join(destino)
            if nfull == full:
                return full
            if kind == "table":
                if full not in m["tables"]:
                    raise NoExiste("The table doesn't exist.")
                if nfull in m["tables"]:
                    raise CatalogoError("A table with that name already exists.")
                m["tables"][nfull] = m["tables"].pop(full)
                if full in m["comments"]:
                    m["comments"][nfull] = m["comments"].pop(full)
                self._guardar_meta(m)
                return nfull
            origen, dest = self._dir(kind, partes), self._dir(kind, destino)
            if not origen.is_dir():
                raise NoExiste("That object doesn't exist.")
            if dest.exists() or (kind == "schema" and self._es_sistema_esquema(destino[0], destino[1])):
                raise CatalogoError("An object with that name already exists.")
            origen.rename(dest)
            self._reescribir(m, full, nfull, "/Volumes/" + "/".join(partes), "/Volumes/" + "/".join(destino))
            self._guardar_meta(m)
            return nfull

    @staticmethod
    def _reescribir(m: dict, viejo: str, nuevo: str, pv: str, nv: str) -> None:
        def clave(k: str) -> str:
            return nuevo + k[len(viejo):] if k == viejo or k.startswith(viejo + ".") else k
        m["comments"] = {clave(k): v for k, v in m["comments"].items()}
        m["created"] = {clave(k): v for k, v in m["created"].items()}
        m["tables"] = {clave(k): v for k, v in m["tables"].items()}
        for t in m["tables"].values():                                      # las tablas que apuntaban a archivos movidos
            if t["source"] == pv or t["source"].startswith(pv + "/"):
                t["source"] = nv + t["source"][len(pv):]

    def comentario(self, kind: str, full: str, texto: str) -> None:
        partes = self._partes(kind, full)
        with self.lock:
            self._bloquear_sistema(kind, partes)
            m = self._meta()
            if not self.existe(kind, full):
                raise NoExiste("That object doesn't exist.")
            if kind == "table":
                m["tables"][full]["comment"] = texto[:500]
            else:
                m["comments"][full] = texto[:500]
            self._guardar_meta(m)

    def detalle(self, kind: str, full: str) -> dict:
        partes = self._partes(kind, full)
        if not self.existe(kind, full):
            raise NoExiste("That object doesn't exist.")
        m = self._meta()
        sistema = kind in ("schema", "volume") and self._es_sistema_esquema(partes[0], partes[1])
        d = {"kind": kind, "name": full, "system": sistema, "protected": kind == "catalog" and partes[0] == CATALOGO_BASE,
             "comment": m["tables"][full].get("comment", "") if kind == "table" else m["comments"].get(full, "Auto-created system schema." if sistema and kind == "schema" else ""),
             "created": (m["tables"][full]["created"] if kind == "table" else m["created"].get(full))}
        if kind == "table":
            d["source"], d["format"] = m["tables"][full]["source"], m["tables"][full]["format"]
        if kind == "volume":
            d["path"] = "/Volumes/" + "/".join(partes)
        return d

    # ------------------------------------------------------------ archivos de un volumen
    def _raiz_volumen(self, volume: str, escribir: bool) -> Path:
        c, s, v = self._partes("volume", volume)
        sis = self._sistema(c, s, v)
        if sis is not None:
            if escribir:
                raise CatalogoError("System volumes are read-only.")
            return sis
        p = self.vol / c / s / v
        if not p.is_dir():
            raise NoExiste("The volume doesn't exist.")
        return p

    def _ruta(self, volume: str, sub: str, escribir: bool = False) -> tuple[Path, Path]:
        raiz = self._raiz_volumen(volume, escribir)
        sub = (sub or "").strip("/")
        p = raiz
        for seg in [x for x in sub.split("/") if x]:
            if not SEGMENTO.fullmatch(seg) or seg.startswith(".") or seg.endswith((" ", ".")):
                raise CatalogoError("File and folder names may use letters, digits, spaces, '_', '-' and '.', and can't start with a dot.")
            p = p / seg
            if p.is_symlink():
                raise CatalogoError("Links aren't allowed inside volumes.")
        return raiz, p

    def listar(self, volume: str, sub: str = "") -> list[dict]:
        raiz, p = self._ruta(volume, sub)
        if not p.is_dir():
            if p == raiz:
                return []                                   # volumen de sistema que el worker aun no creo
            raise NoExiste("That folder doesn't exist.")
        out = []
        for x in sorted(p.iterdir(), key=lambda z: (not z.is_dir(), z.name.lower())):
            if x.name.startswith(".") or x.is_symlink():
                continue
            st = x.stat()
            out.append({"name": x.name, "type": "directory" if x.is_dir() else "file", "size": 0 if x.is_dir() else st.st_size,
                        "modified": datetime.fromtimestamp(st.st_mtime, timezone.utc).isoformat(timespec="seconds")})
        return out

    def es_directorio(self, volume: str, sub: str) -> bool:
        return self._ruta(volume, sub)[1].is_dir()

    def leer(self, volume: str, sub: str, maximo: int = MAX_ARCHIVO) -> bytes:
        _, p = self._ruta(volume, sub)
        if not p.is_file():
            raise NoExiste("That file doesn't exist.")
        if p.stat().st_size > maximo:
            raise CatalogoError("The file is too large to read here.")
        return p.read_bytes()

    def vista_previa(self, volume: str, sub: str) -> dict:
        _, p = self._ruta(volume, sub)
        if not p.is_file():
            raise NoExiste("That file doesn't exist.")
        tam = p.stat().st_size
        with p.open("rb") as f:
            datos = f.read(MAX_PREVIEW)
        if b"\x00" in datos[:4096]:
            return {"binary": True, "size": tam, "content": "", "truncated": False}
        return {"binary": False, "size": tam, "content": datos.decode("utf-8", "replace"), "truncated": tam > MAX_PREVIEW}

    def _usado(self) -> int:
        total = 0
        for r, _, fs in os.walk(self.vol):
            for f in fs:
                try:
                    total += (Path(r) / f).stat().st_size
                except OSError:
                    pass
        return total

    def escribir(self, volume: str, sub: str, datos: bytes) -> None:
        if len(datos) > MAX_ARCHIVO:
            raise CatalogoError("Files can be up to 10 MB.")
        with self.lock:
            _, p = self._ruta(volume, sub, escribir=True)
            if p == self._raiz_volumen(volume, True):
                raise CatalogoError("Give the file a name.")
            if not p.parent.is_dir():
                raise NoExiste("The folder doesn't exist. Create it first.")
            if p.is_dir():
                raise CatalogoError("There is a folder with that name.")
            if self._usado() + len(datos) > MAX_TOTAL:
                raise CatalogoError("The catalog storage is full (500 MB).")
            tmp = p.with_name(p.name + ".part")
            tmp.write_bytes(datos)
            os.replace(tmp, p)

    def mkdir(self, volume: str, sub: str) -> None:
        with self.lock:
            _, p = self._ruta(volume, sub, escribir=True)
            if p.exists():
                raise CatalogoError("That name already exists.")
            if not p.parent.is_dir():
                raise NoExiste("The parent folder doesn't exist.")
            p.mkdir()

    def borrar_archivo(self, volume: str, sub: str) -> None:
        with self.lock:
            raiz, p = self._ruta(volume, sub, escribir=True)
            if p == raiz:
                raise CatalogoError("Delete the volume instead.")
            if p.is_dir():
                shutil.rmtree(p)
            elif p.is_file():
                p.unlink()
            else:
                raise NoExiste("That file doesn't exist.")

    def renombrar_archivo(self, volume: str, sub: str, nuevo: str) -> None:
        with self.lock:
            raiz, p = self._ruta(volume, sub, escribir=True)
            if p == raiz or not p.exists():
                raise NoExiste("That file doesn't exist.")
            _, dest = self._ruta(volume, "/".join([x for x in sub.strip("/").split("/")[:-1]] + [nuevo]), escribir=True)
            if dest.exists():
                raise CatalogoError("That name already exists.")
            viejo = "/Volumes/" + "/".join(volume.split(".")) + "/" + sub.strip("/")
            nuevo_p = "/Volumes/" + "/".join(volume.split(".")) + "/" + "/".join(dest.relative_to(self._raiz_volumen(volume, True)).parts)
            p.rename(dest)
            m = self._meta()
            for t in m["tables"].values():
                if t["source"] == viejo or t["source"].startswith(viejo + "/"):
                    t["source"] = nuevo_p + t["source"][len(viejo):]
            self._guardar_meta(m)

    # ------------------------------------------------------------ rutas /Volumes/... (tablas y scripts)
    def resolver(self, ruta: str) -> tuple[str, str]:
        """`/Volumes/c/s/v/a/b.csv` -> ("c.s.v", "a/b.csv")."""
        if not ruta.startswith("/Volumes/"):
            raise CatalogoError("The source must be a file under /Volumes/<catalog>/<schema>/<volume>/.")
        partes = ruta[len("/Volumes/"):].split("/")
        if len(partes) < 4:
            raise CatalogoError("The source must be a file inside a volume.")
        return ".".join(partes[:3]), "/".join(partes[3:])

    # ------------------------------------------------------------ tablas
    def _validar_origen(self, source: str) -> tuple[str, list]:
        vol, sub = self.resolver(source)
        ext = Path(sub).suffix.lower()
        if ext not in FORMATOS:
            raise CatalogoError("Tables can be created from .csv, .json or .jsonl files.")
        filas = self._filas(vol, sub, FORMATOS[ext], 5)
        return FORMATOS[ext], filas

    @staticmethod
    def _tipo(v: str):
        if v is None or v == "":
            return None
        for f in (int, float):
            try:
                return f(v)
            except ValueError:
                pass
        return v

    def _filas(self, vol: str, sub: str, fmt: str, limite: int) -> list[dict]:
        texto = self.leer(vol, sub).decode("utf-8-sig", "replace")
        try:
            if fmt == "csv":
                lector = csv.DictReader(io.StringIO(texto))
                if not lector.fieldnames:
                    raise CatalogoError("The CSV file has no header row.")
                cols = [(c or "").strip() or f"column_{i}" for i, c in enumerate(lector.fieldnames)]
                filas = Filas({c: self._tipo(r.get(o)) for c, o in zip(cols, lector.fieldnames)} for _, r in zip(range(limite), lector))
                filas.columnas = cols
                return filas
            if fmt == "jsonl":
                filas = [json.loads(x) for x in texto.splitlines() if x.strip()][:limite]
            else:
                d = json.loads(texto)
                filas = d if isinstance(d, list) else (d.get("items") if isinstance(d, dict) else None)
                if not isinstance(filas, list):
                    raise CatalogoError("The JSON file must be a list of objects.")
                filas = filas[:limite]
        except (ValueError, csv.Error) as e:
            if isinstance(e, CatalogoError):
                raise
            raise CatalogoError(f"The file couldn't be read: {e}") from None
        if not all(isinstance(f, dict) for f in filas):
            raise CatalogoError("Every row must be a JSON object.")
        return filas

    def filas_tabla(self, full: str) -> list[dict]:
        t = self._meta()["tables"].get(full)
        if not t:
            raise NoExiste("The table doesn't exist.")
        vol, sub = self.resolver(t["source"])
        return self._filas(vol, sub, t["format"], MAX_FILAS)

    def tablas(self) -> dict[str, Callable[[], list[dict]]]:
        return {full: (lambda f=full: self.filas_tabla(f)) for full in self._meta()["tables"]}
