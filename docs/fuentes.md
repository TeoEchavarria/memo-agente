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
- Si hace falta otra informacion o **una validacion**, la tarea de CLAUDE tambien se elimina y se crea una **tarea nueva** en `Next Actions` que dice
  exactamente que se pide: `Responder a Claude: <titulo>` (con la pregunta concreta) o `Validar (Claude): <titulo>` (escribe `SI` o `NO`).
- Tu respuesta: escribe bajo `--- Tu respuesta ---` y marca esa tarea como hecha. El agente retoma el trabajo con tu respuesta en el hilo.
  Una validacion que no se entiende **nunca** aprueba: se vuelve a preguntar.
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
