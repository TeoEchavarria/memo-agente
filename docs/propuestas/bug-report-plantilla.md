# B3 · Reporte de bugs: plantilla, deduplicación y etiquetado

> Propuesta, sin código. Parte de la Épica B (sigue a B1 `bug-report-flujo.md` y B2 `bug-report-endpoint.md`).
> Fuera de alcance: clasificar con modelos externos. Todo lo de aquí son reglas locales y baratas.

## Problema
Hoy `bugs.crear` (`src/agente/bugs.py`) abre el issue con la etiqueta fija `bug-report` y la plantilla de `cuerpo_issue`
(*What I found / What I expected / Screenshot / Where / Requests*). `parecidos` ya compara texto, peticiones fallidas y
pantalla, pero:
- no usa el **error** (mensaje de consola o excepción) ni el **archivo** donde ocurre, que son las señales más fuertes;
- solo **propone** parecidos a quien reporta: si ignora la sugerencia, el duplicado entra igual;
- el issue no trae **talla** ni **área**, así que alguien tiene que leerlo para poder pasarlo a `Ready`.

## 1. Plantilla del reporte
Mismas secciones de hoy más tres campos automáticos. Solo **Qué pasó** es obligatorio (B1).

```markdown
## What happened            ← obligatorio, una frase
## What I expected          ← opcional («+ detalles»)
## Steps                    ← opcional; si falta y no hay nada fallido, el agente los pide
## Screenshot
## Where
Screen `#/projects` · Chrome 131 · viewport 1440x900 · version `20cc0e1` · env `prod`
## Error                    ← nuevo: primer error de consola (mensaje + archivo:línea), recortado a 300 caracteres
## Requests (solo fallidas por defecto)
## Triage (agente)          ← nuevo: talla y área sugeridas, con la razón; editable
<!-- memo-bug {"page":"projects","fails":["POST /api/projects/:id/tickets 500"],
               "error":"typeerror cannot read properties of undefined reading id","file":"ui/projects.js"} -->
```

Título: `[proyecto] #talla Qué pasó` (formato de `_titulo_completo` en `ajustes.py`), así el agente lo enruta igual que
cualquier ticket. La firma HTML `memo-bug` gana dos claves: `error` (normalizado) y `file`.

## 2. Regla de deduplicación
Normalización (reutiliza lo que ya existe):
- **Título/texto**: `tokens` + `vector` + IDF (como hoy).
- **Petición**: `firma_peticion` → `MÉTODO /ruta/:id ESTADO` (ids fuera con `ruta_normal`).
- **Error** (nuevo): minúsculas, sin acentos, sin números, ids, comillas ni rutas absolutas;
  `TypeError: Cannot read properties of undefined (reading 'id')` → `typeerror cannot read properties of undefined reading id`.
- **Archivo** (nuevo): ruta relativa del primer marco de pila sin línea ni columna ni `?v=…`
  (`https://memo.app/ui/projects.js?v=3:120:14` → `ui/projects.js`).

Puntaje (cambia los pesos de `parecidos`):

| Señal | Peso |
|---|---|
| Texto (coseno IDF de título + qué pasó) | 0,4 |
| Mismo error normalizado | 0,25 |
| Peticiones fallidas en común (Jaccard) | 0,2 |
| Mismo archivo | 0,1 |
| Misma pantalla | 0,05 |

Atajos (bastan solos, sin importar el texto):
- mismo **error** y mismo **archivo** → puntaje ≥ 0,9;
- misma **petición fallida** y misma **pantalla** → ≥ 0,5 + 0,5·Jaccard (ya existe en `parecidos`).

Decisión:
- **≥ 0,8 → duplicado**: no se abre issue nuevo; se suma como comentario + 👍 (`sumarse`) y se responde con el enlace.
  Desde la interfaz se muestra «¿Es #N?» con `Enter` = sumarse (B1); por el endpoint de fuentes (B2) se hace solo.
- **0,3–0,8 → posible duplicado**: se crea, con la etiqueta `possible-duplicate` y un enlace a los candidatos.
- **< 0,3** (`UMBRAL`): issue nuevo normal.

Solo se compara contra issues **abiertos** con la etiqueta `bug-report` (lo que ya trae `abiertos`). Un issue cerrado
hace menos de 14 días con el mismo error se menciona como «¿regresión de #N?», sin sumarse.

### Ejemplo concreto: dos reportes del mismo fallo

**Reporte A** (issue #80, ya abierto)
- Qué pasó: «Al crear un ticket en el proyecto fime sale un error y no se guarda»
- Pantalla `#/projects/fime` · petición `POST /api/projects/fime/tickets → 500`
- Error: `TypeError: Cannot read properties of undefined (reading 'id')` en `ui/projects.js:212:9`

**Reporte B** (nuevo, otra persona)
- Qué pasó: «El botón Guardar del formulario de nueva tarea no hace nada»
- Pantalla `#/projects/memo?scope=all` · petición `POST /api/projects/memo/tickets?x=1 → 500`
- Error: `TypeError: Cannot read properties of undefined (reading "id")` en `https://memo.app/ui/projects.js?v=4:212:15`

Normalizados, los dos quedan igual en lo que importa:

| | A | B |
|---|---|---|
| pantalla | `projects` | `projects` |
| petición | `POST /api/projects/fime/tickets 500` | `POST /api/projects/memo/tickets 500` |
| error | `typeerror cannot read properties of undefined reading id` | igual |
| archivo | `ui/projects.js` | igual |

El texto casi no se parece («crear un ticket… error» vs «botón Guardar… no hace nada»), pero mismo error + mismo
archivo activa el atajo → **puntaje ≥ 0,9 → duplicado de #80**. B no abre issue: se suma a #80.

> Ojo: la petición **no** coincide (`fime` y `memo` no son ids numéricos, `ruta_normal` no los quita). Por eso el error y
> el archivo hacen falta: con las señales de hoy, B solo sumaría pantalla (0,1) + algo de texto y quedaría por debajo del umbral.
> Mejora opcional: tratar como `:id` el segmento que sigue a `projects/`.

Contraejemplo (no duplicado): mismo archivo `ui/projects.js` pero error distinto
(`RangeError: Invalid time value`) y otra petición → solo suma archivo + pantalla (0,15) + texto → issue nuevo.

## 3. Talla y área sugeridas (reglas, sin modelo)
**Área** = primera regla que acierte:
1. Archivo del error: `ui/**` → `ui`; `src/agente/bugs.py` → `bugs`; `src/agente/ajustes.py` → `api`; `src/agente/fuentes*` → `fuentes`.
2. Ruta de la petición fallida: `/api/settings/bugs/*` → `bugs`; `/api/projects/*` → `proyectos`; `/api/settings/*` → `ajustes`.
3. Pantalla (`#/projects` → `proyectos`, `#/claude` → `agente`).
4. Si nada acierta: `sin-área` (lo decide una persona).

El mapa vive en `.memo-agente.yml` (clave `areas:` con patrones), no en el código.

**Talla** (`xs/s/m/l` de `config/tallas.yml`):
- `xs`: solo texto/estilo, sin error ni petición fallida.
- `s`: un error o una petición fallida, un solo archivo/área. *Por defecto.*
- `m`: varias peticiones fallidas o 5xx en más de un endpoint, o error en `src/` y `ui/` a la vez.
- `l`: nunca automático (si parece grande, `m` + «revisar talla»).
- Los votos no cambian la talla: con ≥ 3 👍 se añade la etiqueta `hot` (prioridad, no tamaño).

Etiquetas resultantes: `bug-report`, `area:<área>`, `size:<talla>`, y `possible-duplicate` si aplica. Nunca `Ready`
automático (riesgo ya anotado en B2).

## 4. Comentario que deja el agente
En el issue nuevo:

```markdown
**Triage automático** (reglas locales, editable)
- Talla sugerida: **s** — un error y una petición fallida en un solo archivo.
- Área sugerida: **ui** — el error ocurre en `ui/projects.js`.
- Posibles duplicados: ninguno por encima de 0,3.

Si no está bien, cambia las etiquetas `size:` / `area:`; el agente no vuelve a tocarlas.
```

En el duplicado (#80), cuando B se suma:

```markdown
**Otro reporte del mismo fallo** (duplicado detectado, puntaje 0,95)
- Mismo error: `TypeError: Cannot read properties of undefined (reading 'id')`
- Mismo archivo: `ui/projects.js`
- Pantalla `#/projects/memo` · `POST /api/projects/memo/tickets → 500`
Votos: 2 👍. Si no es el mismo fallo, responde «no es duplicado» y se abre aparte.
```

## Qué se debería cambiar (orden sugerido)
1. `ui/capture.js`: guardar el primer error de consola (mensaje + `archivo:línea`), ya previsto en B1.
2. `src/agente/bugs.py`:
   - `normal_error` y `normal_archivo` (puras, nuevas); `cuerpo_issue` añade `error` y `file` a la firma `memo-bug` y la sección *Error*.
   - `firma_de` lee las dos claves nuevas; `parecidos` aplica los pesos y el atajo error+archivo; devuelve `duplicate: bool`.
   - `sugerir_triage(reporte, reglas) -> {size, area, razones}` (pura) y `crear` añade las etiquetas y el comentario.
3. `src/agente/ajustes.py` (`_reporte_bugs`): si el mejor parecido es duplicado, llamar a `sumarse` en vez de `crear`
   (solo por el endpoint de fuentes; en la interfaz decide la persona).
4. `.memo-agente.yml`: clave `areas:` con los patrones; `src/agente/proyectos.py` la carga.
5. `tests/test_bugs.py`: el ejemplo A/B de arriba como prueba (duplicado), el contraejemplo (no duplicado) y la tabla de área/talla.
6. `docs/reporte-bugs.md`: documentar plantilla, umbrales y etiquetas.

## Riesgos
- **Falsos duplicados**: un error genérico (`TypeError … reading 'id'`) puede venir de dos fallos distintos en el mismo
  archivo. Mitigación: el atajo exige error **y** archivo; el comentario deja «no es duplicado» para separarlo.
- **Firmas viejas**: los issues abiertos antes del cambio no tienen `error`/`file`; caen al puntaje de hoy (sin romper).
- **Privacidad**: mensajes de error pueden traer correos o tokens; mismo saneo y recorte que B1, y la normalización quita números/ids.
- **Etiquetas que no existen** en el repo: GitHub las crea al vuelo con color por defecto; crearlas una vez con color fijo.
- **Mapa de áreas desactualizado**: si se mueve un archivo, cae en `sin-área` (falla visible, no silenciosa).
