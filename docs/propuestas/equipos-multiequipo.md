# Propuesta C6 · Equipos: varios equipos, proyectos compartidos y presupuesto

> Solo propuesta, no hay código. Depende de C1 (`equipos.json`, `proyecto.equipos`), C2 (`owner`), C3 (`en_ambito`),
> C4 (`costes.jsonl`, `vista_lider`) y C5 (`rol_en`). Fuera de alcance: facturación.

## Resumen

- **Persona en N equipos**: se suman los ámbitos; el rol se evalúa **por equipo**, nunca se mezcla (C5 ya usa el rol más alto
  entre los equipos *del recurso*).
- **Proyecto en N equipos**: el **primer** id de `proyecto.equipos` es el **equipo dueño**. Paga el gasto del agente y
  desempata. Los demás equipos lo ven y trabajan igual (C3), pero no pagan.
- **Presupuesto**: deja de ser solo global. Cada equipo tiene su tope; el global de hoy (`agente-config.json`) queda como
  techo de la máquina. Una tarea corre solo si caben **los dos**.
- **Líder con N equipos**: ve un selector con sus equipos + *Todos mis equipos*; los totales no cuentan dos veces.

## Reglas de resolución

| # | Situación | Regla |
|---|---|---|
| R1 | Persona en varios equipos | Ve la unión de proyectos de sus equipos (C3). Un proyecto compartido aparece una vez en *My work*. |
| R2 | Rol distinto en cada equipo | Permisos sobre un proyecto: el rol más alto entre los equipos del proyecto donde es miembro (C5). Nada de lo que es lead en un equipo se hereda en otro. |
| R3 | Proyecto con varios equipos | Equipo dueño = `equipos[0]`. Cambiarlo es reordenar la lista (solo `lead` del dueño actual). |
| R4 | ¿A qué equipo se carga una tarea? | Al dueño del **proyecto** de la tarea, no al equipo del `owner`. Tarea sin proyecto o proyecto personal → bolsa `personal` (solo tope global). |
| R5 | Override puntual | Etiqueta opcional `equipo:<id>` en el ticket. Vale solo si `<id>` está en `proyecto.equipos`; si no, se ignora y se anota en el log. |
| R6 | Equipo que ya no existe en `equipos.json` | Se salta; el dueño pasa a ser el siguiente de la lista. Si no queda ninguno → `personal`. |
| R7 | Tope del dueño agotado | La tarea **no** se carga a otro equipo: queda pendiente para la siguiente corrida (estado `recortada`, motivo "tope de <equipo>"). |
| R8 | Totales de un líder con N equipos | Cada tarea/coste cuenta en su equipo dueño. En *Todos mis equipos* se deduplica por `tarea_id`. |

## Presupuesto por equipo

Hoy: `fuentes/local.py` lee `agente-config.json` (`tokens_hora`, `tokens_dia`, `usd_corrida`) y suma `corridas.json`;
`corrida._tope_ok()` pregunta `permitido` entre tarea y tarea. Si la fuente es Memo, el tope lo impone su servidor.

Propuesta: en cada equipo de `equipos.json`, un bloque opcional:

```json
{ "id": "plataforma", "presupuesto": { "usd_dia": 5.0, "usd_corrida": 2.0 } }
```

- Sin `presupuesto` → el equipo solo está limitado por el global (compatibilidad total).
- Se mide en **USD** (no tokens): es lo que ya se registra por tarea con C4 (`costes.jsonl`) y lo que entiende un líder.
- Consumo del equipo = suma de `costes.jsonl` de las últimas 24 h con `equipo == id` (el campo `equipo` se añade al
  registro de C4, calculado con R4–R6 al **empezar** la tarea; no cambia aunque luego se reordene `proyecto.equipos`).
- Antes de cada tarea: `permitido_global and permitido_equipo(equipo)`. El `usd_max` de la tarea es el mínimo entre lo que
  queda de la corrida, de la talla y del `usd_corrida`/`usd_dia` restante del equipo.
- Las tareas de un equipo agotado se saltan, **no** cortan la corrida: las de otros equipos siguen.
- Fuente Memo: el servidor sigue mandando en el global; el tope por equipo se aplica en el agente (local), igual que C4.

## Qué ve un líder con N equipos

- Selector en *Team* (C4): `Todos mis equipos` (defecto) · `plataforma` · `movil`… Solo equipos donde es `lead`.
- En *Ajustes → Equipos*, una tarjeta por equipo: gastado hoy / tope (barra), y el aviso "agotado" si aplica.
- Proyecto compartido: se muestra con chip del dueño resaltado y los demás en gris; su coste suma solo al dueño.

## Caso: 2 equipos y 1 proyecto compartido

Datos de C1: `plataforma` (Teo lead, Ana dev) y `movil` (Ana lead, Luis viewer); `fime` tiene `equipos: ["plataforma", "movil"]`.
Topes: plataforma `usd_dia 5`, movil `usd_dia 2`; global `usd_corrida 2`.

| Pregunta | Respuesta |
|---|---|
| ¿Quién ve `fime`? | Teo, Ana y Luis (miembros de alguno de los dos equipos). |
| ¿Puede Ana mergear un PR de `fime` a `dev`? | Sí: es `lead` en movil, que está en `fime` (R2). |
| ¿Puede Ana promover `dev → main` en `memo-agente`? | No: ahí solo cuenta plataforma, donde es `dev` (R2). |
| Ana (owner) pide una tarea en `fime` que cuesta 0,80 USD: ¿a quién se carga? | A **plataforma** (dueño = `equipos[0]`, R3/R4), aunque Ana sea lead de movil. |
| Plataforma lleva 4,90 USD hoy y llega otra tarea de `fime` | Queda pendiente (R7); no se carga a movil. Las de `memo-agente` (también de plataforma) esperan; las de proyectos cuyo dueño es movil siguen. |
| Ana quiere que movil la pague | Pone `equipo:movil` en el ticket (R5) o un lead de plataforma reordena a `["movil", "plataforma"]` (R3). |
| Totales en *Team*, Ana con "Todos mis equipos" (es lead solo de movil) | Ve movil; `fime` aparece con sus tareas pero el coste figura en plataforma (R8). |
| Teo con "Todos mis equipos" | Ve plataforma; los 0,80 USD de `fime` cuentan una vez. |

## Qué se debería cambiar (en orden)

1. **`src/agente/equipos.py`**: `equipo_dueno(proyecto, equipos, etiquetas) -> str` (R3–R6) y
   `presupuesto(equipo_id, equipos) -> dict | None`. Puras.
2. **`src/agente/fuentes/local.py`**: guardar `equipo` en cada línea de `costes.jsonl` (C4) y
   `consumo_equipo(id, horas=24) -> float`; `config()` devuelve además `equipos: {id: {usd_hoy, tope, permitido}}`.
3. **`src/agente/corrida.py`**: en el bucle de `correr()`, resolver el equipo de cada tarea antes de `_trabajar()`;
   saltar (no cortar) si su equipo está agotado; recortar `usd_max` con lo que le queda al equipo.
4. **`src/agente/config.py`**: nada obligatorio; si se quiere, `PRESUPUESTO_EQUIPOS=0` para apagarlo.
5. **`src/agente/ajustes.py`**: validar `presupuesto` al guardar `equipos.json` (solo `lead` del equipo, C5);
   `GET /team` acepta `scope=<equipo>|all-mine` y suma por equipo dueño (R8).
6. **`ui/`**: barra de gasto por equipo en *Ajustes → Equipos* y selector de equipo en *Team*.
7. **Tests**: `tests/test_equipos.py` con la tabla del caso de arriba; un test de `correr()` con un equipo agotado y otro libre.

## Riesgos

- **Reordenar `proyecto.equipos` cambia quién paga**: mitigado al fijar `equipo` en el coste al empezar la tarea; avisar en la UI.
- **Doble tope confuso** (global vs. equipo): la UI debe decir cuál cortó ("tope de plataforma" vs. "tope global").
- **Tareas atascadas** si un equipo vive agotado: Activity debe mostrarlas como "esperando presupuesto", no como error.
- **Fuente Memo**: el servidor no conoce equipos; el tope por equipo solo existe en el agente hasta que Memo lo soporte.
- **Coste por equipo sin historial** antes de C4 paso 2: los equipos empiezan a contar desde cero.
