"""Datos de ejemplo para ver la interfaz sin gastar tokens:  make demo

Crea unas corridas en MLflow (con "[demo]" en el nombre y fechas de las ultimas semanas) y un par de archivos
de muestra en el volumen. Los de `memoria/` los borra el agente en su primera corrida real (Memo manda).
Para limpiar todo: `docker compose --profile obs down -v`."""
from __future__ import annotations

import os
import random
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .config import Config

TAREAS = ["Responder correo de la universidad", "Resumir paper sobre agentes", "Borrador de post para LinkedIn",
          "Revisar PR de la app", "Ordenar notas de la semana", "Buscar vuelos baratos a Medellin"]


def main() -> None:
    cfg = Config.desde_entorno()
    if not cfg.mlflow_uri:
        raise SystemExit("define MLFLOW_TRACKING_URI (p. ej. http://mlflow:5000) y construye con OBS=1")
    from mlflow import MlflowClient
    cli = MlflowClient(cfg.mlflow_uri)
    exp = cli.get_experiment_by_name(cfg.mlflow_experimento)
    exp_id = exp.experiment_id if exp else cli.create_experiment(cfg.mlflow_experimento)
    rnd = random.Random(7)
    ahora = datetime.now(timezone.utc)
    n = 0
    for dia in range(20, -1, -1):
        for k in range(rnd.randint(0, 3)):
            titulo, tid = "[demo] " + TAREAS[rnd.randrange(len(TAREAS))], f"demo{dia:02d}{k}"
            inicio = ahora - timedelta(days=dia, hours=rnd.randint(0, 9), minutes=rnd.randint(0, 59))
            fallo = rnd.random() < 0.12
            for modo, tokens, usd, seg, turnos in (
                ("triaje", rnd.randint(300, 600), rnd.uniform(.015, .05), rnd.uniform(.7, 1.8), 1),
                ("preparar", rnd.randint(2500, 15000), rnd.uniform(.15, 1.1), rnd.uniform(8, 60), rnd.randint(3, 12)),
            ):
                ms = int(inicio.timestamp() * 1000) + (0 if modo == "triaje" else 4000)
                error = fallo and modo == "preparar"
                tags = {"tarea_id": tid, "modo": modo, "estado_tarea": "nueva", "sesion": f"{tid}-{modo[0]}", "resultado": "error" if error else "ok"}
                if error:
                    tags["error"] = "claude excedio 900s"
                run = cli.create_run(exp_id, start_time=ms, tags=tags, run_name=f"{modo}: {titulo}")
                for clave, valor in (("tokens", tokens), ("tokens_cache_lectura", 0), ("usd", round(usd, 3)), ("duracion_s", round(seg, 1)), ("turnos", turnos)):
                    cli.log_metric(run.info.run_id, clave, valor, timestamp=ms)
                cli.set_terminated(run.info.run_id, "FINISHED", end_time=ms + int(seg * 1000))
                n += 1
    work = Path(os.environ.get("WORKDIR", "/work"))
    (work / "memoria").mkdir(parents=True, exist_ok=True)
    (work / "memoria" / "preferencias-demo.md").write_text("# Preferencias (ejemplo)\n\n- Respuestas cortas y en espanol.\n- Antes de publicar algo, pedir aprobacion.\n", encoding="utf-8")
    (work / "espacio" / "demo-tarea").mkdir(parents=True, exist_ok=True)
    (work / "espacio" / "demo-tarea" / "borrador.md").write_text("# Borrador de post (ejemplo)\n\nLos agentes que mejor funcionan son los que saben cuando preguntar.\n", encoding="utf-8")
    print(f"{n} corridas de ejemplo cargadas")


if __name__ == "__main__":
    main()
