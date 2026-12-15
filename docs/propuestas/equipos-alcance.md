# Propuesta C3 · Equipos: alcance en la interfaz (My work · equipo · All teams)

> Solo propuesta, no hay código. Depende de C1 (`equipos.json`, `proyecto.equipos`) y C2 (`owner` en cada tarea).
> Fuera de alcance: vista del líder técnico (C4) y autenticación/permisos (C5).

## Resumen

- Un **selector de ámbito** en la barra superior (`ui/index.html`, `header.top`), junto a `.who`. Es global: aplica a
  *Projects*, a la página de un proyecto (hilos) y a *Recent activity*.
- Opciones, en este orden: **My work** · una entrada por cada equipo de la persona · **All teams**.
- El ámbito vive en la URL (`#/projects?scope=movil`) y se recuerda en `localStorage` (`memo.scope`). Por defecto: **My work**.
- El filtrado lo hace la **API** con `?scope=` (no solo el navegador), para que C4 y el celular reusen la misma regla.
- **¿Quién soy?** Hasta que exista C5, la persona actual es `yo` en `/ajustes/equipos.json` (login; por defecto el `owner`
  de la fuente, hoy Teo). Se muestra en `.who` en vez de "local workspace".

## Qué entra en cada ámbito

| Ámbito | Proyectos | Tareas (Activity) | Runs | Hilos |
|---|---|---|---|---|
| `mine` (My work) | los de mis equipos + los personales | `owner == yo`, **o** sin dueño en un proyecto donde soy `lead` (C2: "sin asignado → leads") | los que tocaron alguno de esos proyectos | los de esos proyectos |
| `<equipo>` | los que tienen ese equipo en `equipos` | todas las de esos proyectos, de cualquier dueño | ídem | ídem |
| `all` (All teams) | todos (como hoy) | todas (como hoy) | todos | todos |

- Un proyecto con **dos equipos** (`fime`: plataforma + movil) aparece en ambos ámbitos de equipo; no se duplica en `all`.
- Tareas **sin proyecto** o con proyecto desconocido: solo en `all` (y en `mine` si su `owner` soy yo).
- Si `equipos.json` no existe o no tiene equipos: el selector se oculta y todo se ve como hoy (`all`).
- `viewer` ve el ámbito de su equipo igual que un `dev`; qué puede **editar** lo decide C5.

## Caso: una persona con 2 equipos

Con los datos de C1, `yo = "ana-dev"` (dev en *Plataforma*, lead en *App móvil*). Al abrir la interfaz:

```
┌ memo-agente workspace ─────────── [ Search… ] ─── Scope: [ My work ▾ ]  Ana ●┐
│                                                     ├ My work      ✓          │
│                                                     ├ Plataforma   (dev)      │
│                                                     ├ App móvil    (lead)     │
│                                                     └ All teams               │
└──────────────────────────────────────────────────────────────────────────────┘
```

Ve **My work**: proyectos `memo-agente` y `fime` (de sus equipos) y `memo` (personal); en Activity, las tareas asignadas a ella
y las de `fime` sin asignado (porque es lead de *App móvil*). No ve las tareas de Teo en `memo-agente` hasta que cambie a
*Plataforma* o *All teams*.

## Mockups

### Projects (`#/projects?scope=mine`)

```
Agent / Projects                                           Scope: My work ▾
Projects
 Showing 3 of 4 projects · My work (Plataforma, App móvil, personal)
┌────────────┬──────────────┬───────────────────────┬──────┬─────┬ … ┐
│ Id         │ Teams        │ Repositories          │ Base │ Size│   │
├────────────┼──────────────┼───────────────────────┼──────┼─────┼ … ┤
│ memo-agente│ Plataforma   │ memo-agente → Teo/…   │ dev  │ M   │   │
│ fime       │ Plat · Móvil │ fime → Teo/fime       │ main │ S   │   │
│ memo       │ Personal     │ memo → Teo/memo       │ main │ S   │   │
└────────────┴──────────────┴───────────────────────┴──────┴─────┴ … ┘
Recent activity  (mismo ámbito, ver abajo)
```

Cambios: columna nueva **Teams** (chips; "Personal" si `equipos` está vacío) y una línea "Showing N of M" que enlaza a *All teams*.

### Proyecto → hilos (`#/projects/fime`)

```
Projects / fime                                   Scope: App móvil ▾
fime   [Plataforma] [App móvil]   · size S · up to 2 agent(s)
┌ Thread ──────────────┬ Owner ┬ Msgs ┬ State ┐  ┌ mensajes del hilo ─────────┐
│ Universal            │  –    │  12  │       │  │ …                          │
│ gh-PVTI_…a1          │ Ana   │   4  │ Open  │  │                            │
│ gh-PVTI_…b7          │ Luis  │   2  │ Closed│  │                            │
└──────────────────────┴───────┴──────┴───────┘  └────────────────────────────┘
[ ] Only my threads
```

- La página de un proyecto **no** se filtra por ámbito de equipo (ya es un proyecto concreto). Si el proyecto queda fuera
  del ámbito actual, se ve igual con un aviso: *"Not in My work · switch to All teams"*.
- En `mine`, la casilla **Only my threads** viene marcada (hilos cuyo `owner` soy yo; el Universal siempre se ve).
- Columna **Owner** nueva (de C2, guardado en la cabecera del hilo).

### Recent activity (en Projects y en cada proyecto)

```
[↻ Refresh]  Google Tasks: read just now · GitHub Projects: as last stored.   Scope: My work
┌ Task ───────────────────────┬ Owner ┬ Source ┬ Project ┬ Size ┬ State        ┬ … ┐
│ C3 · Equipos · alcance…     │ Ana   │ gh     │ fime    │ M    │ New          │   │
│ Arreglar login (sin asignar)│ — lead│ gh     │ fime    │ S    │ Waiting      │   │
└─────────────────────────────┴───────┴────────┴─────────┴──────┴──────────────┴ … ┘
Recent runs (solo los que tocaron proyectos del ámbito)
```

Columna **Owner** nueva (`owner_name`; "— lead" cuando `owner_source == "lead"`). El vacío dice *"Nothing in My work ·
see All teams"*.

## API: endpoints y filtros

| Endpoint | Cambio |
|---|---|
| `GET /api/me` (**nuevo**) | `{ "login": "ana-dev", "name": "Ana", "scopes": [ {"id":"mine","label":"My work"}, {"id":"plataforma","label":"Plataforma","role":"dev"}, {"id":"movil","label":"App móvil","role":"lead"}, {"id":"all","label":"All teams"} ] }`. Sin `equipos.json`: `scopes = [all]`. |
| `GET /api/projects?scope=` | Filtra `projects`; cada proyecto suma `teams: [{id, name}]`. Devuelve `scope` y `total` (sin filtrar). |
| `GET /api/projects/activity?scope=&sync=` | Filtra `tasks` y `runs` con la tabla de arriba. Cada tarea ya trae `owner`, `owner_name`, `owner_source` (C2). |
| `GET /api/projects/{id}/threads?mine=1` | Filtra por `owner == yo`; cada hilo suma `owner`. Sin `scope` (es un solo proyecto). |

- `scope` ausente = `all` (compatibilidad: la app Android y la web de Memo siguen igual).
- `scope` desconocido → 400 *"Unknown scope"*; equipo al que no pertenezco → se permite (sin permisos hasta C5), pero el
  selector no lo ofrece.
- La regla vive en una función pura `equipos.en_ambito(scope, yo, proyecto, tarea, equipos) -> bool`, usada por las tres rutas.

## Qué se debería cambiar (en orden)

1. **`src/agente/equipos.py`** (de C1/C2): `yo(equipos, owner_fuente)`, `ambitos(yo, equipos)` y `en_ambito(...)`. Puras, sin red.
2. **`src/agente/ajustes.py`**:
   - ruta nueva `GET /me`;
   - `/projects`: leer `scope` con `parse_qs` y filtrar `lista_proyectos()`; añadir `teams`;
   - `actividad(..., scope)`: filtrar `tasks` y `runs` antes de devolver;
   - `/projects/{id}/threads`: `mine=1` y `owner` por hilo.
3. **`src/agente/hilos.py`**: guardar `owner` en la cabecera del hilo al crearlo y devolverlo en `listar()`.
4. **`ui/core.js`**: estado global `SCOPE` (URL → `localStorage` → `mine`), `S.get` añade `scope` a `/projects*`, y cargar `/me` al inicio.
5. **`ui/index.html`** + **`ui/app.js`**: el `<select>` de ámbito en `header.top`, nombre real en `.who`; al cambiar, volver a
   pintar la página actual. Ocultarlo si `scopes` solo trae `all`.
6. **`ui/projects.js`**: columna *Teams* y "Showing N of M" en `pageProjects()`; *Owner* y "Only my threads" en `pageProject()`;
   columna *Owner*, vacío según ámbito y `?scope=` en `activityPanel()` (quitar el filtro por proyecto en el cliente solo si la API lo cubre).
7. **`ui/styles.css`**: estilo del selector (reusar `.chip`/`.btn`) y que quepa en móvil.
8. **Tests**: `tests/test_equipos.py` (cada fila de la tabla de ámbitos, persona en 2 equipos, proyecto en 2 equipos,
   sin `equipos.json`) y un test de `actividad()` con `scope=mine|movil|all`.

## Riesgos

- **"Yo" sin autenticación**: `yo` es un ajuste local; quien cambie el JSON "es" otra persona. Aceptable hasta C5; no usarlo para permisos.
- **Tareas que desaparecen**: por defecto `mine` esconde trabajo ajeno; un ticket sin dueño en un proyecto donde no soy lead
  no aparece en My work. Mitigación: "Showing N of M" y enlace a *All teams* siempre visibles.
- **Datos viejos**: tareas e hilos creados antes de C2 no tienen `owner`; solo salen en ámbitos de equipo y `all`.
- **Coste de `actividad()`**: filtrar en servidor no ahorra lectura de fuentes (se leen todas igual); solo reduce lo que se envía.
- **Clientes externos** (Android, web de Memo): no mandan `scope` → ven `all`, como hoy.
