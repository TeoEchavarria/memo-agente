"""El renderizador de markdown de la UI (ui/md.js) es una funcion pura: se prueba con node. Se omite si no hay node."""
import json
import shutil
import subprocess
from pathlib import Path

import pytest

MD = Path(__file__).resolve().parents[1] / "ui" / "md.js"
pytestmark = pytest.mark.skipif(shutil.which("node") is None, reason="node no esta instalado")


def md(texto: str) -> str:
    js = f"const fs=require('fs'),vm=require('vm');const c={{}};vm.createContext(c);vm.runInContext(fs.readFileSync({json.dumps(str(MD))},'utf8'),c);process.stdout.write(c.md({json.dumps(texto)}));"
    return subprocess.run(["node", "-e", js], capture_output=True, text=True, check=True, timeout=30).stdout


def test_el_html_se_escapa_y_no_hay_scripts():
    out = md('<script>alert(1)</script> <img src=x onerror=alert(1)> "comillas" & \'otra\'')
    assert "<script" not in out and "<img" not in out and "&lt;script&gt;" in out and "&amp;" in out and "&quot;" in out


def test_solo_http_y_https_se_vuelven_enlaces():
    out = md("[ok](https://github.com/u/r/pull/3) [mal](javascript:alert(1)) [datos](data:text/html,x) https://a.com/x?y=1&z=2.")
    assert out.count("<a ") == 2 and 'href="https://github.com/u/r/pull/3"' in out and 'rel="noopener noreferrer"' in out
    assert "javascript:alert(1)" in out and 'href="javascript' not in out and 'href="data' not in out
    assert 'href="https://a.com/x?y=1&amp;z=2"' in out                                           # la URL suelta no se come el punto final


def test_titulos_listas_codigo_y_enfasis():
    out = md("## What changed\n\n- Migra **Mercado** a *Otros*\n- Usa `MIGRACION_12_13`\n\n1. uno\n2. dos\n\n> cita\n\n```\ncodigo <x>\nlinea 2\n```")
    assert '<h5 class="md-h">What changed</h5>' in out and "<ul><li>Migra <strong>Mercado</strong> a <em>Otros</em></li>" in out
    assert "<code>MIGRACION_12_13</code>" in out and "<em>" not in out.split("MIGRACION")[1][:30]      # los guiones bajos de un identificador no se vuelven cursiva
    assert "<ol><li>uno</li><li>dos</li></ol>" in out and "<blockquote>cita</blockquote>" in out
    assert "<pre><code>codigo &lt;x&gt;\nlinea 2</code></pre>" in out


def test_parrafos_saltos_y_entradas_raras():
    assert md("uno\ndos\n\ntres") == "<p>uno<br>dos</p><p>tres</p>"
    assert md("") == "" and md("   \n  ") == ""
    assert md("`sin cerrar y **negrita sola") == "<p>`sin cerrar y **negrita sola</p>"
