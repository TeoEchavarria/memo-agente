"""python -m agente            -> bucle permanente (lo que corre en Docker)
   python -m agente --una     -> una corrida ahora y sale (para probar)"""
from __future__ import annotations

import argparse
import logging

from .api import MemoAPI
from .config import Config, Politica
from . import corrida, programador
from .estado import escribir as escribir_conexiones


def main() -> None:
    ap = argparse.ArgumentParser(prog="agente")
    ap.add_argument("--una", action="store_true", help="una sola corrida ahora")
    ap.add_argument("--politica", action="store_true", help="muestra la politica efectiva (agente.yml) y sale")
    args = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    cfg = Config.desde_entorno()
    pol = Politica.cargar(cfg)
    api = MemoAPI(cfg.memo_url, cfg.memo_token)
    cfg.memoria_dir.mkdir(parents=True, exist_ok=True)       # la interfaz lista estas carpetas aunque aun no haya corridas
    cfg.espacio_dir.mkdir(parents=True, exist_ok=True)
    escribir_conexiones(cfg, pol)
    if args.politica:
        import dataclasses, json
        print(json.dumps(dataclasses.asdict(pol), indent=2, ensure_ascii=False, default=list))
        return
    if args.una:
        print(corrida.correr(cfg, api, pol, "manual"))
        return
    logging.getLogger("agente").info("agente listo; sondeo cada %ss, zona %s", cfg.poll_segundos, cfg.zona)
    programador.bucle(cfg, api, pol)


if __name__ == "__main__":
    main()
