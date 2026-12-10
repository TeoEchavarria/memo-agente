"""API de Memo falsa en memoria para probar el agente sin red."""
import httpx

from agente.api import TopeAgotado


def _http(codigo):
    return httpx.HTTPStatusError("x", request=httpx.Request("PUT", "http://x"), response=httpx.Response(codigo))


class ApiFalsa:
    def __init__(self, tareas=None, memoria=None, permitido=True):
        self.tareas = tareas or []
        self.mem = {k: {"version": 1, "contenido": v} for k, v in (memoria or {}).items()}
        self.permitido = permitido
        self.resultados = []
        self.corridas = []
        self.cerradas = []
        self.conflicto_en = set()

    def pendientes(self):
        return self.tareas

    def config(self):
        return {"permitido": self.permitido, "config": {"horarios": []}}

    def iniciar_corrida(self, disparador):
        if not self.permitido:
            raise TopeAgotado("tope por hora alcanzado")
        self.corridas.append(disparador)
        return {"corrida_id": "C1", "usd_corrida": 2.0}

    def cerrar_corrida(self, cid, **datos):
        self.cerradas.append((cid, datos))

    def resultado(self, tid, cuerpo):
        self.resultados.append((tid, cuerpo))
        return {"estado": cuerpo["estado"]}

    def memoria(self):
        return [{"ruta": r, "version": m["version"], "contenido": m["contenido"]} for r, m in sorted(self.mem.items())]

    def memoria_guardar(self, ruta, contenido, version):
        if ruta in self.conflicto_en:
            raise _http(409)
        actual = self.mem.get(ruta)
        if actual and version is not None and version != actual["version"]:
            raise _http(409)
        v = (actual["version"] + 1) if actual else 1
        self.mem[ruta] = {"version": v, "contenido": contenido}
        return {"ruta": ruta, "version": v}
