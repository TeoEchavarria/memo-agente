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
