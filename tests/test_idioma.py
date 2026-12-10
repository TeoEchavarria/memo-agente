"""La interfaz esta en ingles: ningun texto visible en espanol en ui/."""
import re
from pathlib import Path

UI = Path(__file__).resolve().parents[1] / "ui"
PALABRAS = r"\b(corridas?|tareas?|guardar|borrar|eliminar|agregar|conexi[oó]n|conexiones|ajustes|cargando|vac[ií]o|error al|no hay|crear|configura(r|ci[oó]n)|siguiente|anterior|nombre del)\b"
PERMITIDAS = ("tareas?", "corridas")                     # claves del API de Memo que se muestran como nombre de tabla/columna


def test_sin_espanol_en_ui():
    for f in UI.glob("*"):
        if f.suffix not in (".html", ".js", ".css"):
            continue
        for n, linea in enumerate(f.read_text(encoding="utf-8").splitlines(), 1):
            if re.search(r"^\s*(//|/\*|\*)", linea):                       # los comentarios internos pueden ir en espanol
                continue
            if re.match(r"\s*const SCHEMAS =", linea):                       # nombres de tablas del API de Memo (identificadores)
                continue
            linea_sin = re.sub(r"/\*.*?\*/|\s//\s.*$", "", linea)
            limpio = re.sub(r"memo\.(tareas|corridas|decisiones|memoria)|/api/(memo|claude)/\S+|jobs-estado|conexiones\.json|\.\w+|\b\w+\s*:", "", linea_sin)
            m = re.search(PALABRAS, limpio, re.I)
            assert not m, f"{f.name}:{n}: texto en espanol {m.group(0)!r}: {linea.strip()[:100]}"
