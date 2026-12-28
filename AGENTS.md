# AGENTS.md

Guía para agentes de código (Claude Code, Codex…) y para personas que trabajan en este repo.

## Qué es
Agente local en Docker que trabaja la lista **CLAUDE** de Google Tasks. Lee las tareas por la API de Memo,
las resuelve con `claude -p` y reporta: *hecha*, *ya está*, *necesito contexto* o *necesita tu OK*.
Solo habla con la API de Memo por HTTP (`MEMO_URL`, `MEMO_TOKEN`); el servidor y las pantallas viven en otro repo (Memo).

## Comandos (`make help` los lista)
```bash
make test        # pytest
make una         # una corrida ahora (necesita .env y la sesión de Claude)
make politica    # muestra la política efectiva que sale de config/agente.yml
make up / down   # agente en Docker
make ui          # agente + workspace web en http://localhost:8080 (make open lo abre)
make demo        # catálogo, tablas, jobs y runs de ejemplo para ver el workspace
make smoke       # prueba de seguridad de la interfaz
make logs
```

## Arquitectura
- `src/agente/corrida.py`: una corrida (tareas pendientes → triaje → trabajo → reporte).
- `src/agente/ejecutor.py`: arma y lanza `claude -p`, lee su JSON (`modelUsage`, `total_cost_usd`, `duration_ms`).
- `src/agente/config.py`: `Config` (entorno) y `Politica` (declaración en `config/agente.yml`).
- `config/agente.yml`: **la declaración**: herramientas, servidores MCP de solo lectura, comandos `bash`, topes locales.
- `src/agente/jobs.py`: jobs declarativos en el formato de los Databricks Asset Bundles (parseo, validación, DAG, cron Quartz, edición que conserva comentarios).
- `src/agente/runner.py`: ejecuta un job (tasks en orden, `run_if`, `run_job_task`, `condition_task`, tareas-agente) y escribe `/work/jobs-estado.json`.
- `src/agente/declaracion.py` y `secretos.py`: lo editable desde la interfaz (jobs, prompts, skills, MCP, credenciales) en el volumen `/ajustes`.
- `src/agente/guiones.py`: ejecuta scripts `.py` de una task (entorno limpio, timeout; no es un sandbox). `src/agente/consulta.py`: motor SQL de solo lectura (SQLite en memoria, autorizador, tope de filas y tiempo) para *Sample Data*.
- `src/agente/ajustes.py`: servicio interno (stdlib) que escribe ese volumen y reenvía Memo en solo lectura. Sin puertos publicados.
- `src/agente/programador.py`: `bucle_jobs` decide qué job toca (cron del `schedule`, horarios de Memo, *Run now*).
- `src/agente/estado.py`: escribe `/work/conexiones.json` (solo booleanos) para el panel Connections.
- `src/agente/catalogo.py`: Catalog (catálogo → esquema → volúmenes con archivos y tablas sobre un CSV/JSON). Los volúmenes son `/Volumes/<c>/<s>/<v>`, compartidos con el agente; el esquema `agent` (memoria, espacio) es de sistema y de solo lectura.
- `src/agente/bugs.py`: reporte de bugs desde la interfaz (botón arriba a la derecha, `ui/bugs.js`, `ui/capture.js`): parecido con los issues abiertos (embedding por hashing, sin dependencias), evidencia en la rama `bug-evidence`, issue nuevo o comentario + 👍. Repo destino: `BUGS_REPO`. Rutas: `/api/settings/bugs/{config,similar,report}`.
- `ui/canvas.js`: el lienzo que comparten Flows y Jobs (tarjeta con icono por tipo, insignia de estado, flechas en ángulo recto, zoom). Lo que dibuje pasos o tasks lo usa; no se hace otro.
- `src/agente/mapa.py`, `cartografo.py`, `mapa_api.py`, `ui/flows.js`: pestaña **Flows**, el mapa simple de la lógica del programa. `mapa` es puro (operaciones, anclas al código), `cartografo` lo dibuja y lo pone al día tras cada entrega (nunca bloquea la entrega) y `mapa_api` lo sirve. El agente escribe `/work/mapas/<p>.json`; las correcciones de personas van en `/ajustes/mapas/<p>.json`. Ver `docs/flows.md`.
- `src/agente/corrida.py`: una corrida trabaja `tickets_a_la_vez` tickets juntos (2 por defecto). Los hilos solo trabajan; empezar, cobrar y decidir pasa en el hilo principal, y las llamadas a la fuente van de a una (`_EnTurno`). `src/agente/dependencias.py`: el orden `Depends on #12`, leído de la descripción del ticket (sin otro estado guardado).
- `src/agente/puente.py` y `android/`: app móvil (Kotlin). El puente llama al relevo `/api/movil` de Memo, sube la foto del estado y ejecuta una lista cerrada de órdenes contra `ajustes`. **No ampliar la lista (ni fusionar PR) sin que el dueño lo pida.** Ver `docs/app-movil.md`.
- `plugin/`: el plugin de Claude Code (`servidor.py`: MCP por stdio y `wait`, solo stdlib; `skills/memo`). Respuestas cortas a propósito y **sin herramienta para fusionar**. `.claude-plugin/marketplace.json` lo publica. Ver `docs/claude-code.md`.
- `src/agente/entrada.py`: entrada del job de Google Tasks; su script vive en `/Workspace/memo-agente/system/` y corre con las credenciales del worker (los demás scripts, con entorno limpio).
- `ui/`: interfaz en inglés (HTML + JS puro en scripts por página, sin build). `nginx/`: lista blanca de rutas; el token de Memo lo pone `ajustes`, nunca el navegador.
- Horarios y tope de consumo viven en Memo (pantalla Claude → Ajustes), no aquí.

## Reglas
- `claude -p` siempre con `--strict-mcp-config --setting-sources ""`: sin ellos carga ~111 herramientas MCP y una tarea trivial cuesta ~60× más.
- Contar tokens con `modelUsage`, no con `usage` (subcuenta).
- La interfaz solo escribe por `/api/settings` (servicio `ajustes`), con cabecera de confirmación y `Host` local. No añadas otras rutas de escritura; ante cualquier cambio corre `make smoke`.
- Ningún endpoint de `ajustes` devuelve valores de credenciales, `env` o `headers` de MCP: solo claves y booleanos.
- Los jobs deben seguir siendo YAML válido de Databricks: no inventes claves fuera de `base_parameters`; lo que no se ejecuta se conserva y se marca.
- Las rutas de archivos de tasks son `/Workspace/...` y nunca salen de `workspace/` (`declaracion.ruta_ws`). Las consultas SQL solo aceptan una sentencia SELECT.
- Todo texto visible de `ui/` va en inglés (`tests/test_idioma.py`).
- Nunca guardes valores de credenciales en `conexiones.json`: solo booleanos.
- Todo job ejecuta un archivo del workspace (`.md` prompt o `.py` script); el trigger (`schedule`) va aparte.
- Cambios de permisos: solo en `config/agente.yml`; no ampliar `bash` ni MCP sin que el dueño lo pida.
- Repo público: nunca commitear `.env`, `config/mcp.json`, tokens ni datos personales. Revisar antes de cada push.
- Si copias o adaptas código de otro proyecto: comprueba su licencia, pon atribución en el archivo y añádelo a `NOTICE` y `docs/referentes.md`.

## Verificar un cambio
`make test` en verde → `docker compose config -q` → si tocaste `nginx/`, `ui/` o `docker-compose.yml`: `make ui` y `make smoke`.
