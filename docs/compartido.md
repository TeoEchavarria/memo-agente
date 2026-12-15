# Proyecto compartido: montaje en el PC-Auxiliar y pruebas (E5)

Dos instancias de memo-agente (`mac` y `pc-auxiliar`) leen el **mismo tablero** de GitHub Projects sin pisarse.
Cómo funciona por dentro: [fuentes.md → Proyecto compartido](fuentes.md#proyecto-compartido) (E1 asignación, E2 reclamo,
E3 interfaz, E4 límite del plan). Aquí: cómo levantar la segunda máquina (≤ 15 min) y cómo probarlo de punta a punta.

## 1. Levantar memo-agente en el PC-Auxiliar (≈ 15 min)

Requisitos: Docker Desktop (Linux containers, *Start when you log in*, sin suspensión), `git` y `gh`.

1. **Mismo repo y rama** que la Mac (comprueba la rama con `git branch --show-current` en la Mac):
   ```bash
   gh repo clone TeoEchavarria/memo-agente && cd memo-agente
   git checkout <la-misma-rama-que-la-mac>      # p. ej. dev
   git log -1 --oneline                         # debe coincidir con la Mac
   ```
2. **`.env` propio** (nunca se copia del otro equipo ni se sube al repo; ya está en `.gitignore`):
   ```bash
   cp ejemplo.env .env        # Windows: copy ejemplo.env .env
   ```
   Rellena en el editor (no en la terminal, para que no quede en el historial):
   - `AGENTE_ID=pc-auxiliar` (en la Mac: `AGENTE_ID=mac`). **Obligatorio**: dentro de Docker el nombre de la máquina es el del
     contenedor y las dos instancias se llamarían igual.
   - `GITHUB_TOKEN=`: un token **de esta máquina** (fine-grained: Contents RW, Pull requests RW, Metadata R). Si cae, se revoca solo este.
   - `MEMO_URL` / `MEMO_TOKEN` solo si usas Memo.
3. **Arrancar**: `docker compose up -d --build` (con la interfaz: `make ui` y abre http://localhost:8080).
4. **Claude con la misma suscripción** que la Mac (una sola vez; la sesión queda en el volumen `sesion`):
   ```bash
   docker compose run --rm -it agente claude      # /login con la misma cuenta de Claude que en la Mac
   ```
   No copies `~/.claude*` ni credenciales entre máquinas: cada una inicia sesión por su cuenta.
5. **Fuente del tablero**: *Connections → GitHub Projects* con un token *classic* de scope `project` (`gh auth refresh -s project`;
   `gh auth token`), y en *Task sources* la misma fuente que en la Mac (`owner`, `numero`) con **`compartido: true`**.
   `toma_sin_asignar` igual en las dos (por defecto apagado). Si usas alias de GitHub, el mismo `equipos.json` → `agentes` en ambas.
6. **Comprobar que ve el mismo tablero**:
   - La barra de la interfaz (o `GET /api/settings/me` → `agent.id`) dice `pc-auxiliar`; en la Mac, `mac`.
   - Una corrida en seco: `docker compose exec agente python -m agente --una` y `docker compose logs -f`: lista los mismos
     items de `Ready` que la Mac.
   - En *Projects → Activity* los mismos tickets salen con `Assigned to mac` / `Running here` según corresponda, y el panel
     **Agents** (`GET /projects/<id>/agents`) muestra las dos instancias en cuanto alguna reclama un ticket.

## 2. Tablero de prueba

Usa un **repo de pruebas** (los agentes abrirán PR reales) y un proyecto v2 con el campo `Status` y las columnas
`Ready`, `In progress`, `Needs info`, `In review`, `Done` (o ajusta `estados` en la fuente).

```bash
bash scripts/prueba_compartido.sh crear <owner/repo-de-prueba> <numero-proyecto> [owner-del-proyecto]
```
Crea 6 issues en `Ready`: **1-2** `agente:mac` · **3-4** `agente:pc-auxiliar` · **5** sin asignar · **6** `agente:mac`
(se reasigna a mitad). Imprime la tabla con las URL. Para reasignar el 6:
`bash scripts/prueba_compartido.sh reasignar <owner/repo> <issue-6> pc-auxiliar`.

Antes de cada escenario: las dos instancias arriba, mismo commit, `compartido: true`, y anota la hora (UTC).

## 3. Escenarios y resultado esperado

| # | Escenario | Cómo se provoca | Resultado esperado |
|---|---|---|---|
| 1 | Reparto limpio | *Run now* en las dos | `mac` trabaja 1, 2 y 6; `pc-auxiliar` 3 y 4. Cada issue tiene un `claim` y un `claim-fin` de una sola instancia y su PR. El 5 sigue en `Ready` (salvo `toma_sin_asignar`). |
| 2 | Ticket de la otra instancia | Mira el 3 en la Mac (o el 1 en el PC) | No se toca (ni tarjeta ni tokens). Hilo: `Skipped: assigned to pc-auxiliar`; en Activity, botón deshabilitado «Not assigned to you · belongs to pc-auxiliar». El 5: `Skipped: not assigned`. |
| 3 | Carrera sobre un ticket | Quita la etiqueta del 5, pon `toma_sin_asignar: true` en las dos y pulsa *Run now* a la vez | Las dos comentan `claim`; **gana el más antiguo** (empate: id menor). La otra deja `claim-fin` sin trabajar (`ya_iniciado_por`). Un solo PR. |
| 4 | Instancia que se cae a mitad | Con un ticket en curso en el PC: `docker compose stop agente` | El ticket queda `In progress` sin latidos. Pasados `reclamo_minutos` (15; baja a 2 para la prueba) el reclamo caduca y lo retoma quien le corresponda al volver (o la otra, si el ticket es suyo). Nunca dos trabajando a la vez. |
| 5 | Reasignación en caliente | Mientras `mac` trabaja el 6: `reasignar ... pc-auxiliar` | `mac` termina lo que ya reclamó (el reclamo manda sobre la etiqueta mientras está vigente). En la siguiente vuelta ninguna lo retoma si ya está entregado; si volvió a `Ready`, lo toma `pc-auxiliar` y `mac` lo salta con su mensaje. |
| 6 | Límite del plan en una | Espera el aviso real o simúlalo con `limite-plan.json` en `/work` de una instancia | Esa instancia deja de llamar a Claude y comenta `plan-limit hasta=<utc>` en la épica; la otra lo lee al sincronizar y también se pausa. *Settings → Usage*: `Paused · plan limit`. Pasada la hora, las dos retoman solas. |

> El comportamiento del escenario 5 durante un reclamo vigente es lo esperado según E1–E2 tal como están documentados; si se ve otra cosa,
> anótalo en la tabla: es justo lo que esta prueba debe descubrir.

## 4. Tabla de resultados (rellenar al ejecutar)

Commit probado: `________` · Fecha: `________` · Quién: `________`

| # | Escenario | Pasa / Falla | Qué se vio (issue, comentarios, hora, captura) |
|---|---|---|---|
| 1 | Reparto limpio | | |
| 2 | Ticket de la otra instancia | | |
| 3 | Carrera sobre un ticket | | |
| 4 | Instancia que se cae a mitad | | |
| 5 | Reasignación en caliente | | |
| 6 | Límite del plan en una | | |

## 5. Seguridad

- **Nunca** subas `.env`, tokens, `conexiones.json` ni la sesión de Claude al repo, a un issue o a un comentario. Antes de un commit:
  `git status` no debe mostrar `.env`.
- **Se comparte**: el código (mismo repo y rama), el tablero de GitHub Projects (es el canal: reclamos, latidos y `plan-limit` van
  como comentarios HTML), la suscripción de Claude (misma cuenta, sesión iniciada en cada máquina) y, si se usa, `equipos.json`.
- **No se comparte**: `.env`, `GITHUB_TOKEN` (uno por máquina, revocable por separado), el token de Projects, los volúmenes Docker
  (`sesion`, `datos`, `ajustes`) y el `AGENTE_ID` (único por instancia).
- Los comentarios del tablero solo llevan `id`, `corrida` y horas: nada secreto. Borra el repo y el tablero de prueba (o ciérralos) al terminar.
- Fuera de alcance: automatizar la segunda máquina (SSH, despliegue).
