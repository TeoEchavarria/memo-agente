# Propuesta C4 · Equipos: vista del líder técnico

> Solo propuesta, no hay código. Depende de C1 (`equipos.json`, `proyecto.equipos`), C2 (`owner` en cada tarea) y
> C3 (`equipos.en_ambito`, `?scope=`). Fuera de alcance: permisos y login (C5).

## Objetivo y criterio de hecho

Una pantalla **Team** (`#/team?scope=<equipo>`) con **una columna por persona**. Con 5 personas, quien está bloqueado se
ve en segundos: la columna se pinta en **rojo** si tiene algo en `Needs info` y en **ámbar** si tiene PR esperando
revisión hace más de 2 días. El orden de columnas es «más bloqueado primero», no alfabético.

## Maqueta (equipo *Plataforma*, 5 personas)

```
Agent / Team                                   Team: [ Plataforma ▾ ]  Period: [ 7 days ▾ ]  ↻ Refresh
 5 people · 14 open · 3 blocked · 4 PRs in review · $6.80 agent cost (7 d)
┌ ■ Ana (dev) ───────┬ ■ Luis (dev) ──────┬ ▲ Teo (lead) ──────┬ Marta (dev) ───────┬ Pablo (viewer) ────┐
│ ⛔ 2 Needs info     │ ⛔ 1 Needs info     │ ⏳ 2 PR in review   │ 3 open             │ 1 open             │
│ load ████░ 4       │ load ███░░ 3       │ load ███░░ 3       │ load ███░░ 3       │ load █░░░░ 1       │
│ $2.10 · 9 runs     │ $1.40 · 5 runs     │ $2.30 · 8 runs     │ $0.80 · 3 runs     │ $0.20 · 1 run      │
├────────────────────┼────────────────────┼────────────────────┼────────────────────┼────────────────────┤
│ NEEDS INFO         │ NEEDS INFO         │ IN REVIEW          │ IN PROGRESS        │ READY              │
│ · C4 vista líder 3d│ · Login SSO     1d │ · #22 alcance   4d!│ · Export CSV       │ · Docs API         │
│ · Fix webhook   1d │ IN PROGRESS        │ · #21 identidad 1d │ · Cache tablas     │                    │
│ IN PROGRESS        │ · Tests tablero    │ READY              │ READY              │                    │
│ · Sync Azure       │ READY              │ · C5 permisos      │ · Logs jobs        │                    │
│ READY              │ · Migrar Mongo     │                    │                    │                    │
│ · Índices          │                    │                    │                    │                    │
└────────────────────┴────────────────────┴────────────────────┴────────────────────┴────────────────────┘
 Unassigned (→ lead Teo): 2   · Arreglar login · Revisar README
```

- **Cabecera de columna**: nombre y rol; ⛔ nº en `Needs info` (rojo), ⏳ nº de PR en revisión (ámbar si alguno > 2 días,
  marcado con `!`); barra de **carga** = tareas abiertas (no `Done`) de esa persona; **coste** de agente del periodo y nº de corridas.
- **Cuerpo**: tarjetas agrupadas por estado del tablero en este orden: `Needs info` → `In review` → `In progress` → `Ready`.
  Cada tarjeta: título corto, edad en el estado actual y enlace (ticket o PR). `Done` no se muestra (solo cuenta en el coste).
- **Sin asignar**: fila al pie, atribuida al lead del equipo (regla de C2), para que no se pierda.
- **Filtros**: equipo (el mismo selector de C3, aquí sin «My work»; `All teams` junta a todas las personas sin duplicar),
  periodo del coste (1 / 7 / 30 días) y casilla «Only blocked» que oculta columnas sin ⛔ ni ⏳.
- En móvil: las columnas pasan a filas plegables, ordenadas igual (bloqueados arriba).

## Datos que necesita y de dónde salen

| Dato | Fuente | Hoy | Falta |
|---|---|---|---|
| Personas, rol, equipos | `/ajustes/equipos.json` (C1) | propuesto | — |
| Proyectos de un equipo | `proyectos.json` → `equipos` (C1) | propuesto | — |
| Dueño de cada tarea | `owner` en el almacén de tareas (C2) | propuesto | — |
| Estado en el tablero | `estado_tablero` que guarda `fuentes/tablero.py` en cada `sincronizar()` | sí | fecha del último cambio (`estado_desde`) para la «edad» |
| `Needs info` | `estado_tablero == estados["pregunta"]` (por defecto *Needs info*) o `estado in (espera_usuario, necesita_ok)` | sí | — |
| PR en revisión | `estado_tablero == estados["revision"]` + URL del PR que devuelve `entrega.entregar()` | el PR solo queda en eventos/hilo | guardar `pr` en la tarea al entregar |
| Coste por persona | `usd` que devuelven `corrida._trabajar()` / `flujo.correr()` por tarea | solo se suma por corrida (`fuentes/local.py`) | guardar `usd` y `fecha` por tarea en un historial |
| Google Tasks | `fuentes/google_tasks.py` | sí | sin `owner` ni estado de tablero: se atribuye a `yo` y se clasifica por `estado` local |

## Cómo se agrega

Una función pura `equipos.vista_lider(tareas, costes, equipos, proyectos, scope, desde) -> dict`:

1. Filtra tareas con `en_ambito(scope, …)` (C3).
2. Agrupa por `owner` (sin dueño → lead, con `owner_source = "lead"`). Personas del equipo sin tareas salen igual (carga 0).
3. Por persona: `carga = abiertas`, `bloqueadas = Needs info`, `revision = In review` (+ edad máxima), tarjetas por estado.
4. Coste: suma `usd` del historial con `fecha >= desde` cuyo `tarea_id` pertenece a esa persona (también tareas ya cerradas).
5. Orden: `bloqueadas desc`, `revision vieja desc`, `carga desc`.

Respuesta de `GET /api/team?scope=plataforma&days=7&sync=0`:

```json
{ "scope": "plataforma", "days": 7,
  "totals": { "people": 5, "open": 14, "blocked": 3, "in_review": 4, "usd": 6.8 },
  "people": [ { "login": "ana-dev", "name": "Ana", "role": "dev", "open": 4, "blocked": 2, "in_review": 0,
                "oldest_review_days": null, "usd": 2.1, "runs": 9,
                "tasks": [ { "id": "gh-…", "title": "C4 vista líder", "state": "Needs info", "days": 3, "url": "…", "pr": null } ] } ],
  "unassigned": { "lead": "teoechavarria", "tasks": [] } }
```

`sync=1` reusa `actividad(..., sincronizar=True)`; por defecto se lee lo último guardado (no gasta llamadas a GitHub).

## Qué se debería cambiar (en orden)

1. **`src/agente/fuentes/tablero.py`**: en `sincronizar()`, cuando cambia `estado_tablero`, guardar también `estado_desde = ahora()`.
   En `resultado()`, si el cuerpo trae `pr`, guardarlo en la tarea.
2. **`src/agente/flujo.py`** y **`src/agente/corrida.py`**: al terminar cada tarea, pasar `pr` (de `entrega.entregar()`) en el
   resultado y anotar `{tarea_id, owner, proyecto, usd, fecha}` en un historial de costes.
3. **`src/agente/fuentes/local.py`**: `costes.jsonl` (una línea por tarea trabajada) con lectura por rango de fechas; recortar a 90 días.
4. **`src/agente/equipos.py`**: `vista_lider(...)` pura, reusando `en_ambito` y la regla de dueño de C2.
5. **`src/agente/ajustes.py`**: ruta `GET /team?scope=&days=&sync=` que junta `actividad()` + costes y llama a `vista_lider`.
6. **`ui/team.js`** (nuevo) + **`ui/app.js`** (ruta `#/team`, entrada en el menú) + **`ui/styles.css`** (columnas, rojo/ámbar, plegado en móvil).
7. **Tests**: `tests/test_equipos.py` con un equipo de 5 (2 bloqueados, 1 PR viejo, 1 sin asignar, 1 sin tareas): orden de
   columnas, totales y coste por periodo; test de `tablero.sincronizar()` que fija `estado_desde`.

## Riesgos

- **Coste histórico perdido**: hoy el `usd` no se guarda por tarea; la vista solo tendrá coste desde que se implemente el paso 2.
- **Estados con otro nombre**: si un tablero renombra *Needs info* / *In review*, hay que leerlos de `self.estados`, nunca en duro.
- **Edad aproximada**: `estado_desde` se fija cuando el agente sincroniza, no cuando alguien movió la tarjeta (error ≤ un sondeo).
- **Tareas sin dueño o anteriores a C2**: caen en «Unassigned → lead» y pueden inflar la columna del lead.
- **No es una herramienta de evaluación**: el coste por persona mide uso del agente, no rendimiento; conviene decirlo en la UI.
