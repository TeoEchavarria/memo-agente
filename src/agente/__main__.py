"""python -m agente            -> bucle permanente (lo que corre en Docker)
   python -m agente --una     -> una corrida ahora y sale (para probar)"""
from __future__ import annotations

import argparse
import logging

from .api import MemoAPI
from .config import Config, Politica
from . import corrida, programador


def main() -> None:
    ap = argparse.ArgumentParser(prog="agente")
    ap.add_argument("--una", action="store_true", help="una sola corrida ahora")
    args = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    cfg = Config.desde_entorno()
    pol = Politica.cargar(cfg)
    api = MemoAPI(cfg.memo_url, cfg.memo_token)
    if args.una:
        print(corrida.correr(cfg, api, pol, "manual"))
        return
    logging.getLogger("agente").info("agente listo; sondeo cada %ss, zona %s", cfg.poll_segundos, cfg.zona)
    programador.bucle(cfg, api, pol)


if __name__ == "__main__":
    main()
