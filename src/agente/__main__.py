"""python -m agente            -> bucle permanente (lo que corre en Docker)
   python -m agente --una     -> una corrida de Google Tasks ahora y sale (para probar)
   python -m agente --job K   -> corre el job K ahora y sale
   python -m agente --exportar migra.tar.gz [--proyectos a,b]           -> C7: empaqueta hilos y estado de esta instalacion
   python -m agente --importar migra.tar.gz --origen LOGIN [--dry-run]  -> C7: los fusiona en el servidor del equipo
   python -m agente --revertir LOGIN [--dry-run]                         -> C7: deshace las importaciones de LOGIN"""
from __future__ import annotations

import argparse
import logging
import os
from pathlib import Path

from .config import Config, Politica
from . import declaracion, entrada, fuentes, programador, secretos
from .estado import escribir as escribir_conexiones

log = logging.getLogger("agente")


def _preparar(cfg: Config) -> tuple[Politica, fuentes.Fuentes]:
    pol = Politica.cargar(cfg)
    cfg.memoria_dir.mkdir(parents=True, exist_ok=True)       # la interfaz lista estas carpetas aunque aun no haya corridas
    cfg.espacio_dir.mkdir(parents=True, exist_ok=True)
    escribir_conexiones(cfg, pol)
    return pol, fuentes.cargar(cfg)


def _marca(d: Path) -> tuple[float, float, float]:
    try:
        fuentes_mtime = (d / "fuentes.json").stat().st_mtime
    except OSError:
        fuentes_mtime = 0.0
    return secretos.marca(d), declaracion.marca(d), fuentes_mtime


def main() -> None:
    ap = argparse.ArgumentParser(prog="agente")
    ap.add_argument("--una", action="store_true", help="una sola corrida de Google Tasks ahora")
    ap.add_argument("--job", metavar="CLAVE", help="corre ese job ahora y sale")
    ap.add_argument("--politica", action="store_true", help="muestra la politica efectiva (agente.yml) y sale")
    ap.add_argument("--exportar", metavar="ARCHIVO", help="C7: exporta hilos y estado a un .tar.gz y sale")
    ap.add_argument("--proyectos", metavar="A,B", help="con --exportar: solo los hilos de esos proyectos")
    ap.add_argument("--importar", metavar="ARCHIVO", help="C7: importa un .tar.gz exportado (requiere --origen) y sale")
    ap.add_argument("--origen", metavar="LOGIN", help="login de la persona de la que vienen los datos")
    ap.add_argument("--revertir", metavar="LOGIN", help="C7: deshace las importaciones de ese login y sale")
    ap.add_argument("--dry-run", action="store_true", help="con --importar/--revertir: solo informa, no escribe")
    args = ap.parse_args()
    if args.exportar or args.importar or args.revertir:
        _migrar(args)
        return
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
            print(entrada.correr_fuentes(cfg, api, pol, "manual"))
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
        cfg = Config.desde_entorno()
        pol, api = _preparar(cfg)
        log.info("agente listo; sondeo cada %ss, zona %s; fuentes: %s", cfg.poll_segundos, cfg.zona, ", ".join(f"{f.id}({f.tipo})" for f in api.lista) or "ninguna")
        if not api.lista:
            log.warning("no hay fuentes de tareas: conecta una en Connections (Google Tasks, GitHub Projects, Azure DevOps o Memo). Los jobs siguen activos.")
        programador.bucle_jobs(cfg, api, pol, parar=lambda: _marca(d) != marca)


def _migrar(args) -> None:
    import json
    from . import migracion
    cfg = Config.desde_entorno()
    if args.exportar:
        ps = [x.strip() for x in (args.proyectos or "").split(",") if x.strip()] or None
        Path(args.exportar).write_bytes(migracion.exportar(cfg.workdir, cfg.ajustes_dir, ps))
        print(f"exportado: {args.exportar}")
        return
    if args.importar:
        if not args.origen:
            raise SystemExit("--importar requiere --origen <login>")
        inf = migracion.importar(cfg.workdir, Path(args.importar).read_bytes(), args.origen, dry_run=args.dry_run)
    else:
        inf = migracion.revertir(cfg.workdir, args.revertir, dry_run=args.dry_run)
    print(json.dumps(inf, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
