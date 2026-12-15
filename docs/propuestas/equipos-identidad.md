# Propuesta C2 · Equipos: identidad y ligadura persona ↔ ticket

> Solo propuesta, no hay código. Depende de C1 (`docs/propuestas/equipos-modelo.md`: `equipos.json` y `proyecto.equipos`).
> Fuera de alcance: autenticación (C5). Aquí solo se decide *quién* es el dueño de un ticket; C5 decide cómo se comprueba quién habla.

## Resumen

- **Dueño (`owner`) del ticket** = el primer `assignee` del Issue/PR en GitHub Projects, como login de GitHub en minúsculas.
  Es la misma identidad que `personas[].login` de C1, así que el mapeo es directo (sin tabla extra).
- **Equipo del ticket** = los `equipos` del proyecto que resuelve `proyectos.resolver()` con el título (`[memo-agente] …`).
- **A quién se le pregunta** (`espera_usuario`, `necesita_ok`): al dueño; el comentario del agente lo menciona (`@login`).
- **Quién valida** (SI/NO y revisión del PR): el dueño **y** los `lead` de los equipos del proyecto.
- **Sin asignado**: el ticket se trabaja igual; se pregunta a los `lead` del equipo. Si el proyecto es personal (sin equipos),
  todo sigue como hoy: dueño = el `owner` de la fuente (la cuenta del tablero). El agente **no** se asigna ni asigna a nadie.

## Reglas de resolución (en orden)

| Caso | `owner` | `owner_origen` | Se notifica a | Validan |
|---|---|---|---|---|
| Asignado y es miembro (`lead`/`dev`) de un equipo del proyecto | su login | `assignee` | el dueño | dueño + leads |
| Asignado con rol `viewer`, o persona sin equipo en ese proyecto | su login | `assignee_fuera` | dueño + leads | solo leads |
| Asignado que no está en `personas` | su login | `desconocido` | dueño + leads | solo leads |
| Varios asignados | el primero (orden de GitHub) | igual que arriba | todos los asignados | asignados miembros + leads |
| Sin asignado, proyecto con equipos | `null` | `lead` | leads de los equipos | leads |
| Sin asignado, proyecto personal o sin proyecto | `spec.owner` de la fuente | `personal` | como hoy (sin mención) | como hoy |
| Draft issue | sus `assignees` también se leen (la API los expone) | — | no admite comentarios: solo cambia de estado | — |

El dueño se **recalcula en cada sincronización**: si alguien reasigna el ticket en GitHub, el agente lo ve en la siguiente lectura.

## Consulta GraphQL (cambio en `FRAGMENTO`)

```graphql
... on Issue       { id number title body url repository { nameWithOwner }
                     assignees(first: 5) { nodes { login } } author { login }
                     comments(last: 30) { nodes { id body createdAt author { login } } } }
... on PullRequest { ...igual, con assignees(first: 5) y author... }
... on DraftIssue  { title body assignees(first: 5) { nodes { login } } }
```

`_items()` agrega `"asignados": [login.lower(), ...]` y `"autor": login` a cada item. No hace falta otro scope: `project` + lectura
del repo ya alcanzan para `assignees`.

## Almacén de tareas (`fuentes/local.py` → `Almacen`)

Cada tarea de tablero suma tres campos (opcionales; si faltan, se tratan como "sin asignado"):

```json
{ "owner": "ana-dev", "owner_origen": "assignee", "asignados": ["ana-dev"] }
```

Los validadores **no** se guardan: se calculan al vuelo con `equipos.json` para que un cambio de rol aplique enseguida.

## API de solicitudes

- `ajustes.actividad()` (`GET /api/projects/activity`): cada elemento de `tasks` suma
  `owner`, `owner_name` (de `personas[].nombre`), `owner_source` y `validators` (lista de logins).
- `FuenteTablero.pendientes()` y `_fila()`: pasan `owner` y `asignados`, para que el prompt sepa a quién se dirige
  y la UI lo muestre en la tarjeta.

## Qué se debería cambiar (en orden)

1. **`src/agente/fuentes/github_projects.py`**: `assignees(first: 5)` y `author` en `FRAGMENTO` (Issue, PullRequest, DraftIssue);
   `_items()` devuelve `asignados` y `autor`.
2. **`src/agente/equipos.py`** (de C1): función pura `dueno(asignados, proyecto, equipos, owner_fuente) -> (owner, origen, notificar, validadores)`
   con la tabla de arriba. Sin red, fácil de probar.
3. **`src/agente/fuentes/tablero.py`**: en `sincronizar()`, al crear (`almacen.poner`) y en cada lectura (`cambios`), guardar
   `owner`, `owner_origen`, `asignados`. En `resultado()`, anteponer `@login` de `notificar` al comentario de `espera_usuario`/`necesita_ok`.
   En `pendientes()` y `_fila()`, exponer `owner`.
4. **`src/agente/ajustes.py`** (`actividad()`): agregar `owner`, `owner_name`, `owner_source`, `validators` a cada tarea.
5. **`prompts/sistema.md`**: una línea: «si la tarea trae `owner`, dirige la pregunta a esa persona».
6. **Tests**: `tests/test_fuentes_tablero.py` (respuesta GraphQL falsa con 0, 1 y 2 asignados; reasignación entre dos lecturas)
   y `tests/test_equipos.py` (cada fila de la tabla).
7. **UI (`ui/`)**: mostrar el dueño en la tarjeta de la tarea (opcional en este ticket; la vista del líder es C4).

Azure DevOps (`System.AssignedTo`) y Google Tasks quedan igual: Google Tasks es personal (dueño = Teo) y Azure se haría con el
mismo campo `owner` en otro ticket.

## Riesgos

- **Validar sin autenticación**: hoy el token es de Teo, así que todos los comentarios llegan con su login; comprobar que el SI/NO
  venga de un validador solo tiene sentido con C5. Hasta entonces `validators` es informativo y **no** bloquea la aprobación.
- **Logins que cambian o no están en `equipos.json`**: caen en `desconocido` y se avisa a los leads; no se rompe la corrida.
- **Menciones**: `@login` notifica a personas reales; usar solo logins que salieron de `assignees` o de `equipos.json`, nunca texto libre.
- **Equipo sin lead resoluble** (proyecto apunta a un equipo borrado): se cae al caso `personal` con un aviso en el log.
- **Coste de la consulta**: `assignees(first: 5)` suma poco al límite de puntos de GraphQL; la página sigue en 50 items.
- **Compatibilidad**: tareas ya guardadas no traen `owner`; se rellenan en la siguiente sincronización. Sin migración.
