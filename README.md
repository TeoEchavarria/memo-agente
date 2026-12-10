# Agente Claude para Memo

Lee la lista **CLAUDE** de Google Tasks (a través de la API de Memo), trabaja cada tarea con `claude -p` y
reporta: *hecha*, *ya está*, *necesito contexto* (con o sin avance) o *necesita tu OK* (acciones hacia afuera).
Corre en Docker; pensado para el PC Windows auxiliar.

```
Google Tasks (lista CLAUDE) ⇄ API de Memo (Vercel + Mongo) ⇄ agente (Docker, PC auxiliar)
                                   ⇅
                       pantalla "Claude" en la web y en Android
```

## Instalar en el PC Windows
1. Docker Desktop (modo Linux containers), con "Start when you log in". En Windows: *Configuración → Energía → nunca suspender*
   (si se apaga, el agente recupera **una** corrida al volver).
2. (Sin token) Inicia sesion una sola vez dentro del contenedor, ver abajo.
3. Copia esta carpeta `agente/` al PC. `copy ejemplo.env .env` y rellena `MEMO_TOKEN`.
4. `docker compose up -d --build` · logs: `docker compose logs -f` · prueba una corrida: `docker compose exec agente python -m agente --una`

## Qué hace y cuándo
- Horarios y topes se cambian desde la pantalla **Claude → Ajustes** (por defecto 08:00 y 18:00).
- **Ejecutar ahora** (web/celular) lo recoge en ≤ `POLL_SEGUNDOS` (180 s por defecto); ese sondeo no gasta tokens.
- Cada tarea: 1) **triaje** sin herramientas (cuestionario tipado, queda guardado como dato de decisión),
  2) **trabajo** con herramientas. `TRIAJE_PREVIO=0` lo desactiva.

## Seguridad
- Sesión de `claude` aislada: `--strict-mcp-config`, `--setting-sources ""`, `--permission-mode dontAsk`, solo las herramientas de
  `config/agente.yml`. **Probado:** sin ese aislamiento una tarea trivial costó $1.22 y 300 mil tokens (cargaba 111 herramientas MCP).
- Servidores MCP (Gmail, Drive, Zernio…) van en `config/mcp.json` (ver `mcp.ejemplo.json`). Mientras una tarea se prepara solo
  se exponen las herramientas de **lectura** listadas en `agente.yml`; el servidor completo se abre únicamente para una tarea
  que **tú aprobaste**. Límite honesto: una vez aprobada, el agente puede usar cualquier herramienta de ese servidor, no solo la acción descrita.
- No se pudo comprobar aquí si los conectores de claude.ai (Gmail/Drive) están disponibles con un token de `setup-token`;
  si no, hay que declarar servidores MCP propios en `mcp.json`. Pruébalo con `--una` en el PC.
- Contenedor sin capacidades, sin acceso al host, 2 GB de RAM.

## Tope de consumo
Lo impone el **servidor** (HTTP 429 al abrir corrida) con tokens/hora y tokens/24 h, y el agente lo vuelve a consultar entre tareas.
Los tokens se leen de `modelUsage` (el campo `usage` solo ve la última llamada y subcuenta). `--max-budget-usd` se revisa **entre
turnos**, no dentro de uno: puede excederse en un turno grande.

## Memoria compartida
Vive en Memo (`/api/claude/memoria`). Antes de cada corrida se baja a `/work/memoria`; al final se suben los cambios con control
de versión (un conflicto no pisa: queda como `*.conflicto-<ts>.md`). El agente nunca borra memoria; se borra desde la pantalla.

## Datos de decisión
`GET /api/claude/decisiones` (o botón en Actividad): cuestionario inicial + resultado + tu 👍/👎 o aprobación, listo para entrenar/evaluar un triaje (p. ej. jev).

## Pruebas
`../backend/.venv/bin/python -m pytest tests -q` · `cd ../backend && .venv/bin/python -m pytest -q` ·
UI: `python backend/tests_ui/serve_mock.py &` y `cd backend/tests_ui && npm run test:claude`.

## Puente con tu GTD (Siguientes acciones)

Cuando Claude necesita algo de ti no te obliga a abrir su pantalla: deja una tarea en tu lista **Next Actions**.

- **Pregunta** (`espera_usuario`): tarea "Responder a Claude: …". Escribe tu respuesta debajo de `--- Tu respuesta ---`
  y márcala como hecha: la respuesta vuelve al hilo y la tarea original sale de nuevo a la cola del agente.
- **Aprobación** (`necesita_ok`): tarea "Aprobar (Claude): …". Escribe `SI` o `NO` (con nota opcional) y márcala hecha.
  Una respuesta que no se entiende NUNCA aprueba: se vuelve a preguntar.
- Si contestas desde la pantalla Claude de Memo, la tarea de GTD se cierra sola. Si la borras, se descarta y la
  pregunta sigue esperando en la pantalla.
- El vínculo no es una etiqueta visible: se guarda en Mongo (`pendiente_gtd`) y sobrevive a que la muevas de lista.

Si no existe una lista "Next Actions", todo sigue funcionando solo desde la pantalla de Claude.

## Iniciar sesion de Claude (una sola vez)
`setup-token` no funciono, asi que se usa el login normal. La sesion queda en el volumen `sesion` y sobrevive a reinicios y reconstrucciones.

```
docker compose build
docker compose run --rm -it agente claude
```
En la pantalla de login elige *Claude account with subscription*, abre el enlace en cualquier navegador, pega el codigo en la terminal, escribe `/exit` y luego `docker compose up -d`.
No definas `CLAUDE_CODE_OAUTH_TOKEN` ni `ANTHROPIC_API_KEY`: tendrian prioridad sobre la sesion guardada.

## Repos de GitHub y PRs
Con `GITHUB_TOKEN` en `.env` (fine-grained: Contents RW, Pull requests RW, Metadata R) el agente clona en `/work/repos`, trabaja en ramas `claude/*` y abre PRs; `agente.yml` -> `bash` limita los comandos (no `main`, no `--force`). Activa *branch protection* en `main` de cada repo para que sea imposible empujar ahi aunque el agente lo intentara. Sin token no toca repos.

## Interfaz y observabilidad opcionales (MLflow + workspace)
Cada llamada a `claude -p` (triaje, preparar, ejecutar) puede quedar como una corrida de MLflow, y una interfaz de solo lectura
con nombres y aire de Databricks las muestra:

- **Job runs**: cada llamada con su estado, duración, tokens y costo, y el detalle de cada una.
- **Usage**: costo y tokens por día y por job, y los topes de consumo que impone Memo.
- **Catalog**: *Tables* (corridas de MLflow y colecciones de Memo), *Volumes* (archivos de `memoria` y `espacio`) y
  *Connections* (Memo, MLflow, worker, sesión de Claude, GitHub y MCP, con qué hacer si algo falta).

1. En `.env`: `OBS=1` y `MLFLOW_TRACKING_URI=http://mlflow:5000`.
2. `make obs` y abre http://localhost:8080. `make demo` carga corridas de ejemplo; `make smoke` prueba su seguridad.

Si no defines `MLFLOW_TRACKING_URI`, o MLflow está caído, el agente trabaja igual. **MLflow no se publica**: su propia interfaz
(con su Assistant y su AI Gateway) no es alcanzable; solo la nuestra le habla, por una lista blanca de endpoints (`nginx/`).
La interfaz no tiene login y escucha solo en `127.0.0.1`. Medido: ~370 MB de RAM para MLflow y ~10 MB para la interfaz.

> Proyecto independiente: no está afiliado a Databricks ni usa su logo o marca. Los nombres (Job runs, Catalog, Volumes…) son términos genéricos.

## Créditos y licencia
Apache-2.0 (ver `LICENSE`). Usa MLflow y nginx, y se inspira en Atlas, Kestra y el workspace de Databricks; ver `NOTICE` y `docs/referentes.md`.
