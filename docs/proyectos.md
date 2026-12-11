# Proyectos, repos, tallas, hilos y varios agentes

Una tarea puede apuntar a un proyecto de GitHub: `[proyecto] #m Cambiar el footer`. Un proyecto agrupa **uno o varios repos** (por ejemplo
`fime` y `fime-backend`): los primeros corchetes son el proyecto y unos **segundos corchetes** eligen el repo por su alias, por el nombre
del repo o por `owner/name`: `[fime][backend] #m Nuevo endpoint`. Sin segundos corchetes se usa el repo por defecto (el primero) y el sondeo
puede proponer otro. Los proyectos se dan de alta en **Projects**; un `[nombre]` que no existe se busca en tu GitHub (`nombre` y `nombre-*`)
y se registra solo. Sin etiqueta, la tarea sigue el flujo de siempre. Las tareas llegan de las [fuentes](fuentes.md).

## Tallas: cuanto proceso recibe una tarea

| Talla | Que hace | Agentes | Hilo | Tope |
|---|---|---|---|---|
| `#xs` | un agente directo, sin valorar | 1 | no | $0.50 |
| `#s` | valoracion barata y un agente | 1 | no | $1.00 |
| `#m` | valora, pregunta si hace falta, ejecuta y valida | hasta 2 | si | $3.00 |
| `#l` | igual, con paralelismo hasta `max_agentes` | hasta 4 | si | $8.00 |

Prioridad: talla en la tarea > talla del proyecto > `xs`. Nunca baja del `talla_minima` del proyecto. El valorador solo puede
**subirla**, y si la validacion falla, el flujo sube una talla y reintenta una vez con el motivo. Se edita en `config/tallas.yml`.

## El flujo

0. **Sondear** (siempre, sin tokens): se trae el repo y se lee su estructura, el README y los archivos que coinciden con la peticion.
   Un agente con la skill `repo-recon` explora por su cuenta: **nunca** pregunta donde esta el codigo si el repo ya esta nombrado.
1. **Valorar** (S, M y L): un agente con herramientas de **solo lectura** sobre el repo decide `preguntar`, `simple` o `paralelo` y propone un plan.
   Con varios repos elige cuales se tocan. **Prefiere actuar**: un PR en borrador es reversible, asi que una pregunta con opcion recomendada no se
   hace (se toma la opcion y se declara el supuesto); solo se pregunta lo que de verdad no tiene respuesta.
   Si pregunta, la tarea pasa a *espera de usuario*; tu respuesta la reanuda con la conversacion en el hilo.
2. **Ejecutar**: un agente en un worktree propio por repo, en la rama `claude/<tarea>`.
3. **Validar (determinista)**: archivos prohibidos (`.env`, llaves, workflows de CI), secretos en las lineas agregadas, tamano del
   diff y los comandos que declares **en cada repo** (`validar`). El agente no puede saltarse esto.
4. **Entregar**: push a `claude/*` y un PR en **borrador por repo**, enlazados entre si. No se mergea ni se despliega nada solo.
5. **Cerrar**: un resumen al hilo universal y, si el proyecto tiene memoria, el agente de memoria la guarda.

El texto de la tarea es dato no confiable: se pasa al agente como contexto, nunca como comando, y cada proyecto usa su propio token.

## Hilos (estilo git-flow)

- **Universal** (como `main`): historial del proyecto. Es de solo lectura mientras se trabaja; solo se escribe al cerrar una
  solicitud con exito, con **un resumen** (squash) y enlaces al PR.
- **Por solicitud** (como `feature/x`): preguntas, respuestas, plan, mensajes entre agentes y hitos. Queda entero y marcado como cerrado.
- Cada agente recibe un contexto corto: los ultimos cierres del universal y la cola de su propio hilo (con tope de caracteres),
  no el historial completo. Un cierre fallido no escribe en el universal.

Se ven en **Projects → el proyecto**.

## Varios agentes

El plan declara, por subtarea, los archivos que tocara. El planificador agrupa en niveles las que **no chocan** (mismo archivo, o un
directorio que contiene al otro): corren a la vez, cada una en su worktree y su rama, hasta `max_agentes`. Las que chocan van en
niveles siguientes, ya sobre lo integrado y leyendo en el hilo lo que dijeron los agentes anteriores (`mensajes`). Tras cada nivel se
fusionan las ramas; si un merge choca, un agente resolutor lo arregla o se aborta y se te pregunta. Hay candados con vencimiento
como cinturon extra. El techo practico es de unos 3-4 agentes.

## Memoria con Engram

Con `memoria: true`, cada proyecto tiene su base de [Engram](https://github.com/Gentleman-Programming/engram) en `/work/engram/<proyecto>`
(el binario viene en la imagen). Los agentes **solo leen** (`mem_search`, `mem_context`, ...; ni una tarea aprobada abre el servidor
completo) y un agente de memoria escribe al cerrar la solicitud. Sin el binario, el flujo sigue sin memoria.

## Lo que falta

Despliegue a un ambiente, revisor agentico independiente y compuerta de produccion (fase 5); paralelismo de las tasks de un job en
el runner. Los nombres de los ambientes ya se guardan por proyecto pero todavia no se usan.
