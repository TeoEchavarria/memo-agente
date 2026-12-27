# Extensión de VS Code para memo-agente: viabilidad y arquitectura (A1)

> Propuesta, sin código. Responde a: ¿puede una extensión de VS Code ser el punto de entrada diario del desarrollador?

## Respuesta corta

**Sí, es viable**, pero no con la API tal como está hoy en `dev`. El ticket da por existentes
`/api/settings/projects/<id>/requests` (listar, detalle, responder, validar, mergear, crear), `…/events` y
`…/environments`. **Esas rutas no existen en `dev`.** Lo que existe para proyectos es:

| Ruta (tras nginx: `/api/settings/…`) | Método | Qué hace | Dónde |
|---|---|---|---|
| `/projects` | GET | Lista proyectos (y si tienen token) | `src/agente/ajustes.py` (`lista_proyectos`) |
| `/projects/<id>` | PUT / DELETE | Guarda o borra un proyecto | `src/agente/ajustes.py` |
| `/projects/<id>/threads` | GET | Lista hilos (universal + uno por solicitud M/L) | `ajustes.py` → `Hilos.listar` (`src/agente/hilos.py`) |
| `/projects/<id>/threads/<hilo>` | GET | Últimos 200 mensajes de un hilo | `ajustes.py` → `Hilos.leer` |
| `/projects/activity` | GET | Actividad reciente de proyectos | `src/agente/ajustes.py` |
| `/health` | GET | Salud del servicio | `src/agente/ajustes.py` |

Es decir: **hoy una extensión podría leer** (proyectos, hilos, mensajes), **pero no actuar** (crear una solicitud,
responder, validar). Además, `flujo.py` declara que el agente *nunca mergea ni despliega*: «mergear» no debe vivir
en la API del agente; en la extensión se resuelve abriendo el PR en GitHub.

## Restricciones de la API actual (lo que falta)

1. **Autenticación.** El servicio `ajustes` no tiene usuarios ni tokens: se defiende validando `Host` (lista
   `localhost`, `127.0.0.1`, `[::1]`, `ajustes` + `UI_HOSTS`), `Origin` (debe coincidir con `Host`) y exigiendo la
   cabecera `X-Requested-With: memo-agente` en toda escritura (`ajustes.py`, `_origen_ok` y `_atender`).
   El puerto queda en `127.0.0.1:8080` por defecto (`docker-compose.yml`, `UI_BIND`).
   → **Una extensión de VS Code en la misma máquina pasa estas defensas sin cambios**: corre en Node (extension host),
   no en un navegador, así que no manda `Origin` y puede poner la cabecera propia. No hace falta CORS.
   → **Remoto (PC auxiliar en Windows, la extensión en otro equipo)**: no hay autenticación; exponer el puerto sería
   abrir la escritura de credenciales/jobs. Hace falta un token de sesión (ver A3) o un túnel SSH.
2. **CORS.** Solo importa si se usa un *webview* que llame directo a la API. Recomendación: que el webview
   **no** llame a la API; que hable con la extensión por `postMessage` y la extensión haga el `fetch`. Así no se
   toca CORS.
3. **Tiempo real.** No hay SSE ni websockets. La UI web sondea (`/files/latido`, `/files/jobs-estado.json`).
   Los eventos se escriben en un archivo (`src/agente/eventos.py`: `emitir`, `leer(ruta, desde)` con cursor).
   → MVP: sondeo cada 10–30 s. Después: `GET …/events?desde=<cursor>` sobre `eventos.leer`, que ya devuelve el cursor.
4. **Acciones.** No hay endpoint para crear una solicitud ni responder un hilo. Hoy las tareas entran por las
   fuentes (Google Tasks, GitHub Projects, Azure DevOps; ver `docs/fuentes.md`). `Hilos.anadir` existe en
   `hilos.py` pero no está expuesto.

## Arquitectura propuesta

- **Vistas nativas, no webview**, para el MVP:
  - `TreeView` «Memo» en la barra lateral: *Proyectos → Hilos → (estado, nº de mensajes)*. Datos: `GET /projects`
    y `GET /projects/<id>/threads`.
  - Al abrir un hilo: documento virtual de solo lectura (`TextDocumentContentProvider`, esquema `memo:`) en
    Markdown con los mensajes. Barato y con búsqueda nativa.
  - Enlaces del hilo (PR, rama) → `vscode.env.openExternal` o la extensión de GitHub Pull Requests.
- **Comandos** (paleta): `Memo: Refrescar`, `Memo: Abrir hilo`, `Memo: Abrir PR del hilo`,
  `Memo: Configurar URL` (`memo.url`, por defecto `http://localhost:8080/api/settings`).
- **Barra de estado**: latido del agente (`/files/latido`) y nº de hilos esperando respuesta.
- **Webview** solo más adelante, si el diálogo (responder/aprobar) necesita formularios ricos.
- Cliente HTTP en un único módulo (`api.ts`) que añade `X-Requested-With: memo-agente` y, cuando exista, el token.

## Alcance del MVP (qué se construye primero y por qué)

Primero **solo lectura**: árbol de proyectos/hilos + lector de mensajes + latido. Es lo único que funciona hoy
sin tocar el backend, prueba el valor (ver el estado del agente sin salir del editor) y no abre ningún riesgo de
seguridad.

## Endpoints

- **Usados ya (sin cambios):** `GET /projects`, `GET /projects/<id>/threads[/<hilo>]`, `GET /projects/activity`,
  `GET /health`, `GET /files/latido`.
- **Nuevos (A3):**
  - `POST /projects/<id>/threads/<hilo>/messages` → `Hilos.anadir(…, de="usuario")`: responder.
  - `GET /projects/<id>/events?desde=<n>` → `eventos.leer`: tiempo real por sondeo con cursor.
  - `POST /projects/<id>/requests` → crear una solicitud. Requiere decidir dónde nace (¿fuente local nueva en
    `src/agente/fuentes/`, o escribir en Google Tasks vía Memo?). Es la pieza con más diseño pendiente.
  - Validar/aprobar: reutilizar el estado `aprobada`/`rechazada` que ya maneja el flujo, no un endpoint «mergear».
  - Token opcional (`UI_TOKEN`): si está definido, `ajustes` exige `Authorization: Bearer`. Necesario para uso remoto.

## Qué se debería cambiar (en orden)

1. **A2 – Extensión de solo lectura** (repo nuevo o `vscode/` en este repo): `package.json` (contribuye vista,
   comandos y ajuste `memo.url`), `src/api.ts`, `src/arbol.ts`, `src/hilo.ts`. Backend sin cambios.
2. **A3 – Backend para actuar**, en `src/agente/ajustes.py` (rutas nuevas junto a la de `/threads`, línea ~533),
   `src/agente/hilos.py` (validar autor/tamaño en `anadir`), `src/agente/eventos.py` (exponer `leer` por proyecto),
   tests en `tests/` para cada ruta (403 sin cabecera, 404 proyecto inexistente, modo solo lectura).
3. **A3 – Extensión con acciones**: comando `Memo: Responder hilo` (input box) y refresco por `/events`.
4. (Opcional) `UI_TOKEN` en `ajustes.py` + documentación en `README.md` para uso remoto.

## Estimación

| Ticket | Contenido | Tamaño |
|---|---|---|
| A2 | Extensión solo lectura (árbol, lector, latido, ajuste de URL) | S–M (1–2 días) |
| A3 | Endpoints responder + events con tests; comando responder en la extensión | M (2–3 días) |
| A3b | Crear solicitud desde VS Code (decidir fuente) + `UI_TOKEN` | M (requiere decisión de diseño) |

## Riesgos

- **El ticket asume una API que no está en `dev`.** Si existe en otra rama, revisar este documento contra ella.
- **Seguridad en remoto:** sin token, exponer `ajustes` fuera de `127.0.0.1` permite escribir credenciales y jobs.
- **Modo solo lectura** (`UI_SOLO_LECTURA`) bloquea todo lo que no sea GET: la extensión debe mostrarlo claro.
- **Texto de los hilos no es confiable** (viene de tareas): renderizar como Markdown sin HTML/scripts.
- **Mantenimiento de un segundo cliente** (web + VS Code) sobre la misma API: fijar contrato y tests de rutas.
