"""Adjuntos del chat de un ticket (capturas, PDF, texto): validacion y nombres seguros.

Se suben a la rama `memo-adjuntos` del repo (nunca a la rama de entrada) y el comentario del issue los enlaza. Aqui solo se decide si un archivo es aceptable:
tipo permitido, firma real del contenido (no basta la extension), tamano y un nombre sin trucos de ruta."""
from __future__ import annotations

import base64
import binascii
import re

MAX_ARCHIVOS = 5
MAX_BYTES = 5 * 1024 * 1024
MAX_TOTAL = 15 * 1024 * 1024
RAMA = "memo-adjuntos"
CARPETA = ".memo-agente/adjuntos"
IMAGENES = {"png", "jpg", "jpeg", "gif", "webp"}
TEXTO = {"txt", "md", "log", "json"}
PERMITIDOS = IMAGENES | TEXTO | {"pdf"}
_FIRMAS = {"png": (b"\x89PNG\r\n\x1a\n",), "jpg": (b"\xff\xd8\xff",), "jpeg": (b"\xff\xd8\xff",), "gif": (b"GIF87a", b"GIF89a"), "pdf": (b"%PDF-",)}


class ErrorAdjunto(ValueError):
    pass


def nombre_seguro(nombre: str) -> str:
    """Solo el nombre de archivo (sin carpetas), letras/numeros/._- y con extension permitida."""
    base = re.sub(r"[^A-Za-z0-9._-]+", "-", str(nombre or "").replace("\\", "/").rsplit("/", 1)[-1]).strip(".-_")
    if not base or "." not in base:
        raise ErrorAdjunto("Every attachment needs a name with an extension.")
    ext = base.rsplit(".", 1)[-1].lower()
    if ext not in PERMITIDOS:
        raise ErrorAdjunto(f"“.{ext}” files are not allowed. Use: {', '.join(sorted(PERMITIDOS))}.")
    return base[:80]


def _firma_ok(ext: str, datos: bytes) -> bool:
    if ext == "webp":
        return datos[:4] == b"RIFF" and datos[8:12] == b"WEBP"
    if ext in _FIRMAS:
        return any(datos.startswith(f) for f in _FIRMAS[ext])
    if ext in TEXTO:
        try:
            datos.decode("utf-8")
        except UnicodeDecodeError:
            return False
        return b"\x00" not in datos
    return False


def validar(lista) -> list[dict]:
    """`[{name, data(base64)}]` -> `[{nombre, datos(bytes), imagen(bool)}]`. Lanza ErrorAdjunto con un motivo que se entiende."""
    if lista in (None, []):
        return []
    if not isinstance(lista, list):
        raise ErrorAdjunto("Attachments must be a list.")
    if len(lista) > MAX_ARCHIVOS:
        raise ErrorAdjunto(f"At most {MAX_ARCHIVOS} attachments per message.")
    out, total, usados = [], 0, set()
    for x in lista:
        if not isinstance(x, dict):
            raise ErrorAdjunto("Invalid attachment.")
        nombre = nombre_seguro(x.get("name"))
        try:
            datos = base64.b64decode(str(x.get("data") or ""), validate=True)
        except (binascii.Error, ValueError):
            raise ErrorAdjunto(f"{nombre}: the file content is not valid.") from None
        if not datos:
            raise ErrorAdjunto(f"{nombre} is empty.")
        if len(datos) > MAX_BYTES:
            raise ErrorAdjunto(f"{nombre} is larger than {MAX_BYTES // (1024 * 1024)} MB.")
        total += len(datos)
        if total > MAX_TOTAL:
            raise ErrorAdjunto(f"The attachments add up to more than {MAX_TOTAL // (1024 * 1024)} MB.")
        ext = nombre.rsplit(".", 1)[-1].lower()
        if not _firma_ok(ext, datos):
            raise ErrorAdjunto(f"{nombre} does not look like a real .{ext} file.")
        base, k = nombre, 1
        while nombre in usados:                                   # dos capturas con el mismo nombre no se pisan
            k += 1
            nombre = f"{base.rsplit('.', 1)[0]}-{k}.{ext}"
        usados.add(nombre)
        out.append({"nombre": nombre, "datos": datos, "imagen": ext in IMAGENES})
    return out


_URL = re.compile(r"https://github\.com/([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)/(?:blob|raw)/" + RAMA + r"/(\.memo-agente/adjuntos/[A-Za-z0-9._/-]+)")


def urls_en(texto: str) -> list[tuple[str, str]]:
    """Los adjuntos (repo, ruta) que un comentario enlaza; sin repetidos y en orden."""
    vistos, out = set(), []
    for m in _URL.finditer(str(texto or "")):
        k = (m.group(1), m.group(2))
        if k not in vistos and ".." not in k[1]:
            vistos.add(k)
            out.append(k)
    return out
