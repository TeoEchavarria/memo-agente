"""python -m agente            -> bucle permanente (lo que corre en Docker)
   python -m agente --una     -> una corrida de Google Tasks ahora y sale (para probar)
   python -m agente --job K   -> corre el job K ahora y sale"""
from __future__ import annotations

import argparse
import logging
import os
import time
from pathlib import Path

from .api import MemoAPI
from .config import Config, Politica
from . import corrida, declaracion, programador, secretos
from .estado import escribir as escribir_conexiones

log = logging.getLogger("agente")


def _preparar(cfg: Config) -> tuple[Politica, MemoAPI]:
    pol = Politica.cargar(cfg)
    cfg.memoria_dir.mkdir(parents=True, exist_ok=True)       # la interfaz lista estas carpetas aunque aun no haya corridas
    cfg.espacio_dir.mkdir(parents=True, exist_ok=True)
    escribir_conexiones(cfg, pol)
    return pol, MemoAPI(cfg.memo_url, cfg.memo_token)


def _marca(d: Path) -> tuple[float, float]:
    return secretos.marca(d), declaracion.marca(d)


def main() -> None:
    ap = argparse.ArgumentParser(prog="agente")
    ap.add_argument("--una", action="store_true", help="una sola corrida de Google Tasks ahora")
    ap.add_argument("--job", metavar="CLAVE", help="corre ese job ahora y sale")
    ap.add_argument("--politica", action="store_true", help="muestra la politica efectiva (agente.yml) y sale")
    args = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    d = secretos.directorio()
    if args.politica or args.una or args.job:
        secretos.aplicar(os.environ, d)
        cfg = Config.desde_entorno()
        pol, api = _preparar(cfg)
        if args.politica:
            import dataclasses, json
            print(json.dumps(dataclasses.asdict(pol), indent=2, ensure_ascii=False, default=list))
        elif args.una:
            print(corrida.correr(cfg, api, pol, "manual"))
        else:
            from . import runner
            todos, _ = declaracion.cargar_jobs(cfg.ajustes_dir, cfg.config_dir)
            por = {j.clave: j for j in todos if not j.errores}
            if args.job not in por:
                raise SystemExit(f"job {args.job!r} no existe o tiene errores: {sorted(por)}")
            print(runner.correr_job(runner.Ctx(cfg, api, pol, runner.Estado(cfg), por), por[args.job], "manual"))
        return
    while True:                                             # un cambio en la interfaz reconstruye todo con los valores nuevos
        marca = _marca(d)
        secretos.aplicar(os.environ, d)
        try:
            cfg = Config.desde_entorno()
        except ValueError as e:
            log.warning("%s: agregala en la interfaz (Catalog > Connections) o en .env. Espero.", e)
            Path(os.environ.get("WORKDIR", "/work")).mkdir(parents=True, exist_ok=True)
            (Path(os.environ.get("WORKDIR", "/work")) / "latido").touch()
            for _ in range(3):
                time.sleep(5)
                if _marca(d) != marca:
                    break
            continue
        pol, api = _preparar(cfg)
        log.info("agente listo; sondeo cada %ss, zona %s", cfg.poll_segundos, cfg.zona)
        programador.bucle_jobs(cfg, api, pol, parar=lambda: _marca(d) != marca)


if __name__ == "__main__":
    main()
