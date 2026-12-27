# Propuesta C5 · Equipos: permisos por rol y autenticación

> Solo propuesta, no hay código. Depende de C1 (`equipos.json`: personas, equipos, rol `lead | dev | viewer`),
> C2 (`owner` del ticket) y C3 (`yo`, `GET /api/me`). Fuera de alcance: implementación.

## Resumen

- **Quién habla** lo dice una **sesión** creada tras un login con **OAuth de GitHub**: el login de GitHub (minúsculas)
  es el mismo `personas[].login` de C1, sin tabla de mapeo. Con C5, `yo` deja de leerse de `equipos.json` y sale de la sesión.
- **Qué puede hacer** lo dice el rol **en el equipo del recurso** (un proyecto puede tener varios equipos: vale el rol más alto
  entre ellos). Lo que no es de un proyecto (conexiones, MCP, skills, catálogo…) es **global** y pide ser `lead` de algún equipo.
- **Orden de roles**: `viewer < dev < lead`. Un rol incluye todo lo del anterior.
- **Sin `equipos.json`** (uso personal, como hoy): no hay login y todo sigue igual. El modo equipo se activa con `AUTH=github`.

## Roles

| Rol | Puede |
|---|---|
| `viewer` | Leer todo lo de sus equipos (proyectos, hilos, Activity, jobs, catálogo). No escribe nada. |
| `dev` | Lo de `viewer` + **validar** (SI/NO a `necesita_ok`, responder `espera_usuario`), lanzar corridas y **mergear a la rama de entrada** (`rama_base` del repo, p. ej. `dev`) los PR de sus proyectos. Editar tareas de jobs de sus proyectos. |
| `lead` | Lo de `dev` + **promover** a las ramas siguientes (`dev → staging → main`), editar el proyecto, borrar, y administrar lo global (conexiones, fuentes, MCP, skills, catálogo, miembros del equipo). |

Además, un `dev` solo valida tickets de los que es **dueño** (C2); un `lead` valida cualquiera de sus equipos.

## Matriz rol × acción (rol mínimo de cada ruta de escritura de `src/agente/ajustes.py`)

Ámbito **P** = se mira el rol en los equipos del proyecto; **G** = global (rol más alto en cualquier equipo).

| Ruta (bajo `/api/settings`) | Método | Acción | Ámbito | Rol mínimo |
|---|---|---|---|---|
| `/connections/{id}` | PUT, DELETE | guardar/quitar credenciales | G | `lead` |
| `/sources/{id}` | PUT, DELETE | alta/baja de fuentes de tareas | G | `lead` |
| `/google/login`, `/google/callback` | GET (escribe) | conectar Google Tasks | G | `lead` |
| `/projects/{id}` | PUT | crear/editar proyecto (repos, `rama_base`, equipos, token) | P (crear: G) | `lead` |
| `/projects/{id}` | DELETE | borrar proyecto | P | `lead` |
| `/jobs/{k}` | PUT, DELETE | crear/editar/borrar job | P si el job es de un proyecto, si no G | `lead` |
| `/jobs/{k}/settings` | PUT | horarios y topes | ídem | `lead` |
| `/jobs/{k}/clone` | POST | clonar job | ídem | `lead` |
| `/jobs/{k}/run`, `/jobs/{k}/tasks/{t}/run` | POST | ejecutar ahora | ídem | `dev` |
| `/jobs/{k}/pause`, `/resume` | POST | pausar/reanudar | ídem | `dev` |
| `/jobs/{k}/tasks/{t}` | PUT, DELETE | editar/borrar tarea del job | ídem | `dev` |
| `/workspace/file` | PUT, DELETE | archivos del workspace | G | `lead` |
| `/skills/{n}` | PUT, DELETE | skills | G | `lead` |
| `/mcp/{n}` | PUT, DELETE | servidores MCP | G | `lead` |
| `/catalog/objects` | POST | crear catálogo/esquema/volumen/tabla | G | `dev` |
| `/catalog/objects/{kind}/{full}` | PATCH | renombrar/comentar | G | `dev` |
| `/catalog/objects/{kind}/{full}` | DELETE | borrar | G | `lead` |
| `/catalog/file`, `/catalog/mkdir` | PUT, PATCH, POST | subir/renombrar/crear carpeta | G | `dev` |
| `/catalog/file` | DELETE | borrar archivo | G | `lead` |
| `/query` | POST | consulta SELECT (no escribe) | G | `viewer` |
| `/tasks/{id}/answer` (**nuevo**) | POST | validar SI/NO o responder | P | `dev` (dueño) / `lead` |
| `/projects/{id}/merge` (**nuevo**) | POST `{pr}` | mergear PR a la rama de entrada | P | `dev` |
| `/projects/{id}/promote` (**nuevo**) | POST `{from,to}` | promover a la rama siguiente | P | `lead` |
| `/projects/{id}/requests`, `/requests/{t}`, `/requests/{t}/feedback` | POST, PUT | crear, editar y dar feedback a un ticket | P | `dev` |
| `/projects/{id}/requests/{t}/reply`, `/merge` | POST | contestar/validar y fusionar su PR (hacia producción: `lead`) | P | `dev` |
| `/projects/{id}/requests/{t}/delete` | POST | borrar el issue para siempre | P | `lead` |
| `/projects/{id}/epics/{e}/autopilot` | PUT | modo autónomo | P | `lead` |
| `/projects/{id}/pipelines/run` | POST | lanzar un workflow (sobre producción: `lead`) | P | `dev` |
| `/projects/{id}/flow/{build,expand,correct,request}` | POST | dibujar, desmenuzar, corregir el mapa del programa o pedir un cambio desde él | P | `dev` |
| `/projects/{id}/config/validate` | POST | comprobar el YAML (no escribe) | P | `dev` |
| `/projects/{id}/config/propose`, `/config-source` | POST, PUT | cambiar la configuración del proyecto | P | `lead` |
| `/agent/limits`, `/teams/{id}/budget` | PUT | topes de gasto | G | `lead` |
| `/teams`, `/teams/{id}` (C1, **nuevo**) | PUT, DELETE | personas, equipos, miembros | P (el equipo) | `lead` |
| Todas las GET (salvo `/google/*`) | GET | leer | P/G | `viewer` |

`/memo/*` es proxy de solo lectura: `viewer`. `/health`: sin sesión.

**Ramas.** Cada repo del proyecto suma `ramas: ["dev", "staging", "main"]` (en orden; la primera = `rama_base` = rama de entrada).
`merge` solo acepta PR cuya base sea `ramas[0]`; `promote` solo acepta `from = ramas[i]`, `to = ramas[i+1]`. Ni el agente
ni un `dev` pueden saltarse un paso. El agente sigue sin mergear nada (`entrega.py`: solo PR en borrador).

## Flujo de login (OAuth de GitHub, app de tipo *OAuth App*)

```
navegador ──GET /── nginx ── (sin cookie) ──► GET /api/settings/auth/login
  ajustes: state aleatorio (10 min, como _OAUTH de Google) ─302─► github.com/login/oauth/authorize?scope=read:user&state=…
GitHub ──302──► /api/settings/auth/callback?code&state
  ajustes: valida state → canjea code (client_id/secret en secretos, conexión "githubauth") → GET api.github.com/user → login
          → ¿login ∈ personas de equipos.json? no → 403 "Not a member" ; sí → crea sesión
  ─Set-Cookie: memo_sesion=<id aleatorio>; HttpOnly; Secure; SameSite=Lax; Path=/; Max-Age=8h ─302─► /
```

- **Sesión** en el servidor: `/ajustes/sesiones.json` `{id_hash: {login, expira}}`; se guarda el **hash** del id, nunca el
  token de GitHub (se descarta tras leer `/user`). Rol y equipos se leen de `equipos.json` en **cada** petición: quitar a alguien
  de un equipo surte efecto al instante.
- `POST /auth/logout` borra la sesión. `GET /api/me` (C3) añade `"roles": {"plataforma": "dev", …}` para que la UI
  oculte botones; ocultar es cosmética, **la regla se aplica en el servidor**.
- Scope mínimo `read:user`: no se pide acceso a repos. El merge/promoción lo hace el servidor con el token del proyecto ya
  guardado, y el PR/commit registra en el cuerpo «merged by @login via memo-agente».

## Cómo se aplica en el servidor de ajustes

1. En `_atender`, tras `_origen_ok()` y antes de `_despachar`: `quien = sesion(self)` (cookie → login o `None`).
   Si `AUTH=github` y no hay sesión → 401 (la UI redirige a `/auth/login`). Rutas exentas: `/health`, `/auth/*`.
2. Una tabla declarativa `PERMISOS = [(metodo, regex, ambito, rol_minimo), …]` en `src/agente/permisos.py` replica la matriz.
   `permitido(quien, metodo, ruta, cuerpo, equipos) -> bool` es pura. **Sin fila que case → denegado** (las rutas nuevas
   fallan cerradas hasta que se les asigne rol).
3. Se mantienen las defensas actuales: cabecera `X-Requested-With`, `Host`/`Origin` y `UI_SOLO_LECTURA` (que gana sobre cualquier rol).
4. **El agente** llama a `ajustes` por la red interna (Host `ajustes`): se le da un token de servicio (`AJUSTES_TOKEN`,
   cabecera `Authorization: Bearer`) con rol `dev` en todo, nunca `lead`.
5. Cada escritura registra `login` en el log (`log.info("project %s saved by %s", …)`).

## Qué se debería cambiar (en orden)

1. **`src/agente/equipos.py`**: `rol_en(login, equipos_del_proyecto, equipos) -> rol|None` y `rol_global(login, equipos)`.
2. **`src/agente/permisos.py`** (nuevo): `PERMISOS` y `permitido(...)`, puras.
3. **`src/agente/sesiones.py`** (nuevo): crear/leer/borrar sesión con hash, caducidad 8 h.
4. **`src/agente/secretos.py`**: conexión `githubauth` (client_id/secret de la OAuth App), sin devolverlos nunca.
5. **`src/agente/ajustes.py`**: rutas `/auth/login|callback|logout`, comprobación en `_atender`, `GET /me` con `roles`,
   y las nuevas `/tasks/{id}/answer`, `/projects/{id}/merge`, `/projects/{id}/promote`.
6. **`src/agente/proyectos.py`**: campo `ramas` por repo (por defecto `[rama_base]`, sin promoción).
7. **`src/agente/github.py`**: `mergear(pr, base)` y `promover(from, to)` (PR + merge) con el token del proyecto.
8. **`nginx/default.conf.template`**: pasar `Cookie`; `/files/*` hoy se sirve **sin** pasar por ajustes: moverlo detrás de
   `auth_request` a `/api/settings/auth/check` o servirlo desde ajustes.
9. **`ui/`**: pantalla de login, usuario en la cabecera, ocultar acciones según `me.roles`, manejar 401/403.
10. **`ejemplo.env`, `README.md`**: `AUTH=github`, `AJUSTES_TOKEN`, URL de callback de la OAuth App.
11. **Tests**: `tests/test_permisos.py` con **cada fila de la matriz** × 3 roles + sin sesión; ruta sin fila → 403;
    `UI_SOLO_LECTURA` gana; persona en 2 equipos con roles distintos.

## Riesgos

- **`/files/*` en nginx** expone `conexiones.json` y estado de jobs sin sesión: hay que cerrarlo en el mismo cambio.
- **Callback por HTTP**: `_redirect_uri()` usa `http://Host`; en equipo hace falta HTTPS (cookie `Secure`) y un Host fijo
  en `UI_HOSTS`, si no el login se puede secuestrar o la cookie no viaja.
- **Rutas nuevas sin fila** quedan denegadas: bueno para seguridad, pero puede romper la UI si se olvida la fila (cubrir con test).
- **Bloquearse fuera**: si `equipos.json` queda sin `lead` o mal escrito, nadie puede arreglarlo desde la UI. Salida: editar el
  archivo en el volumen o `AUTH=off` temporal.
- **Token del agente**: si se filtra `AJUSTES_TOKEN` da rol `dev` en todo; rotarlo y no dejarlo en logs.
- **Merge con el token del proyecto**: GitHub registra al dueño del token, no a la persona; la autoría real queda solo en el log y el cuerpo del PR.
