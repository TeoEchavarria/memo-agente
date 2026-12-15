# Fuentes de tareas

memo-agente toma trabajo de una o varias **fuentes** (Connections → Task sources) y devuelve el resultado a la misma fuente.
Cada tarea se escribe como `[proyecto][repo] #talla titulo` (ver [proyectos.md](proyectos.md)). Sin `fuentes.json` y con Memo conectada
todo funciona como antes: Memo es la unica fuente.

| Fuente | De donde sale el trabajo | Donde queda el resultado | Estado |
|---|---|---|---|
| **Google Tasks** | la lista `CLAUDE` (configurable), que es solo la bandeja de entrada | la tarea **se elimina** de la lista al procesarla; si hace falta algo, una tarea **nueva** en `Next Actions` | probada con Google simulado |
| **GitHub Projects (v2)** | items del proyecto en la columna `Ready` | comentario en el issue + mueve la tarjeta (`In review`, `Needs info`, `Done`) | probada con GraphQL simulado |
| **Azure DevOps** | work items en el estado `To Do` | comentario + cambio de estado | **solo API simulada**, sin organizacion real |
| **Memo** | la API de Memo (Google Tasks via Memo) | la de Memo | la de siempre |

El gasto (tokens por hora y dia, USD por corrida) lo controla Memo si esta conectada; con fuentes directas lo controla el agente
(`/ajustes/agente-config.json`: `horarios`, `tokens_hora`, `tokens_dia`, `usd_corrida`, `activo`). "Ejecutar ahora" es el *Run now* del job `memo_agent`.

## Google Tasks directo (sin Memo)
1. En Google Cloud: activa la **Google Tasks API**, crea un cliente OAuth de tipo *Aplicacion web* y agrega el URI de redireccion
   `http://localhost:8080/api/settings/google/callback` (el que muestra el dialogo).
2. **Publica la pantalla de consentimiento** (*In production*). En *Testing* el login caduca a los 7 dias (`invalid_grant`).
3. Connections → *Google (OAuth client)* → pega el ID y el secreto → **Connect**. El refresh token queda en `conexiones.json` (0600).
4. Task sources → *Add source* → Google Tasks.

### Como se comporta la lista CLAUDE
- Es una **bandeja de entrada**: al procesar una tarea (`hecha` o `ya_esta`) el agente la **elimina** de la lista. El historial (resumen, PR, hilo) queda en
  el estado local y en la pantalla Projects.
- Si hace falta otra informacion, la tarea de CLAUDE tambien se elimina y se crea una **tarea nueva** en `Next Actions` con la pregunta concreta:
  `Responder a Claude: <titulo>`. Escribe tu respuesta bajo `--- Tu respuesta ---` y marcala como hecha.
- Cuando el agente **entrega un PR**, la tarea de CLAUDE se elimina y se crea una tarea **minima** de validar: el titulo lleva las etiquetas de la tarea, el
  numero del PR y su estado, `[fime] [fime] 3 status : Open` (varios PR: `3+5`), y la descripcion es solo el enlace. **Toda la informacion esta en el PR**
  (que cambio, supuestos, archivos, comprobaciones, la peticion). Para confirmar, cambia `Open` por `CLOSE` en el titulo (o marca la tarea como hecha). Si la
  marcas hecha **escribiendo** que cambiar en la descripcion, el trabajo se reactiva sobre la misma rama.
- **Hilos.** Una tarea que queda abierta (pregunta o validacion pendiente) abre su **hilo**, sea cual sea la talla. Es memoria de trabajo para el agente, no
  para leerla: la peticion, el intercambio, la descripcion del PR, archivos, rama, comprobaciones y supuestos. Al validar, el hilo de la solicitud se cierra
  (queda entero) y el **hilo general** del proyecto recibe un unico resumen con los enlaces. Se ven en Projects → el proyecto.
- Sin lista `Next Actions` no hay donde crear la tarea nueva: entonces la tarea se queda en CLAUDE con la pregunta en sus notas, y se responde
  editando la nota.
- Si Google falla al eliminar, el agente lo reintenta en la siguiente vuelta y **no** rehace el trabajo.
- El agente **no pregunta lo que puede resolver**: si una pregunta tiene opcion recomendada, la toma, entrega el PR en borrador y declara el
  supuesto. Solo pregunta cuando no hay una opcion sensata y la respuesta cambia lo que se construye, o la accion no se puede deshacer.

## GitHub Projects
Projects v2 **no** admite fine-grained PAT de usuario: crea un token *classic* con el scope `project` (y `repo` si hay issues privados),
o corre `gh auth refresh -s project` y pega `gh auth token`. Connections → *GitHub Projects*. Cada issue toma como etiqueta `[proyecto][repo]`
segun el proyecto registrado que contenga su repo; si no hay uno, `[nombre-del-repo]` (y el agente intenta registrarlo desde tu GitHub).
Responde comentando en el issue; los items *draft* no tienen repo ni admiten comentarios: solo cambian de estado, y para que lleven etiqueta de
proyecto se indica `proyecto` en la fuente. Verificada en vivo contra un proyecto real (lectura de columnas e items).

## Azure DevOps
PAT con Work Items (lectura y escritura). Los estados dependen del proceso del proyecto (Basic: To Do / Doing / Done; Agile: New / Active / Closed):
se configuran en la fuente; un estado vacio no mueve el item (solo comenta). Etiqueta `repo:<alias>` en el work item elige el repo.
Verifica el `api-version` de comentarios (`7.1-preview.4`) contra tu organizacion: aun no se probo en vivo.

## Responder desde la pantalla del proyecto

`#/projects/<id>` muestra arriba lo que espera algo de ti (validar, responder, aprobar) y debajo cada solicitud en una línea; el detalle va plegado.
Cada mensaje del hilo tiene un titular de una frase (`resumen`) y, al abrirlo, el texto completo en markdown. Los titulares se calculan con reglas (sin modelo) si quien escribió el mensaje no puso el suyo.

- `GET /api/settings/projects/<id>/requests[?sync=1]` lista las solicitudes; `GET …/requests/<tid>` trae la ficha (qué cambió, avisos, supuestos, archivos, comprobaciones) y la conversación.
- `POST …/requests/<tid>/reply` con `{action: answer|approve|reject|validate|changes, text}` escribe la respuesta en la fuente (Google Tasks, tablero o Memo) y pide una corrida al agente, que la atiende en segundos. Requiere la cabecera `X-Requested-With: memo-agente` y no funciona en modo solo lectura.
- La ficha (`tipo: ficha` en el hilo) es para la pantalla: no entra en el contexto del agente.
- Al entrar a un proyecto se abre la pestaña **Activity**: `GET /api/settings/projects/<id>/events` junta lo último que pasó (petición, pregunta, respuesta, entrega, espera de validación, cierre y runs), más reciente primero; pulsar un evento salta a su ticket.
- **Crear threads desde la pantalla**: el botón *New* de Threads hace `POST /api/settings/projects/<id>/requests` con `{title, text, size}` y crea la tarea `[proyecto] #talla título` en la lista de entrada de Google Tasks (la primera fuente que sabe crearlas); el agente la toma en segundos. Cabecera `X-Requested-With` obligatoria.
- La imagen incluye `pytest` (`requirements-dev.txt`) para que el agente valide su propio repo (proyecto `memo-agente`: `env PYTHONPATH=src python -m pytest tests -q -p no:cacheprovider`).
- **Aceptar el PR desde la pantalla**: un hilo validado con el PR aún abierto sale como *Ready to merge*, y *Merge PR* (con confirmación) hace `POST …/requests/<tid>/merge`: saca el borrador, squash merge del commit revisado y borra la rama `claude/*`. Solo mergea PR del repo del proyecto, de una rama `claude/*` y hacia la rama base; si el hilo esperaba tu validación, la valida también (después del merge). El estado de cada PR se lee en vivo de GitHub (con caché de 45 s).
- **Ramas y auto-merge por rama** (por repo, en *Edit project → Branch flow*): una **cadena ordenada de ramas, las que necesites** (`dev → staging → main`, `feature → release → master`, una sola…). La primera recibe el trabajo del agente; cada una se promueve a la siguiente. **Cada rama tiene su propio *auto-merge*** (también como interruptor en la franja de ramas de la cabecera del proyecto, un clic y se guarda): lo que llega a esa rama entra sin preguntarte. En la primera, tras **validar el hilo** el agente mergea el PR (squash) y lo anota (*Merged · PR #n*); en las siguientes, tras un merge automático el agente **promueve en cascada** (merge commit, sin borrar la rama de origen: *Promoted · dev → staging*) y **se detiene en la primera rama sin auto-merge**, que queda esperando tu autorización. Un PR dirigido a una rama que no sea la de entrada nunca se mergea solo (*Needs your OK*). Si GitHub rechaza un merge o una promoción, el hilo igual se cierra y queda un aviso.
- **Promover a mano**: la franja muestra, entre cada par de ramas, cuántos commits faltan y **Promote** (con confirmación) → `POST /api/settings/projects/<id>/promote` `{repo, to}` abre el PR *origen → destino* (o reutiliza el abierto) y lo mergea con merge commit. `GET …/environments` devuelve la cadena de cada repo con su `auto_merge` y `ahead`. *Merge PR* manual acepta cualquier rama del propio repo hacia cualquiera de las ramas de la cadena; el automático solo mergea ramas `claude/*`. Formato anterior (`rama_base` + `rama_prod` + `auto_merge`) se sigue leyendo como cadena.

## GitHub Projects de ejemplo (memo-agente)
Tablero real para ver la integración completa: <https://github.com/users/TeoEchavarria/projects/5> (usuario `TeoEchavarria`, proyecto n.º 5), enlazado al repo. El campo
`Status` tiene `Backlog · Ready · In progress · Needs info · In review · Done` (se editó por GraphQL `updateProjectV2Field`). Tres épicas (VS Code, reporte de bugs, equipos)
con 13 tickets hijos como **sub-issues nativos**; son tickets de *investigar y proponer* (documento `docs/propuestas/<tema>.md` + comentario «qué se debería cambiar»), no de construir.
Solo A1 (VS Code) y C1 (equipos) están en `Ready`; el agente toma únicamente `Ready`, el resto espera en `Backlog`.

- **Conectar**: *Connections → Task sources → Add source → GitHub Projects*, owner `TeoEchavarria`, número `5`, proyecto `memo-agente`. Hace falta un token con el scope **`project`** en
  *Connections → GitHub Projects* (el token general de GitHub suele no tenerlo y la tarjeta lo dice: *Resource not accessible by personal access token*). Con `gh`: `gh auth token | pbcopy`
  y pégalo ahí.
- **Ciclo**: el agente toma el item en `Ready` → trabaja (rama `claude/…`, PR hacia la rama de entrada `dev`) → deja **un comentario en el issue** con la marca `<!-- memo-agente -->`
  y mueve la tarjeta a `In review` (o a `Needs info` si pregunta) → **tu respuesta es un comentario nuevo** después del suyo (o *Request changes* desde la interfaz, que comenta por ti)
  → en su siguiente vuelta lo lee y ajusta. Al validar el hilo y con auto-merge en `dev`, el PR entra solo; promover a `main` pide tu autorización.
- **Límites conocidos**: los items *draft* no admiten comentarios; `In review` no distingue «PR sin validar» de «PR validado» (la validación vive en el hilo/interfaz); el `assignee` y
  las etiquetas del issue todavía no se leen (alimenta los tickets C2–C4).

### Los threads usan los estados de cada fuente
Un thread muestra el **estado propio de su fuente**, no uno genérico: en **GitHub Projects**, los del campo de estado del proyecto (`Backlog`, `Ready`, `In progress`, `Needs info`, `In review`, `Done`…, leídos
del tablero y en su orden); en **Azure DevOps**, los de la configuración de la fuente (`To Do`, …); en **Google Tasks**, las etapas del flujo (New, Waiting for you…). Cambian según la conexión.
Threads lista **todo el tablero** (no solo `Ready`) con un filtro por esos estados y su conteo; lo que te necesita a ti (validar, responder, mergear) sigue destacado con su etiqueta. El agente
solo **trabaja** lo que está en el estado `listo` (`Ready`). Un item que aún no está ahí lleva el botón **Send to agent** (`POST …/requests/<id>/reply` `{action: "start"}`), que lo mueve a `Ready` en
el tablero; mover la tarjeta a mano en GitHub tiene el mismo efecto en la siguiente lectura. Lo ya hecho (`Done`) que el agente nunca conoció no se importa.

### Cuándo se actualiza lo que ves
Threads sale del **almacén local** de cada fuente (`/work/fuentes/<id>.json`), no de una lectura en vivo. El agente lo pone al día **en cada vuelta (cada 180 s) sin correr el job ni gastar tokens**: lee
Google Tasks / GitHub Projects / Azure DevOps y aplica lo que ya hiciste (validar, responder, mover a `Ready`). El job (que sí gasta) corre por su horario o con *Run now*. *Refresh* lee las fuentes en
vivo para que lo veas ya **y** le pide al agente que las guarde (un pedido `{"sync": true}` en `/ajustes/pedidos`, como mucho uno cada 10 s), así lo que ves no desaparece a los 15 s.

### Épicas y tareas (GitHub Projects)
Los sub-issues de GitHub se leen como jerarquía: Threads lista **las épicas** (y lo que no tiene épica) y **dentro de cada una sus tareas**, con su progreso (`hechos/total` según GitHub). Elegir una épica la
despliega y el panel derecho muestra la épica y las tareas que contiene; elegir una tarea muestra solo esa; sin elección, lo que te necesita o está en marcha. El filtro por estado deja las épicas que tienen tareas en
ese estado. Azure DevOps y Google Tasks no tienen jerarquía en esta versión: sus items salen planos.

### Auto-validate (solo prompts)
Interruptor **Auto-validate** del proyecto (junto a la franja de ramas): cuando el agente entrega un PR —y solo se abre PR si pasaron las comprobaciones (tests, secretos, archivos prohibidos, tamaño)— la entrega se da
por **validada sin esperarte**: en Google Tasks no nace la tarea de validar; en un tablero la tarjeta va directa a `Done`. El hilo se cierra («Auto-validated · checks passed», los avisos quedan en el hilo) y el
auto-merge por rama hace el resto: entra a la rama de entrada y promueve en cascada hasta la primera rama sin auto-merge, **nunca a producción sin tu autorización**. Apagado por defecto.

En un tablero, **mover la tarjeta a `Done` teniendo un PR entregado cuenta como validar** (lo mismo da hacerlo en GitHub que con *Looks good* en la interfaz): el agente lo reconoce al sincronizar y cierra el hilo
(y mergea si la rama tiene auto-merge). La interfaz no escribe en el almacén local (volumen de solo lectura), por eso validar solo mueve la tarjeta y pide sincronizar.

### Autopilot por épica (iterar sin tocar `Ready`)
En la cabecera de una **épica** (panel derecho de Threads) hay un interruptor **Autopilot** con su tope de gasto (por defecto US$5, editable, máx. US$100). Apagado por defecto. Encendido, el agente recorre
**las tareas que ya existen** de la épica **una a la vez y en orden de número de issue**, sin que las muevas a `Ready`: suelta la siguiente (la mueve a `Ready` en el tablero, se ve), la trabaja, y cuando termina
otra corrida encadenada (≈5 s, máximo 20 seguidas por tanda) toma la siguiente, partiendo de lo ya mergeado de la anterior. No crea issues: si ve trabajo extra necesario lo deja como un comentario
(**Suggested follow-ups**) en la épica.

Se **pausa** (y lo dice en la cabecera de la épica) cuando: una tarea pregunta (retoma esa misma al responder), una entrega espera tu validación (con **Auto-validate** encendido no espera), una tarea falla más de una vez,
o el gasto acumulado de la épica llega al tope (lo comenta una vez en la épica; subir el tope la reanuda). Se **detiene** al terminar todas. Los topes globales por corrida, hora y día siguen valiendo, y las ramas sin
auto-merge (p. ej. `main`) nunca reciben nada sin tu autorización. El estado de cada épica se deriva de sus tareas y del gasto anotado por tarea (`gasto_usd`); la configuración vive en `/ajustes/autopilot.json`
y la escribe `PUT /api/settings/projects/<id>/epics/<id>/autopilot` `{active, cap_usd}` (cabecera de confirmación; al encender pide una corrida).

## Topes de gasto del agente y solicitudes detenidas

- Los topes (tokens por hora, tokens por día, US$ por corrida) viven en `/ajustes/agente-config.json` y **son los que lee el agente**; los de Memo (Claude → Ajustes) solo gobiernan a Memo. Se ven y se cambian desde **Usage → Agent limits** y `GET/PUT /api/settings/agent/limits` (0 en tokens = sin tope). Si al guardar el agente puede volver a trabajar, se le despierta.
- Una solicitud que el agente debe trabajar y no avanza lleva `stopped`: `budget` (tope alcanzado; trae lo gastado, el tope y cuándo se libera solo) o `queued` (ya tiene tu respuesta y espera su turno). La pantalla muestra **Paused · token limit** / **Answered · queued** en lugar de la etiqueta de la fuente (p. ej. «Needs info»), y en el hilo detenido un botón para **subir el tope y continuar**.
- Tu respuesta desde la pantalla se ve en el hilo en cuanto el agente la sincroniza (marcada como pendiente), aunque aún no haya vuelto a trabajar el ticket.
- El avance de una épica cuenta como hecha toda tarea que está en `Done` en el tablero (GitHub solo cuenta las sub-issues *cerradas*), y sus tareas hechas se muestran siempre dentro de la épica con una marca ✓.
## Ambientes
Un ambiente es una rama de la cadena del proyecto (`ramas` en `PUT /projects/<id>`, máx. 6) con sus reglas, no un servidor:
`{"nombre", "ambiente": dev|pruebas|prod|otro, "auto_merge", "auto_validate", "autorizacion": ninguna|persona}`.
- **dev** (la primera): su `auto_validate` es el del proyecto. Con `auto_merge` (y checks en verde si `auto_validate`) el PR del
  agente queda marcado como fusionable solo (evento `promocion`).
- **pruebas** (entre dev y prod): antes de promoverse corre los comandos `validar` del repo; si fallan, no se promueve y el motivo queda en el evento.
- **prod** (solo la última): nunca se promueve sola; exige la autorización de una persona, sea cual sea el resto de ajustes.
- Proyectos sin `ramas` se leen igual: solo `rama_base` como dev. Cadenas antiguas sin `ambiente`: la primera es dev y la última prod;
  el `auto_validate` global pasa a la primera rama. `GET /environments` devuelve la cadena de cada proyecto.

## Proyecto compartido
Varias instancias del agente (p. ej. `mac` y `pc-auxiliar`) pueden leer el mismo tablero sin pisarse.
Montaje de la segunda máquina y escenarios de prueba: [compartido.md](compartido.md).
- **Quién soy**: variable `AGENTE_ID`; si falta, el nombre de la máquina. Se ve en la barra de la interfaz y en `GET /api/settings/me` (`agent.id`, `agent.aliases`).
- **Alias** en `equipos.json`: `"agentes": [{"id": "mac", "alias": ["teoechavarria"]}, {"id": "pc-auxiliar", "alias": ["teo-bot"]}]`.
  Sin entrada, el único alias es el propio id.
- **Es mío** si el ticket lleva la etiqueta `agente:<mi id>` o si uno de sus assignees de GitHub es alias mío. La etiqueta manda:
  `agente:pc-auxiliar` no lo toma `mac` aunque el assignee sea suyo.
- Se activa en la fuente (GitHub Projects) con `"compartido": true`. Sin asignar no se toma, salvo `"toma_sin_asignar": true`.
  Con `compartido` apagado todo sigue como antes.
- Un ticket que no es mío no se toca (ni tarjeta ni tokens): queda en el almacén con `motivo: "no_asignado"` y `de` (a quién pertenece:
  id de la otra instancia, login del assignee o `null` si no tiene).

### Reclamo (E2): un ticket, una sola instancia
El canal es el propio tablero (sin servidor aparte). Solo con `"compartido": true`.
- **Al empezar** (`iniciar()`), se relee el tablero. Si hay un reclamo **vigente** de otra instancia, no se trabaja ni se gasta
  (`ya_iniciado_por: <id>` en el almacén). Si no, se comenta `<!-- memo-agente:claim id=<AGENTE_ID> corrida=<id> ts=<utc> -->`,
  la tarjeta pasa a `In progress` y se relee: si dos reclamaron a la vez **gana el más antiguo** (hora del comentario; empate: el
  `id` menor) y la otra se retira con `claim-fin`.
- **Latido**: mientras trabaja, la instancia deja un comentario de reclamo nuevo cada 5 minutos.
- **Caduca** a los `reclamo_minutos` (15 por defecto) sin latido: el ticket en `In progress` se libera y lo retoma quien le corresponda.
- **Al terminar** (entrega, pregunta o fallo) se escribe el resultado y un `<!-- memo-agente:claim-fin ... -->` cierra el reclamo.
- Los drafts de GitHub no admiten comentarios: no se reclaman (siguen como antes).

### Límite del plan (E4): una suscripción para dos agentes
Las instancias comparten la suscripción de Claude (cupo de 5 horas y semanal). Código: `src/agente/limite_plan.py`.
- Si `claude` responde con el aviso de límite, el ejecutor llama a `marcar_limite_plan` y guarda `limite-plan.json` en `/work` con la
  hora del reinicio (si el aviso no la trae, se reintenta en 1 h). Mientras esté vigente **no se llama a Claude** y la cola se corta.
- Con `"compartido": true` se comenta `<!-- memo-agente:plan-limit hasta=<utc> id=<AGENTE_ID> -->` en la épica (el item con más
  sub-issues) o en `limite_item` (key, URL o número de issue). No se publica si ya hay una marca vigente igual o más tardía.
- La otra instancia la lee al sincronizar y aplica el mismo `limite-plan.json` (se queda la hora más tardía; las caducadas se ignoran).
- La corrida queda **omitida** y se reintenta en cada sondeo; pasada la hora, las dos retoman su cola solas.
- **Settings → Usage** muestra `Paused · plan limit` y los tokens por hora de cada instancia (`GET /plan-limit`).

## Migrar a equipo (individual → agente compartido)
Sigue `docs/propuestas/equipos-migracion.md` (opcion A: un agente por equipo en un servidor, con token de una cuenta bot).
El PR lo abre el bot, asi que el agente dice quien lo pidio: linea `Pedido por: @<owner>` arriba del cuerpo del PR y en el hilo,
trailer `Requested-by: <owner> <owner@users.noreply.github.com>` en el commit, y pide revision al `owner` (sin owner: a los lead
del equipo dueño). El autor git sigue siendo el agente.

Comandos (dentro del contenedor, `docker compose exec agente python -m agente ...`):
- `--exportar /work/migra.tar.gz [--proyectos a,b]`: empaqueta `hilos/`, `costes.jsonl`, `jobs-estado.json` y `proyectos*.json`.
  Nunca incluye `.env`, la sesion de Claude ni tokens. Con `--proyectos` solo exporta esos hilos (los personales, solo si los pides).
- `--importar /work/migra.tar.gz --origen <login> [--dry-run]`: hilos nuevos se copian; los que ya existen se intercalan por `t`
  sin duplicar lineas, y cada linea importada gana `"origen": "<login>"`. `costes.jsonl` suma las lineas que faltan.
  `jobs-estado.json` y `proyectos*.json` quedan en `/work/importados/<login>/` para revisarlos a mano (no pisan los del servidor).
  Correrlo dos veces no duplica nada. `--dry-run` solo imprime el informe.
- `--revertir <login> [--dry-run]`: restaura los archivos que la importacion modifico (respaldo en `importados/<login>/respaldo/`)
  y quita los que creo. El tar exportado y el agente local de la persona no se tocan.

| Fase | Que se hace | Criterio de salida | Como volver atras |
|---|---|---|---|
| 0. Preparar | Mergear C1–C7 sin `equipos.json`: todo igual que hoy | Tests verdes; sin `equipos.json` el agente se comporta igual | Nada que revertir |
| 1. Servidor en sombra | Levantar el servidor con `AGENTE_MODO=sombra` y el token bot: resuelve owner y equipo de cada tarea y lo registra en el log, sin trabajar ni comentar | Una semana sin errores de sincronizacion; los owner y equipos del log coinciden con lo esperado | `docker compose down` en el servidor |
| 2. Migrar personas una a una | `--exportar` en su maquina → copiar el tar → `--importar --origen <login>` en el servidor (primero con `--dry-run`); su agente local pasa a `AGENTE_MODO=personal` o se apaga | Sus hilos aparecen en el servidor con el mismo `id`; un ticket nuevo suyo sale como PR del bot con `Pedido por: @<login>` | `--revertir <login>` en el servidor y su agente local vuelve a `AGENTE_MODO=equipo` |
| 3. Equipo completo | `AGENTE_MODO=equipo` en el servidor, login (C5) y presupuesto por equipo (C6); revocar los `GITHUB_TOKEN` personales de los repos del equipo | Ningun PR del equipo abierto con token personal en 2 semanas; consumo dentro del presupuesto | Apagar el servidor y encender los agentes locales (sus datos siguen ahi) |
| 4. Limpieza | Retirar la ruta individual para proyectos con equipos (agentes locales en `personal` o apagados) | README y `ejemplo.env` con la variante servidor | Igual que la fase 3 |

## Done no es Closed, feedback y tickets desde la interfaz (GitHub Projects)
- **Done ≠ Closed.** `Done` en el tablero solo dice que el agente terminó; un ticket está **completo** cuando su **issue está cerrado**. La interfaz distingue **«Done · awaiting close»** (ámbar, borde punteado) de **«Closed»** (verde); las barras de avance de una épica tienen dos segmentos
  (cerrado sólido, hecho-sin-cerrar claro: `0/15 +15`) y la cuenta principal es la de cerrados. *Close ticket* cierra el issue (`state_reason: completed`) y *Reopen* lo reabre; un cierre hecho en GitHub se ve igual.
- **Chat de feedback en cualquier ticket** (Done, Closed, en curso…): escribes lo que esperas que cambie, adjuntas capturas/PDF/texto (botón, arrastrar o **pegar**; ≤5 archivos de ≤5 MB: png, jpg, gif, webp, pdf, txt, md, log, json) y *Send feedback*.
  1. Los adjuntos se suben a la rama **`memo-adjuntos`** del repo (`.memo-agente/adjuntos/<issue>/…`, nunca a la rama de entrada) y el comentario los enlaza. **Quien vea el repo los ve**: la interfaz avisa y pide confirmar la subida.
  2. Se comenta en el issue, se **reabre si estaba cerrado** y la tarjeta vuelve a `Ready`.
  3. El agente lo ingiere como una **iteración nueva** (`feedback_n`): trabaja **sobre la misma rama** si el PR sigue abierto, o en `claude/<id>-v<n>` (PR de seguimiento «follow-up») si ya se fusionó; descarga los adjuntos a `espacio/<ticket>/adjuntos/` y los abre con `Read`.
- **Crear / editar / eliminar** (solo GitHub Projects; Google Tasks conserva su *New*): *New* pide repo, épica padre y estado inicial (**Backlog** o **Ready = al agente ya**) y crea el issue, lo añade al tablero y lo cuelga de la épica.
  El lápiz edita título, descripción (se lee **completa** del issue, nunca recortada) y talla, conservando el prefijo `[proyecto]`. La papelera **borra el issue para siempre** (hace falta ser admin del repo): se confirma escribiendo su número (`#43`) y desaparece al instante de la
  pantalla (`/ajustes/eliminados.json`); el agente purga su almacén e hilo en la siguiente sincronización.


## Merge conflicts: se resuelven en el mismo PR

En cada sincronizacion del agente (`conflictos.vigilar`), los tickets entregados cuyo PR sigue abierto se comprueban en GitHub (`mergeable_state == dirty`).
Si hay conflicto, el ticket vuelve a la cola como una **iteracion en la misma rama y el mismo PR** (la tarjeta pasa a Ready, se comenta en el issue y el bucle pide una corrida; respeta los topes):

1. Se trae la rama base del PR a su rama (`git merge origin/<base>`; la base nunca se toca).
2. Si git lo une solo, no se gasta nada; si quedan archivos en conflicto, un agente resolutor los arregla conservando la intencion de ambos lados.
3. Se validan las comprobaciones del repo y se empuja a la rama `claude/*` del PR. El PR es el mismo: no se abre otro.

Limites: solo ramas `claude/*`; maximo 3 intentos por ticket (luego se avisa una vez y se deja de gastar; un PR limpio 10 minutos los restablece); un ticket cerrado no se vigila.
Si no se puede resolver, el ticket pasa a «Needs info» diciendo que archivos chocan; la rama queda intacta. En la interfaz el boton Merge muestra «Resolving merge conflicts…» (con animacion) mientras tanto.
