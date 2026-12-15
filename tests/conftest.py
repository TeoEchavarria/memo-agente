import sys
from pathlib import Path

import pytest

RAIZ = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RAIZ / "src"))


@pytest.fixture(autouse=True)
def _sin_lectura_en_vivo_recordada():
    """Lo que la interfaz recuerda de un Refresh vive en memoria del proceso: no debe pasar de una prueba a otra."""
    from agente.fuentes import local
    local._VIVO.clear()
    yield
    local._VIVO.clear()
