# Flows: el mapa del programa

Pestaña **Flows** de cada proyecto. Es la lógica interna del código traducida a un diagrama corto, para que una persona vea qué parte de la cadena cambió, cuál falla y cuál está mal pensada.

- **No es la lista de tickets.** Un ticket es un evento externo que arregla o mejora una parte del mapa.
- **Es simple a propósito**: hasta 7 pasos. Solo se desmenuza el paso que pidas (*Break down*, hasta 8 pasos dentro).
- **Se actualiza solo**, una vez al final de cada iteración. No agrega archivos a tus repos.

## Qué se puede hacer
| Quiero… | Dónde |
|---|---|
| Ver qué tocó el último cambio | Se resalta solo. A un lado: ticket, PR, pasos tocados, lo que sigue en la cadena y los archivos fuera del mapa |
| Ver qué tocó otro ticket | El selector *Iteration*, o la línea «Touched: …» del ticket en Threads |
| Ver qué tocó un PR de antes de tener mapa | *Iteration* → *Already merged*: los últimos 40 cambios de la rama de entrada, leídos de git sin gastar tokens |
| Entender un paso | Clic en el paso: qué hace y enlace a su archivo y función en GitHub |
| Ver un paso por dentro | *Break down*. Se abre en su sitio; el resto sigue igual |
| Decir que un paso falla | *Something is wrong here*: crea un ticket que ya dice en qué archivo y función está |
| Decir que el orden debería ser otro | *Edit flow* → cambia el dibujo → *Continue* → **The code should work this way** (ticket con el antes y el después) |
| Corregir un dibujo equivocado | *Edit flow* → *Continue* → **Only the drawing is wrong** (al instante y sin tokens). Se puede deshacer |

## Programas muy grandes: por áreas
Un programa que no cabe en 7 pasos se abre por **áreas**, y nunca se dibujan todos los pasos juntos.

1. **All areas**: una tarjeta por área. La tira de cuadritos son sus pasos: amarillo, tocado; rojo, falló; verde, pendiente en un PR; solo el borde, quizás desactualizado. En amarillo se ve por qué áreas pasó el último cambio; al apuntar un área salen todas sus conexiones.
2. **Dentro de un área**: solo su flujo. *Comes from* y *Goes to* son las salidas a las demás; las que tocó el mismo cambio van marcadas.
3. **Find a step or file** busca en todo el programa, también dentro de los pasos desmenuzados, y te lleva.

En los datos son `areas` más un `area` en cada paso general, y el tope de pasos pasa a ser por área (hasta 24 áreas). **El agente todavía no reparte un programa en áreas**: hoy solo las trae el proyecto de ejemplo `mega-store`, y *Redraw* lo vuelve a dejar en un solo nivel. Para cargarlo: `docker compose --profile ui run --rm --no-deps agente python -m agente.demo_grande` (16 áreas, 121 pasos, 14 personas; no gasta tokens).

## Qué significa cada marca
- **Amarillo**: lo tocó la iteración elegida. **Punteado amarillo**: lo que sigue justo después.
- **Rojo**: las comprobaciones fallaron mientras se cambiaba ese paso.
- **Verde a trazos**: lo trae un PR abierto; todavía no está en el programa. Al fusionarse pasa al mapa; si el PR se cierra, se descarta.
- **May be outdated** (en el lienzo, «Outdated?»): ese código cambió por fuera del agente. Se quita al actualizarlo una iteración, con *Redraw* o con *Break down again*.

## Cómo funciona
1. **Qué pasos tocó un cambio lo decide git**, no el modelo: se cruza el diff con las anclas de cada paso (repo, archivo y función). Lo que no pertenece a ningún paso sale como «Changes outside the map».
2. Una llamada a `claude -p` de solo lectura devuelve **operaciones** (agregar, cambiar, quitar o conectar un paso), no un mapa nuevo. Lo que no cambia conserva su lugar. Si solo cambiaron pruebas o documentos, no se llama.
3. Las anclas a archivos que no existen se descartan.
4. Las correcciones de las personas se guardan aparte y se aplican encima: el agente no puede deshacerlas.

| Archivo | Quién lo escribe | Qué tiene |
|---|---|---|
| `/work/mapas/<proyecto>.json` | el agente | mapa, iteraciones, commits comparados |
| `/ajustes/mapas/<proyecto>.json` | la interfaz | correcciones de personas |

**Costo**: hasta 0,60 USD el primer mapa o un *Redraw* y hasta 0,30 USD cada actualización. Cuenta en el gasto normal y respeta los topes. Sin presupuesto, se marcan los pasos tocados y se avisa que el mapa no se actualizó. Un fallo aquí nunca bloquea la entrega.

**Encargados** (con equipos): cada paso puede tener una persona del equipo del proyecto (*In charge* en el panel). Se ve en la tarjeta, se filtra desde la barra del mapa y sale en *Team*. Los pasos internos heredan la del paso general. Se guarda junto a las correcciones, así que redibujar no la borra. No cambia a quién se asignan los tickets.

**Permisos** (modo equipo): ver, `viewer`; dibujar, desmenuzar, corregir y pedir cambios, `dev`.

## Límites
- El mapa lo redacta un modelo y puede simplificar de más. Lo comprobable (qué tocó cada cambio y qué quedó fuera) sale de git.
- Un PR hecho a mano queda en el historial («By hand») pero no actualiza el mapa: marca sus pasos como «May be outdated».
- El historial se cruza con el mapa actual: un PR viejo sobre código que ya no existe sale como «Changes outside the map».

## Pruebas
`tests/test_mapa.py` (operaciones, anclas, PR abierto, fusionado y cerrado, correcciones, permisos) · `node scripts/flows_jsdom.js` (pestaña, con jsdom) · `make smoke` (cabecera y rutas) · `make demo` carga el proyecto de ejemplo `price-watch`.
