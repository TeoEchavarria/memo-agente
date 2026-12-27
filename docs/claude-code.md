# memo-agente desde Claude Code

Le pides varias cosas a Claude Code y él se las pasa a memo-agente. Cada ticket se hace en **su propia sesión limpia**, así la tuya no se llena: solo recibe el resultado.

- **Lo independiente va en paralelo**, dos tickets a la vez.
- **Lo que depende de otro espera su turno**, hasta que el pull request del anterior esté fusionado.
- **Tu sesión no se queda mirando**: espera en segundo plano y despierta cuando un ticket termina, falla o pregunta.

## Instalar
En Claude Code, con memo-agente encendido (`make ui`):

```
/plugin marketplace add TeoEchavarria/memo-agente
/plugin install memo@memo-agente
```

Para probarlo sin instalar, desde una copia de este repo: `claude --plugin-dir /ruta/a/memo-agente/plugin`.

El proyecto sale del `origin` de la carpeta donde estás. Debe estar registrado en *Projects* y tener un tablero de GitHub Projects conectado.

## Usar
> usa memo: agrega filtro por fecha a la tabla, corrige el error del login y, cuando el filtro esté, expórtalo a CSV

Crea tres tickets: el filtro y el login salen a la vez; la exportación espera al filtro. `/memo:memo` sin nada más dice en qué va todo.

| Herramienta | Para qué |
|---|---|
| `memo_status` | Si el agente está vivo, qué corre, qué espera y qué te necesita |
| `memo_add` | Crea uno o varios tickets, con su orden (`after`). Al agente ya, o a Backlog |
| `memo_ticket` | Un ticket en pocas líneas: estado, PR, pregunta y pasos de Flows que tocó |
| `memo_reply` | Responde, aprueba, rechaza, pide cambios o manda uno del Backlog |
| `memo_flow` | Cómo funciona el programa, en texto corto |

**Fusionar no es una herramienta.** Lo haces tú, o el *auto-merge* de la rama si lo tienes encendido.

## El orden: `Depends on #12`
Es una línea en la descripción del ticket. También la puedes escribir en GitHub o en *New → After*.

| El anterior… | El que espera… |
|---|---|
| Terminó y su PR se fusionó | Empieza solo |
| Terminó, pero su PR sigue abierto | Espera a que lo fusiones |
| Falló, pregunta algo o su PR se cerró | Espera y dice por qué, en ámbar |

- Para otro repo del mismo proyecto: `Depends on owner/repo#12`.
- Un círculo (#1 espera a #2 y #2 a #1) se rechaza al crearlo o editarlo. Si se hace en GitHub, ninguno corre y la pantalla lo dice.
- Un ticket que ya empezó no vuelve a esperar.

## Cuántos a la vez
*Usage → Agent limits → Tickets at the same time*: 2 por defecto, de 1 a 4. Con 1 todo va en fila.

- **Comparten el «US$ per run».** Un ticket solo empieza junto a otro si su talla completa cabe: con US$2 caben dos `s`, no dos `m`. Si no cabe, espera y el run lo dice.
- **Gastan tu plan más rápido.** Tu sesión de Claude Code usa la misma suscripción.
- Dos tickets del mismo repo pueden chocar al fusionar. El agente lo resuelve en la misma rama, pero eso también gasta.
- Las tareas sin proyecto siguen de una en una, porque comparten carpeta.

## Ajustes
| Variable | Para qué |
|---|---|
| `MEMO_AGENTE_URL` | Si no está en `http://localhost:8080` |
| `MEMO_AGENTE_TOKEN` | Solo en modo equipo: el `AJUSTES_TOKEN` de su `.env`. No lo escribas en un repo |
