# B2 · Reporte de bugs: endpoint de creación de tickets por fuente

Propuesta (sin código). Parte de la Épica B; sigue a `bug-report-flujo.md` (B1).

## Lo que hay hoy (revisado en `dev`)

El ticket dice que `POST /api/settings/projects/<id>/requests` crea solo en Google Tasks. Eso ya no es del todo así:

| Fuente | ¿Crea hoy? | Dónde | Estado de entrada |
|---|---|---|---|
| GitHub Projects | Sí, pero **fuera del contrato** `Fuente.crear` | `ajustes._crear_en_github` → `GithubProjectsFuente.crear_ticket(repo, titulo, cuerpo, estado, padre)` (`fuentes/github_projects.py:179`): issue por REST, `addProjectV2ItemById`, `_mover` al estado y sub-issue si hay épica | `Backlog` (o la primera columna); `Ready` si el cuerpo trae `state: "ready"` |
| Azure DevOps | **No** | `FuenteTablero.crear_ticket` (`fuentes/tablero.py:628`) no está implementado en `azure_devops.py`; `Fuente.crear` (`base.py:45`) lanza `ValueError` | — |
| Google Tasks | Sí | `GoogleTasksFuente.crear` (`google_tasks.py:370`) | Lista de entrada (= listo) |
| Reporte de bugs | Sí, aparte | `bugs.crear` (`bugs.py:347`) abre el issue en `BUGS_REPO`, **no lo añade al tablero** | Sin columna: el agente no lo ve hasta que alguien lo mete al proyecto |

Problemas: `crear_solicitud` (`ajustes.py:1191`) elige la fuente con `if gh … elif google_tasks`, conoce detalles de GitHub
(`gh._meta`, `gh._lista_estados()`, `gh.estados["listo"]`) y Azure no tiene camino. El bug de la interfaz queda huérfano del tablero.

## Contrato propuesto

```python
# fuentes/base.py
def crear(self, titulo: str, notas: str = "", *, repo: str | None = None,
          estado: str = "backlog", padre: str | None = None) -> dict:
    """Devuelve {id, url, number|None, estado} — `estado` es el NOMBRE real de la columna donde quedó."""
```

- `estado` es una **clave**, no un nombre: `"backlog"` (por defecto) o `"listo"` (= `Ready`, el agente lo toma ya).
  Cada fuente la traduce a su columna. Google Tasks ignora `repo`/`padre` y siempre entra en la lista de entrada.
- `titulo` ya llega con `[proyecto][repo] #talla` (lo arma `ajustes._titulo_completo`, sin cambios).
- Errores: solo `ErrorFuente` (mensaje para la interfaz). Si el ítem se creó pero quedó a medias (no entró al tablero,
  no se movió, no se enganchó a la épica), `ErrorFuente` **con el número/URL creado** — como ya hace GitHub — nunca un fallo silencioso.

## Cambios por archivo (en orden)

1. **`src/agente/fuentes/base.py`** — ampliar la firma de `crear` (kwargs opcionales, compatible con Google Tasks) y documentar
   el retorno. Sigue lanzando `ValueError` por defecto.
2. **`src/agente/fuentes/tablero.py`** — `FuenteTablero.crear` común:
   - resuelve la columna: `"listo"` → `self.estados["listo"]`; `"backlog"` → la que se llame `Backlog` en `_lista_estados()`,
     si no `estados["backlog"]` del spec, si no la primera (hoy esta lógica vive en `ajustes._crear_en_github`);
   - valida `repo` contra el proyecto y llama al gancho `_crear_item(repo, titulo, notas, nombre_estado, padre) -> dict`
     (abstracto, `NotImplementedError`); pide `sincronizar` en la siguiente corrida.
   - `crear_ticket` queda como alias deprecado de `crear` (lo usan tests y `_crear_en_github`).
3. **`src/agente/fuentes/github_projects.py`** — renombrar el cuerpo de `crear_ticket` a `_crear_item` (misma lógica:
   REST `POST /repos/{repo}/issues` → `addProjectV2ItemById` → `_mover` → `addSubIssue`). Añadir helper `anadir_al_tablero(node_id, estado)`
   para reutilizar desde bugs.
4. **`src/agente/fuentes/azure_devops.py`** — `_crear_item`: `POST /wit/workitems/$<tipo>` (`application/json-patch+json`) con
   `System.Title`, `System.Description` (notas a HTML simple), `System.Tags = repo:<alias>` y, si hay `padre`,
   relación `System.LinkTypes.Hierarchy-Reverse`. Tipo configurable en el spec (`tipo_item`, por defecto `Task`; `Bug` para reportes).
   El estado se pone **después** con `_mover` (Azure suele rechazar crear en un estado que no es el inicial del proceso).
   Columna `backlog` por defecto: estado inicial del proceso (`New`/`To Do`) → añadir `"backlog"` a `ESTADOS`.
5. **`src/agente/ajustes.py`**:
   - `crear_solicitud`: elegir la fuente con un orden explícito (`github_projects` > `azure_devops` > `google_tasks`) entre las que
     implementan `crear`; llamar `f.crear(full, texto, repo=..., estado="listo" if state=="ready" else "backlog", padre=...)` y
     traducir errores con `_escribe` (ya existe). `_crear_en_github` desaparece (queda solo la resolución de épica y repo).
   - `_manejar_bugs`/ruta de bugs: después de `bugs.crear`, si hay fuente GitHub Projects y `BUGS_REPO` es un repo de algún
     proyecto, `gh.anadir_al_tablero(node_id, "backlog")`. Si falla, el issue queda creado y la respuesta lo dice (`board: false`).
   - Respuesta común: `{ok, id, url, number, state, woken}` — `state` es la columna real (criterio de hecho).

## Dónde se crea cada ticket y en qué estado entra

| Origen | Fuente activa | Dónde | Estado |
|---|---|---|---|
| Formulario de proyecto | GitHub Projects | Issue en el repo elegido + ítem del proyecto | `Backlog`; `Ready` si se marca "al agente ya" |
| Formulario de proyecto | Azure DevOps | Work item `tipo_item` en el proyecto ADO, tag `repo:<alias>` | Estado inicial (`New`/`To Do`); `listo` si se marca |
| Formulario de proyecto | Solo Google Tasks | Tarea en la lista CLAUDE | Entrada (el agente la toma en la próxima corrida) |
| Botón de bug | GitHub + `BUGS_REPO` en un proyecto | Issue en `BUGS_REPO` + ítem del proyecto | `Backlog` (nunca `Ready`: lo prioriza una persona) |
| Botón de bug | Sin tablero | Issue en `BUGS_REPO` | Fuera del tablero (como hoy) |

## Pruebas

- `tests/test_fuentes_tablero.py`: `crear(..., estado="backlog"|"listo")` en GitHub (ya hay base en el test de `crear_ticket`, línea ~799);
  Azure con API simulada: crea, mueve, pone tag y padre; fallo de `_mover` → `ErrorFuente` con el id creado.
- `tests/test_ajustes.py`: `crear_solicitud` elige GitHub > Azure > Google; sin ninguna → mensaje claro; `state` en la respuesta.
- `tests/test_bugs.py`: el bug entra en `Backlog` si hay tablero; si añadir falla, `board: false` y el issue sigue creado.

## Riesgos

- **Azure sin probar contra una organización real** (como el resto del adaptador): tipo de work item y estado inicial cambian por proceso.
- Reportes de bug entrando al tablero = ruido en `Backlog`; mitigación: etiqueta `bug` y nunca `Ready` automático.
- Renombrar `crear_ticket` rompe llamadas externas si las hay: mantener alias un ciclo.
- Crear issue + añadir al tablero no es atómico: el mensaje "a medias" debe llevar el número para no duplicar al reintentar.
