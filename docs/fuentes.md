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
