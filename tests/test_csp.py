"""La CSP de nginx llega a todas las respuestas y la interfaz no depende de nada que ella bloquee."""
import re
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent


def test_las_cabeceras_de_nginx_van_solo_en_el_servidor():
    # Un `add_header` dentro de una `location` anula los del servidor: la pagina se quedaba sin CSP.
    texto = (RAIZ / "nginx" / "default.conf.template").read_text()
    fuera = texto[:texto.index("location ")]
    assert "add_header Content-Security-Policy" in fuera and "frame-ancestors 'none'" in fuera
    lineas = [x.split("#")[0] for x in texto[len(fuera):].splitlines()]
    assert not [x for x in lineas if "add_header" in x]


def test_la_interfaz_no_usa_manejadores_en_linea():
    malos = [f"{f.name}:{i}" for f in sorted((RAIZ / "ui").iterdir()) if f.suffix in (".js", ".html")
             for i, x in enumerate(f.read_text().splitlines(), 1) if re.search(r"""<[^>]*\son[a-z]+=["']""", x)]
    assert malos == []
