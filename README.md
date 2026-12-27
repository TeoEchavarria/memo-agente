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

## Workspace: jobs, skills, MCP, catálogo y conexiones (interfaz web)
![Jobs](docs/img/01-jobs.png)
![Tasks de un job](docs/img/02-job-tasks.png)
![Runs](docs/img/03-job-runs.png)
![Flows: el mapa del programa](docs/img/06-flows.png)
![Catalog con SQL](docs/img/04-catalog-sql.png)

Una interfaz **oscura, en inglés, con la estructura del workspace de Azure Databricks**, para ver y editar todo lo del agente:

- **Jobs**: cada job es un archivo YAML **en el formato de los Databricks Asset Bundles** (`resources.jobs.<clave>`, `tasks`, `task_key`,
  `depends_on`, `schedule` Quartz, `run_job_task`, `condition_task`…). Se ven, se editan (formularios o el YAML), se pausan, se lanzan con
  *Run now* y se **encadenan** con `depends_on` (dentro de un job) y `run_job_task` (entre jobs). El job `memo-agent` (la lista CLAUDE de
  Google Tasks) viene incluido. Lo que Databricks tiene y aquí no se ejecuta (clusters, `sql_task`, `dbt_task`…) se conserva al guardar
  y se marca como no soportado. Skills y MCP de una tarea-agente se enlazan con `base_parameters: {skills: "a,b", mcp_servers: "gmail"}`.
  Cada job tiene **Runs** (gráfico de duración, matriz de tasks, tabla de runs), **Tasks** (grafo, ▶ correr una task suelta, clonar, desactivar,
  borrar, y un formulario con *Path*) y un panel derecho (*Job details*, *Schedules & Triggers*, *Job parameters*, *Tags*).
  Cada task apunta a un **archivo del workspace** (`/Workspace/memo-agente/<job>/…`): un `.md` es el prompt de una tarea-agente
  (`notebook_task`) y un `.py` es un script (`spark_python_task`). Se editan desde la propia interfaz.
- **Runs**: cada run con el estado de cada task, su salida, duración, tokens y costo.
- **Skills** (`SKILL.md`, el formato abierto *Agent Skills*) y **MCP servers**: se crean y editan ahí; cada task carga solo los que pide.
- **Catalog** (como Unity Catalog, con CRUD completo): catálogos → esquemas → **volúmenes** (carpetas con archivos: subir, crear
  carpetas y archivos, editar, renombrar, descargar, borrar) y **tablas** que creas sobre un CSV/JSON/JSONL de un volumen. Cada tabla
  tiene *Overview*, *Sample Data* (**editor SQL de solo lectura**, dialecto SQLite), *Details* y *Permissions*. Los volúmenes son
  `/Volumes/<catálogo>/<esquema>/<volumen>`: los scripts de los jobs los leen y escriben con esa ruta. El esquema `agent`
  (`memoria`, `espacio`) es de sistema y de solo lectura.
- **Connections**: Memo, sesión de Claude y GitHub se agregan desde la propia interfaz.
- **Usage**: costo y tokens por día y por job, y los topes que impone Memo.

1. `make ui` y abre http://localhost:8080 (`make open`). `make demo` carga datos de ejemplo; `make smoke` prueba la seguridad.

Los runs, el costo y los tokens salen del estado interno del worker (`/work/jobs-estado.json`); no hace falta ningún servicio extra.
Todo job ejecuta un **archivo** del workspace; el trigger (`schedule`, o los horarios de Memo) va aparte.

**Seguridad de la interfaz.** No tiene login y escucha solo en `127.0.0.1`. Ahora **escribe**: guarda credenciales, jobs, skills y
servidores MCP en el volumen `ajustes`. Editar un job, una skill o un servidor MCP de tipo comando equivale a dirigir lo que el agente
ejecuta, así que no expongas `UI_BIND` fuera de una red de confianza. Los scripts `.py` corren con entorno limpio, carpeta propia y tiempo máximo, pero **no son un sandbox**: ven lo que ve el contenedor. Defensas: solo `Host` locales (`UI_HOSTS` para añadir otros), `Origin`
igual al `Host`, cabecera propia en toda escritura, los valores secretos **nunca se devuelven**, y `UI_SOLO_LECTURA=1` apaga toda escritura.

> Proyecto independiente: no está afiliado a Databricks ni usa su logo, marca ni código. Implementa el formato público de sus bundles.

## Créditos y licencia
Apache-2.0 (ver `LICENSE`). Usa nginx, implementa el formato de los Databricks Asset Bundles y el de Agent Skills, y se inspira en Atlas y Kestra; ver `NOTICE` y `docs/referentes.md`.

## Proyectos, tallas y varios agentes

Una tarea puede apuntar a un proyecto de GitHub, con uno o varios repos: `[proyecto][repo] #m Cambiar el footer`. La talla (`#xs|#s|#m|#l`) decide cuanto proceso recibe, el agente trabaja en un worktree propio y entrega un PR en borrador (nunca mergea). Ver [docs/proyectos.md](docs/proyectos.md).
Cada proyecto tiene un mapa simple de su lógica (pestaña *Flows*) que el agente actualiza al terminar cada tarea y que puedes corregir: ver [docs/flows.md](docs/flows.md).
También puedes pedirle el trabajo desde Claude Code («usa memo: …»): cada ticket va en su propia sesión, dos a la vez, y los que dependen de otro esperan. Ver [docs/claude-code.md](docs/claude-code.md).
Las tareas pueden llegar de Google Tasks (directo o via Memo), GitHub Projects o Azure DevOps: ver [docs/fuentes.md](docs/fuentes.md).
