"""C7: migracion de una instalacion individual al agente compartido del equipo (`docs/propuestas/equipos-migracion.md`).

- `exportar(workdir, ajustes_dir)` arma un `.tar.gz` con `hilos/`, `costes.jsonl`, `jobs-estado.json` y `ajustes/proyectos*.json`.
  Nunca incluye `.env`, la sesion de Claude, `secretos*` ni tokens.
- `importar(workdir, tar, origen, dry_run=False)` lo lleva al servidor SIN borrar nada: hilos nuevos se copian, los que ya
  existen se intercalan por `t` sin duplicar lineas; cada linea importada gana `"origen"`. Correrla dos veces no duplica.
  `jobs-estado.json` y `proyectos*.json` quedan aparte en `importados/<origen>/` (no pisan los del servidor).
- `revertir(workdir, origen)` deja todo como antes de la(s) importacion(es) de ese origen (respaldo + manifiesto)."""
from __future__ import annotations

import io
import json
import re
import shutil
import tarfile
import time
from pathlib import Path

_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}")
_HILO = re.compile(r"hilos/([A-Za-z0-9][A-Za-z0-9_-]{0,63})/([A-Za-z0-9][A-Za-z0-9_-]{0,63})\.jsonl")
_AJUSTE = re.compile(r"ajustes/(proyectos[A-Za-z0-9_.-]*\.json)")
SUELTOS = ("costes.jsonl", "jobs-estado.json")
MAX_ARCHIVO = 50 * 1024 * 1024


def _add(tar: tarfile.TarFile, nombre: str, datos: bytes) -> None:
    info = tarfile.TarInfo(nombre)
    info.size, info.mtime, info.mode = len(datos), int(time.time()), 0o644
    tar.addfile(info, io.BytesIO(datos))


def exportar(workdir: Path, ajustes_dir: Path, proyectos: list[str] | None = None) -> bytes:
    """Empaqueta lo que se migra. `proyectos` limita los hilos exportados (privacidad: los personales solo si se piden)."""
    workdir, buf = Path(workdir), io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        for p in sorted((workdir / "hilos").glob("*/*.jsonl")):
            if _HILO.fullmatch(f"hilos/{p.parent.name}/{p.name}") and (not proyectos or p.parent.name in proyectos):
                _add(tar, f"hilos/{p.parent.name}/{p.name}", p.read_bytes())
        for n in SUELTOS:
            if (workdir / n).is_file():
                _add(tar, n, (workdir / n).read_bytes())
        for p in sorted(Path(ajustes_dir).glob("proyectos*.json")):
            _add(tar, f"ajustes/{p.name}", p.read_bytes())
    return buf.getvalue()


def _leer_tar(datos: bytes) -> dict[str, bytes]:
    """Solo archivos regulares con rutas esperadas: nada absoluto, nada de `..`, nada fuera de la lista."""
    out: dict[str, bytes] = {}
    with tarfile.open(fileobj=io.BytesIO(datos), mode="r:gz") as tar:
        for m in tar.getmembers():
            if not m.isfile() or m.size > MAX_ARCHIVO:
                continue
            if _HILO.fullmatch(m.name) or _AJUSTE.fullmatch(m.name) or m.name in SUELTOS:
                f = tar.extractfile(m)
                if f:
                    out[m.name] = f.read()
    return out


def _lineas(texto: str) -> list[dict]:
    out = []
    for l in texto.splitlines():
        try:
            x = json.loads(l)
        except ValueError:
            continue
        if isinstance(x, dict):
            out.append(x)
    return out


def _clave(x: dict) -> str:
    return json.dumps({k: v for k, v in x.items() if k != "origen"}, sort_keys=True, ensure_ascii=False)


def fusionar(actual: str, entrante: str, origen: str) -> tuple[str, int]:
    """Intercala por `t` las lineas de dos copias de un hilo sin duplicar las identicas. La cabecera (owner) queda primero:
    la del servidor si existe. Devuelve (texto, lineas nuevas)."""
    a, e = _lineas(actual), _lineas(entrante)
    cab = next((x for x in a if x.get("cabecera")), None) or next((x for x in e if x.get("cabecera")), None)
    msgs = [x for x in a if not x.get("cabecera")]
    vistos = {_clave(x) for x in msgs}
    nuevas = 0
    for x in e:
        if x.get("cabecera") or _clave(x) in vistos:
            continue
        vistos.add(_clave(x))
        msgs.append({**x, "origen": x.get("origen") or origen})
        nuevas += 1
    msgs.sort(key=lambda x: str(x.get("t", "")))           # estable: a igual `t` se conserva el orden de llegada
    filas = ([cab] if cab else []) + msgs
    return "".join(json.dumps(x, ensure_ascii=False) + "\n" for x in filas), nuevas


def _fusionar_costes(actual: str, entrante: str) -> tuple[str, int]:
    ya = {l.strip() for l in actual.splitlines() if l.strip()}
    nuevas = [l.strip() for l in entrante.splitlines() if l.strip() and l.strip() not in ya]
    base = actual if not actual or actual.endswith("\n") else actual + "\n"
    return base + "".join(l + "\n" for l in nuevas), len(nuevas)


def _dir_origen(workdir: Path, origen: str) -> Path:
    if not _ID.fullmatch(origen or ""):
        raise ValueError("origen must be a login (letters, digits, - or _).")
    return Path(workdir) / "importados" / origen


def importar(workdir: Path, datos: bytes, origen: str, dry_run: bool = False) -> dict:
    """Devuelve el informe {hilos_nuevos, hilos_fusionados, lineas_nuevas, costes_nuevos, aparte, sin_cambios, dry_run}.
    Con `dry_run` no escribe nada. Antes de modificar un archivo guarda su version original en `importados/<origen>/respaldo/`."""
    workdir, dest = Path(workdir), _dir_origen(workdir, origen)
    archivos = _leer_tar(datos)
    inf = {"origen": origen, "dry_run": dry_run, "hilos_nuevos": [], "hilos_fusionados": [], "lineas_nuevas": 0,
           "costes_nuevos": 0, "aparte": [], "sin_cambios": []}
    escrituras: list[tuple[Path, str]] = []
    for nombre, b in sorted(archivos.items()):
        texto = b.decode("utf-8", errors="replace")
        if _HILO.fullmatch(nombre):
            ruta = workdir / nombre
            actual = ruta.read_text(encoding="utf-8") if ruta.exists() else ""
            nuevo, n = fusionar(actual, texto, origen)
            if not n and actual:
                inf["sin_cambios"].append(nombre)
                continue
            inf["hilos_fusionados" if actual else "hilos_nuevos"].append(nombre)
            inf["lineas_nuevas"] += n
            escrituras.append((ruta, nuevo))
        elif nombre == "costes.jsonl":
            ruta = workdir / nombre
            actual = ruta.read_text(encoding="utf-8") if ruta.exists() else ""
            nuevo, n = _fusionar_costes(actual, texto)
            inf["costes_nuevos"] = n
            if n:
                escrituras.append((ruta, nuevo))
        else:                                   # jobs-estado.json y proyectos*.json: aparte, para revisarlos a mano
            ruta = dest / Path(nombre).name
            if ruta.exists() and ruta.read_text(encoding="utf-8") == texto:
                continue
            inf["aparte"].append(str(ruta.relative_to(workdir)))
            escrituras.append((ruta, texto))
    if dry_run or not escrituras:
        return inf
    man_ruta = dest / "manifiesto.json"
    man = json.loads(man_ruta.read_text(encoding="utf-8")) if man_ruta.exists() else {"creados": [], "respaldados": []}
    for ruta, texto in escrituras:
        rel = str(ruta.relative_to(workdir))
        if ruta.exists():
            if rel not in man["creados"] and rel not in man["respaldados"]:     # solo el original de antes de migrar
                r = dest / "respaldo" / rel
                r.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(ruta, r)
                man["respaldados"].append(rel)
        elif rel not in man["creados"]:
            man["creados"].append(rel)
        ruta.parent.mkdir(parents=True, exist_ok=True)
        tmp = ruta.with_suffix(ruta.suffix + ".tmp")
        tmp.write_text(texto, encoding="utf-8")
        tmp.replace(ruta)
    man["ultima"] = time.strftime("%Y-%m-%dT%H:%M:%S")
    dest.mkdir(parents=True, exist_ok=True)
    man_ruta.write_text(json.dumps(man, indent=2, ensure_ascii=False), encoding="utf-8")
    return inf


def revertir(workdir: Path, origen: str, dry_run: bool = False) -> dict:
    """Vuelta atras: restaura los archivos respaldados y quita los creados por las importaciones de `origen`.
    El tar exportado (en la maquina de la persona) no se toca. Al terminar mueve el manifiesto a `revertido-<fecha>/`."""
    workdir, dest = Path(workdir), _dir_origen(workdir, origen)
    man_ruta = dest / "manifiesto.json"
    if not man_ruta.exists():
        return {"origen": origen, "restaurados": [], "quitados": [], "dry_run": dry_run}
    man = json.loads(man_ruta.read_text(encoding="utf-8"))
    inf = {"origen": origen, "restaurados": list(man["respaldados"]), "quitados": list(man["creados"]), "dry_run": dry_run}
    if dry_run:
        return inf
    for rel in man["respaldados"]:
        shutil.copy2(dest / "respaldo" / rel, workdir / rel)
    for rel in man["creados"]:
        (workdir / rel).unlink(missing_ok=True)
    archivo = dest.parent / f"{origen}-revertido-{time.strftime('%Y%m%d%H%M%S')}"
    dest.rename(archivo)                        # se conserva el respaldo por si acaso; no se borra nada del origen
    return inf
