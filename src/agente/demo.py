"""Datos de ejemplo para ver la interfaz sin gastar tokens:  make demo

Crea unas corridas en MLflow (con "[demo]" en el nombre y fechas de las ultimas semanas) y un par de archivos
de muestra en el volumen. Los de `memoria/` los borra el agente en su primera corrida real (Memo manda).
Para limpiar todo: `docker compose --profile obs down -v`."""
from __future__ import annotations

import json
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
    historial: dict[str, list] = {"memo_agent": [], "digest": []}
    iso = lambda t: t.isoformat(timespec="seconds")  # noqa: E731

    def llamada(job, job_run, task_key, modo, tid, titulo, inicio, tokens, usd, seg, turnos, error):
        nonlocal n
        ms = int(inicio.timestamp() * 1000)
        tags = {"job": job, "job_run": job_run, "task_key": task_key, "tarea_id": tid, "modo": modo, "estado_tarea": "nueva",
                "sesion": f"{tid}-{modo[0]}", "resultado": "error" if error else "ok"}
        if error:
            tags["error"] = "claude excedio 900s"
        run = cli.create_run(exp_id, start_time=ms, tags=tags, run_name=f"{modo}: {titulo}")
        for clave, valor in (("tokens", tokens), ("tokens_cache_lectura", 0), ("usd", round(usd, 3)), ("duracion_s", round(seg, 1)), ("turnos", turnos)):
            cli.log_metric(run.info.run_id, clave, valor, timestamp=ms)
        cli.set_terminated(run.info.run_id, "FINISHED", end_time=ms + int(seg * 1000))
        n += 1

    for dia in range(20, -1, -1):
        for franja, hora in enumerate((8, 18)):
            if rnd.random() < 0.25:
                continue
            inicio = (ahora - timedelta(days=dia)).replace(hour=hora, minute=rnd.randint(0, 3), second=0, microsecond=0)
            if inicio > ahora:
                continue
            job_run = f"demo{dia:02d}{franja}"
            usd_total = tokens_total = 0
            fallo = rnd.random() < 0.12
            t = inicio
            for k in range(rnd.randint(0, 3)):
                titulo, tid = "[demo] " + TAREAS[rnd.randrange(len(TAREAS))], f"demo{dia:02d}{franja}{k}"
                for modo, tokens, usd, seg, turnos in (
                    ("triaje", rnd.randint(300, 600), rnd.uniform(.015, .05), rnd.uniform(.7, 1.8), 1),
                    ("preparar", rnd.randint(2500, 15000), rnd.uniform(.15, 1.1), rnd.uniform(8, 60), rnd.randint(3, 12)),
                ):
                    error = fallo and modo == "preparar" and k == 0
                    llamada("memo_agent", job_run, "process_google_tasks", modo, tid, titulo, t, tokens, usd, seg, turnos, error)
                    usd_total, tokens_total, t = usd_total + usd, tokens_total + tokens, t + timedelta(seconds=seg + 2)
            fin = t + timedelta(seconds=3)
            historial["memo_agent"].append({
                "id": job_run, "inicio": iso(inicio), "fin": iso(fin), "estado": "Failed" if fallo else "Succeeded", "disparador": "programada",
                "usd": round(usd_total, 4), "tokens": tokens_total,
                "tareas": [{"key": "process_google_tasks", "tipo": "python_wheel_task", "estado": "Failed" if fallo else "Succeeded", "inicio": iso(inicio), "fin": iso(fin),
                            "usd": round(usd_total, 4), "tokens": tokens_total, "error": "claude excedio 900s" if fallo else None}]})
    for semana in range(3, -1, -1):                                   # un digest los lunes: collect -> write
        inicio = (ahora - timedelta(days=7 * semana)).replace(hour=7, minute=0, second=0, microsecond=0)
        if inicio > ahora:
            continue
        job_run, t, filas, usd_total, tokens_total = f"demod{semana}", inicio, [], 0.0, 0
        for key in ("collect", "write"):
            tokens, usd, seg = rnd.randint(1500, 6000), rnd.uniform(.05, .3), rnd.uniform(6, 25)
            llamada("digest", job_run, key, "prompt", "", f"[demo] digest/{key}", t, tokens, usd, seg, rnd.randint(2, 5), False)
            filas.append({"key": key, "tipo": "notebook_task", "estado": "Succeeded", "inicio": iso(t), "fin": iso(t + timedelta(seconds=seg)), "usd": round(usd, 4), "tokens": tokens, "error": None})
            usd_total, tokens_total, t = usd_total + usd, tokens_total + tokens, t + timedelta(seconds=seg + 1)
        historial["digest"].append({"id": job_run, "inicio": iso(inicio), "fin": iso(t), "estado": "Succeeded", "disparador": "programada",
                                    "usd": round(usd_total, 4), "tokens": tokens_total, "tareas": filas})
    work = Path(os.environ.get("WORKDIR", "/work"))
    work.mkdir(parents=True, exist_ok=True)
    ruta = work / "jobs-estado.json"
    try:
        estado = json.loads(ruta.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        estado = {}
    for clave, runs in historial.items():
        reg = estado.setdefault("jobs", {}).setdefault(clave, {"runs": []})
        reg["runs"] = sorted([r for r in reg.get("runs", []) if not r["id"].startswith("demo")] + runs, key=lambda r: r["inicio"], reverse=True)[:50]
    estado.setdefault("atendidos", [])
    estado["actualizado"] = iso(ahora)
    ruta.write_text(json.dumps(estado), encoding="utf-8")
    (work / "memoria").mkdir(parents=True, exist_ok=True)
    (work / "memoria" / "preferencias-demo.md").write_text("# Preferencias (ejemplo)\n\n- Respuestas cortas y en espanol.\n- Antes de publicar algo, pedir aprobacion.\n", encoding="utf-8")
    (work / "espacio" / "demo-tarea").mkdir(parents=True, exist_ok=True)
    (work / "espacio" / "demo-tarea" / "borrador.md").write_text("# Borrador de post (ejemplo)\n\nLos agentes que mejor funcionan son los que saben cuando preguntar.\n", encoding="utf-8")
    print(f"{n} llamadas y {sum(len(v) for v in historial.values())} runs de jobs de ejemplo cargados")


if __name__ == "__main__":
    main()
