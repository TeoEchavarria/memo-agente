import base64

import pytest

from agente import adjuntos as AD


def b64(b):
    return base64.b64encode(b).decode()


PNG = b"\x89PNG\r\n\x1a\n" + b"x" * 20
JPG = b"\xff\xd8\xff\xe0" + b"x" * 20


def test_acepta_imagenes_pdf_y_texto_con_su_firma_real():
    r = AD.validar([{"name": "captura.png", "data": b64(PNG)}, {"name": "foto.JPG", "data": b64(JPG)}, {"name": "nota.md", "data": b64("# hola ñ".encode())},
                    {"name": "doc.pdf", "data": b64(b"%PDF-1.7 ...")}, {"name": "a.webp", "data": b64(b"RIFF\x00\x00\x00\x00WEBPxxxx")}])
    assert [(x["nombre"], x["imagen"]) for x in r] == [("captura.png", True), ("foto.JPG", True), ("nota.md", False), ("doc.pdf", False), ("a.webp", True)]


@pytest.mark.parametrize("lista,motivo", [
    ([{"name": "virus.exe", "data": b64(b"MZ")}], "not allowed"),
    ([{"name": "falso.png", "data": b64(b"esto no es una imagen")}], "real .png"),                       # la extension no basta
    ([{"name": "x.txt", "data": b64(b"\xff\xfe\x00binario")}], "real .txt"),
    ([{"name": "sinext", "data": b64(b"x")}], "extension"),
    ([{"name": "a.png", "data": "###no-base64###"}], "not valid"),
    ([{"name": "a.png", "data": ""}], "empty"),
    ([{"name": "a.png", "data": b64(PNG)}] * 6, "At most 5"),
    ([{"name": "a.png", "data": b64(PNG + b"x" * (AD.MAX_BYTES + 1))}], "larger than 5 MB"),
    ("no es lista", "must be a list"),
])
def test_rechaza_lo_que_no_sirve_con_un_motivo(lista, motivo):
    with pytest.raises(AD.ErrorAdjunto, match=motivo):
        AD.validar(lista)


def test_los_nombres_no_traen_rutas_ni_se_pisan():
    assert AD.nombre_seguro("../../etc/pas swd.png") == "pas-swd.png" and AD.nombre_seguro("C:\\x\\y\\cap tura.PNG") == "cap-tura.PNG"
    r = AD.validar([{"name": "a.png", "data": b64(PNG)}, {"name": "a.png", "data": b64(PNG)}])
    assert [x["nombre"] for x in r] == ["a.png", "a-2.png"]


def test_los_enlaces_de_adjuntos_de_un_comentario():
    txt = ("**Feedback**\n\nmira ![a](https://github.com/u/r/raw/memo-adjuntos/.memo-agente/adjuntos/7/20261215-a.png) y "
           "[b](https://github.com/u/r/blob/memo-adjuntos/.memo-agente/adjuntos/7/20261215-b.pdf) otra vez ![a](https://github.com/u/r/raw/memo-adjuntos/.memo-agente/adjuntos/7/20261215-a.png)"
           " y uno ajeno https://github.com/u/r/blob/main/README.md y trucos https://github.com/u/r/blob/memo-adjuntos/.memo-agente/adjuntos/../../.env")
    assert AD.urls_en(txt) == [("u/r", ".memo-agente/adjuntos/7/20261215-a.png"), ("u/r", ".memo-agente/adjuntos/7/20261215-b.pdf")]
