"""Datos de ejemplo para ver el workspace sin gastar tokens:  make demo

Crea, por la propia API de `ajustes` (igual que lo haria la interfaz): el catalogo `demo` con un esquema, dos volumenes con
CSV, dos tablas sobre ellos, el job `daily-report` (un script `.py` que lee un volumen y escribe un resumen en otro, mas un
prompt de agente) y, en el estado del worker, un historial de runs de `memo-agent` y `daily-report` (marcados `demo…`).
Para limpiar todo: `docker compose --profile ui down -v`."""
from __future__ import annotations

import json
import os
import random
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

API = os.environ.get("AJUSTES_URL", "http://ajustes:8000")
CABECERAS = {"Host": "localhost", "X-Requested-With": "memo-agente"}

TAREAS = ["Responder correo de la universidad", "Resumir paper sobre agentes", "Borrador de post para LinkedIn",
          "Revisar PR de la app", "Ordenar notas de la semana", "Buscar vuelos baratos a Medellin"]

SCRIPT = '''"""Reads the cost history from a volume and writes a short summary to another volume."""
import csv
import sys
from collections import defaultdict
from pathlib import Path

origen = Path("/Volumes/demo/analytics/raw/costs.csv")
destino = Path("/Volumes/demo/analytics/reports/summary.md")
dias = int(sys.argv[1]) if len(sys.argv) > 1 else 7

filas = list(csv.DictReader(origen.open(encoding="utf-8")))[-dias * 2:]
por_job = defaultdict(lambda: [0, 0.0, 0])
for f in filas:
    p = por_job[f["job"]]
    p[0] += 1
    p[1] += float(f["usd"])
    p[2] += int(f["tokens"])

lineas = [f"# Cost summary (last {dias} days)", ""]
for job, (n, usd, tokens) in sorted(por_job.items(), key=lambda kv: -kv[1][1]):
    lineas.append(f"- **{job}**: {n} runs, ${usd:.2f}, {tokens:,} tokens")
destino.write_text("\\n".join(lineas) + "\\n", encoding="utf-8")
print(f"{len(filas)} rows -> {destino}")
'''

PROMPT = '''Read the summary below and write two plain sentences for a weekly update: what cost the most and one thing to watch.

{{tasks.summarize.values.output}}
'''

JOB = """resources:
  jobs:
    daily_report:
      name: daily-report
      description: Summarizes the cost history stored in a volume and writes a short update.
      max_concurrent_runs: 1
      parameters:
        - name: days
          default: "7"
      schedule:
        quartz_cron_expression: "0 0 7 * * ?"
        timezone_id: America/Bogota
        pause_status: PAUSED
      tasks:
        - task_key: summarize
          description: Reads /Volumes/demo/analytics/raw/costs.csv and writes reports/summary.md
          spark_python_task:
            python_file: /Workspace/memo-agente/daily-report/summarize.py
            source: WORKSPACE
            parameters:
              - "{{job.parameters.days}}"
        - task_key: narrate
          depends_on:
            - task_key: summarize
          notebook_task:
            notebook_path: /Workspace/memo-agente/daily-report/narrate.md
            source: WORKSPACE
            base_parameters:
              skills: concise-summary
              max_usd: "0.30"
"""


def llamar(metodo: str, ruta: str, cuerpo=None, crudo: bytes | None = None, tolerar: tuple = ()):
    datos = crudo if crudo is not None else (json.dumps(cuerpo).encode() if cuerpo is not None else None)
    req = urllib.request.Request(API + ruta, data=datos, method=metodo, headers={**CABECERAS, "Content-Type": "application/json" if crudo is None else "application/octet-stream"})
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        detalle = json.loads(e.read() or b"{}").get("detail", "")
        if e.code in tolerar or "already exists" in detalle:
            return {}
        raise SystemExit(f"{metodo} {ruta} -> {e.code}: {detalle}") from None


def csv_costos(rnd: random.Random, ahora: datetime) -> str:
    filas = ["date,job,usd,tokens"]
    for dia in range(29, -1, -1):
        fecha = (ahora - timedelta(days=dia)).date().isoformat()
        for job, base in (("memo_agent", 0.9), ("daily_report", 0.12)):
            filas.append(f"{fecha},{job},{round(rnd.uniform(base * 0.4, base * 1.6), 2)},{rnd.randint(3000, 22000)}")
    return "\n".join(filas) + "\n"


def csv_tareas(rnd: random.Random) -> str:
    lineas = ["id,title,list,status,minutes"]
    for i in range(1, 41):
        lineas.append(f"{i},{TAREAS[rnd.randrange(len(TAREAS))]},CLAUDE,{rnd.choice(['done', 'done', 'done', 'waiting', 'failed'])},{rnd.randint(1, 14)}")
    return "\n".join(lineas) + "\n"


def eventos_demo(inicio: datetime, seg: float, tarea: str, fallo: bool, rnd: random.Random) -> dict:
    """Linea de tiempo de ejemplo: lo importante de un run con proyecto (sin cada llamada a una herramienta)."""
    iso = lambda s: (inicio + timedelta(seconds=s)).isoformat(timespec="seconds")  # noqa: E731
    archivos = rnd.sample(["src/app.py", "src/ui/footer.html", "README.md", "tests/test_footer.py", "docs/changelog.md"], rnd.randint(1, 3))
    rama = f"claude/{inicio:%m%d}-{rnd.randint(100, 999)}"
    t = lambda tipo, texto, f, **k: {"t": iso(f), "tipo": tipo, "texto": texto, "tarea": tarea[:80], **k}  # noqa: E731
    ev = [t("proyecto", "Project example (example/app)", 1, recurso="example"), t("talla", "Size S (asked in the task)", 1),
          t("valoracion", "Assessment leans to 'hacer' (confidence 0.82)", 8), t("rama", f"Worktree on branch {rama}", 10, recurso=rama),
          t("agente_inicia", "Agent working in the project worktree", 11, recurso="agent-1")]
    if fallo:
        ev.append(t("error", "claude excedio 900s", seg))
    else:
        ev += [t("archivo_modificado", f"Changed {a}", seg - 6, recurso=a) for a in archivos]
        pr = f"https://github.com/example/app/pull/{rnd.randint(10, 99)}"
        ev += [t("validacion", "Checks passed: changes: ok; forbidden files: ok; secrets scan: ok; diff size: ok; pytest -q: ok", seg - 4),
               t("pr", f"Draft pull request opened: {pr}", seg - 2, recurso=pr), t("resultado", "hecha: change ready for review", seg)]
    rec = {"archivos": [] if fallo else archivos, "ramas": [rama], "prs": [] if fallo else [pr], "ambientes": [], "agentes": ["agent-1"], "proyectos": ["example"]}
    return {"eventos": ev, "recursos": rec}


def historial(rnd: random.Random, ahora: datetime) -> dict:
    iso = lambda t: t.isoformat(timespec="seconds")  # noqa: E731
    jobs: dict[str, list] = {"memo_agent": [], "daily_report": []}
    for dia in range(20, -1, -1):
        for franja, hora in enumerate((8, 18)):
            inicio = (ahora - timedelta(days=dia)).replace(hour=hora, minute=rnd.randint(0, 3), second=0, microsecond=0)
            if inicio > ahora or rnd.random() < 0.2:
                continue
            fallo = rnd.random() < 0.1
            tarea = TAREAS[rnd.randrange(len(TAREAS))]
            seg, usd, tokens = rnd.uniform(20, 140), rnd.uniform(0.2, 1.4), rnd.randint(6000, 24000)
            fin = inicio + timedelta(seconds=seg)
            jobs["memo_agent"].append({"id": f"demo{dia:02d}{franja}", "inicio": iso(inicio), "fin": iso(fin), "estado": "Failed" if fallo else "Succeeded", "disparador": "programada",
                                       "usd": round(usd, 4), "tokens": tokens, "parametros": {}, **eventos_demo(inicio, seg, tarea, fallo, rnd), "tareas": [{"key": "process_google_tasks", "tipo": "spark_python_task", "estado": "Failed" if fallo else "Succeeded",
                                       "inicio": iso(inicio), "fin": iso(fin), "usd": round(usd, 4), "tokens": tokens, "error": "claude excedio 900s" if fallo else None,
                                       "salida": "" if fallo else f"{rnd.randint(1, 4)} task(s) worked"}]})
        inicio = (ahora - timedelta(days=dia)).replace(hour=7, minute=0, second=0, microsecond=0)
        if inicio > ahora:
            continue
        s1, s2 = rnd.uniform(0.4, 1.2), rnd.uniform(6, 20)
        usd, tokens = rnd.uniform(0.03, 0.2), rnd.randint(900, 3500)
        jobs["daily_report"].append({"id": f"demod{dia:02d}", "inicio": iso(inicio), "fin": iso(inicio + timedelta(seconds=s1 + s2 + 1)), "estado": "Succeeded", "disparador": "programada",
                                     "usd": round(usd, 4), "tokens": tokens, "parametros": {"days": "7"}, "tareas": [
            {"key": "summarize", "tipo": "spark_python_task", "estado": "Succeeded", "inicio": iso(inicio), "fin": iso(inicio + timedelta(seconds=s1)), "usd": 0.0, "tokens": 0, "error": None, "salida": "14 rows -> /Volumes/demo/analytics/reports/summary.md"},
            {"key": "narrate", "tipo": "notebook_task", "estado": "Succeeded", "inicio": iso(inicio + timedelta(seconds=s1)), "fin": iso(inicio + timedelta(seconds=s1 + s2)), "usd": round(usd, 4), "tokens": tokens, "error": None,
             "salida": "memo_agent cost the most this week; keep an eye on the two failed runs."}]})
    return jobs


def mapa_demo(ahora: datetime) -> dict:
    """Un programa de ejemplo para la pestaña Flows: leer una pagina, limpiar, guardar y avisar por correo, con un ticket en un PR abierto y otro que fallo."""
    paso = lambda i, n, k, nota, *an: {"id": i, "name": n, "kind": k, "note": nota, "anchors": [{"repo": "price-watch", "file": f, "symbol": s, "line": l} for f, s, l in an]}  # noqa: E731
    flecha = lambda a, b, l="": {"from": a, "to": b, "label": l}  # noqa: E731
    hace = lambda h: (ahora - timedelta(hours=h)).replace(tzinfo=None).isoformat(timespec="seconds")  # noqa: E731
    it = lambda t, titulo, estado, h, tocados, **k: {"id": f"{t}-demo", "task": t, "title": titulo, "date": hace(h), "state": estado, "touched": tocados, "outside": [], "prs": [], "ops": [],  # noqa: E731
                                                     "summary": "", "updated": True, "reason": "", **k}
    pr = lambda n, e: [{"url": f"https://github.com/example/price-watch/pull/{n}", "repo": "price-watch", "state": e}]  # noqa: E731
    return {"v": 1, "updated": hace(3), "commits": {}, "stale": ["report"],
            "steps": [paso("start", "Every morning", "start", "A schedule starts the program at 7:00.", ("schedule.yml", "", 0)),
                      paso("scraping", "Read the pages", "step", "Downloads each product page and keeps the raw text.", ("src/scraper.py", "fetch_pages", 18)),
                      paso("cleaning", "Clean the data", "step", "Turns the raw text into tidy rows.", ("src/clean.py", "clean_rows", 9)),
                      paso("valid", "Is it valid?", "decision", "Checks that every row has a name and a price.", ("src/clean.py", "is_valid", 61)),
                      paso("db", "Save prices", "data", "Stores the rows in the prices table.", ("src/store.py", "save", 12)),
                      paso("retry", "Set aside", "step", "Keeps the bad rows to look at later.", ("src/store.py", "quarantine", 40)),
                      paso("report", "Email the changes", "external", "Sends one email with the prices that changed.", ("src/mail.py", "send_report", 22))],
            "edges": [flecha("start", "scraping"), flecha("scraping", "cleaning"), flecha("cleaning", "valid"), flecha("valid", "db", "Yes"), flecha("valid", "retry", "No"), flecha("db", "report")],
            "detail": {"cleaning": {"steps": [paso("cleaning.trim", "Trim the text", "step", "Removes spaces and HTML leftovers.", ("src/clean.py", "trim", 15)),
                                              paso("cleaning.price", "Read the price", "step", "Turns “$1.200” into a number.", ("src/clean.py", "parse_price", 27)),
                                              paso("cleaning.dedupe", "Drop repeats", "step", "Keeps one row per product.", ("src/clean.py", "dedupe", 48))],
                                    "edges": [flecha("cleaning.trim", "cleaning.price"), flecha("cleaning.price", "cleaning.dedupe")]}},
            "runs": [it("demo-1", "Warn when a price drops more than 20%", "open", 3, ["db"], prs=pr(12, "open"), outside=["src/rules.py"], summary="After saving, it now checks for big drops and sends an alert.",
                        ops=[{"op": "step", "id": "alert", "name": "Big drop alert", "kind": "external", "note": "Sends a message when a price falls more than 20%."}, {"op": "edge", "from": "db", "to": "alert"}]),
                     it("demo-2", "Prices with commas are read wrong", "failed", 8, ["cleaning", "cleaning.price"], summary="tests: 2 failed (test_price_with_comma)"),
                     it("demo-3", "Skip repeated products", "merged", 30, ["cleaning", "cleaning.dedupe"], prs=pr(9, "merged"), summary="It keeps only one row per product.")]}


def main() -> None:
    rnd, ahora = random.Random(11), datetime.now(timezone.utc)
    # 1. catalogo, volumenes, archivos y tablas
    obj = lambda kind, parent, name, **k: llamar("POST", "/catalog/objects", {"kind": kind, "parent": parent, "name": name, **k})  # noqa: E731
    obj("catalog", "", "demo", comment="Sample data for the workspace.")
    obj("schema", "demo", "analytics", comment="Costs and tasks of the worker.")
    obj("volume", "demo.analytics", "raw", comment="Input files.")
    obj("volume", "demo.analytics", "reports", comment="Reports written by jobs.")
    subir = lambda ruta, texto: llamar("PUT", f"/catalog/file?volume=demo.analytics.raw&path={ruta}", crudo=texto.encode())  # noqa: E731
    subir("costs.csv", csv_costos(rnd, ahora))
    subir("tasks.csv", csv_tareas(rnd))
    obj("table", "demo.analytics", "costs", comment="Daily cost per job.", source="/Volumes/demo/analytics/raw/costs.csv")
    obj("table", "demo.analytics", "tasks", comment="Tasks the worker handled.", source="/Volumes/demo/analytics/raw/tasks.csv")
    # 2. job que lee un volumen y escribe en otro
    llamar("PUT", "/workspace/file?path=/Workspace/memo-agente/daily-report/summarize.py", {"content": SCRIPT})
    llamar("PUT", "/workspace/file?path=/Workspace/memo-agente/daily-report/narrate.md", {"content": PROMPT})
    llamar("PUT", "/jobs/daily_report", {"yaml": JOB}, tolerar=(400,))
    # 3. ejecuta el script de verdad una vez, para que reports/summary.md exista
    from . import guiones
    ruta_script = Path(os.environ.get("AJUSTES_DIR", "/ajustes")) / "workspace/memo-agente/daily-report/summarize.py"
    r = guiones.ejecutar(ruta_script, ["7"], Path("/tmp/demo"), 30)
    print("script:", r["estado"], r["output"] or r["error"])
    # 4. historial de runs en el estado del worker
    work = Path(os.environ.get("WORKDIR", "/work"))
    work.mkdir(parents=True, exist_ok=True)
    ruta = work / "jobs-estado.json"
    try:
        estado = json.loads(ruta.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        estado = {}
    for clave, runs in historial(rnd, ahora).items():
        reg = estado.setdefault("jobs", {}).setdefault(clave, {"runs": []})
        reg["runs"] = sorted([x for x in reg.get("runs", []) if not x["id"].startswith("demo")] + runs, key=lambda x: x["inicio"], reverse=True)[:50]
    estado.setdefault("atendidos", [])
    estado["actualizado"] = ahora.isoformat(timespec="seconds")
    ruta.write_text(json.dumps(estado), encoding="utf-8")
    # 5. un proyecto de ejemplo con su mapa (pestaña Flows)
    from .fuentes.local import escribir_json
    llamar("PUT", "/projects/price-watch", {"repos": [{"repo": "example/price-watch", "alias": "price-watch"}], "talla": "s"}, tolerar=(400,))
    escribir_json(work / "mapas" / "price-watch.json", mapa_demo(ahora))
    print("demo cargada: catalogo `demo`, 2 volumenes, 2 tablas, job `daily-report`, runs de ejemplo y el proyecto `price-watch` con su mapa (Flows)")


if __name__ == "__main__":
    main()
