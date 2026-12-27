# Propuesta A2 · Extensión de VS Code: MVP (vista «Threads» y *Create thread from selection*)

> Solo propuesta, sin código. Parte de A1 (`docs/propuestas/vscode-plugin.md`). Fuera de alcance: empaquetado y publicación (A3).

## Corrección a A1

A1 decía que no había rutas para actuar. **Hoy `dev` ya las tiene** (`src/agente/ajustes.py`, `_despachar`):
`GET/POST /projects/<id>/requests`, `GET /projects/<id>/requests/<tid>`, `POST …/requests/<tid>/reply` y
`GET /projects/<id>/events`. El MVP **no necesita backend nuevo**: usa las mismas rutas que la web (`ui/projects.js`).

## Mapa de pantallas y comandos

```
Barra lateral «Memo»
└─ Threads  (TreeView)                         [⟳ Refresh] [+ New thread]
   ├─ ▾ memo-agente            (proyecto; elegido en memo.project o el primero)
   │   ├─ ❓ A2 · VS Code MVP        answer · PR #75     ← espera tu respuesta (primero)
   │   ├─ ✅ B3 · Plantilla bugs      merge  · PR #74
   │   ├─ ⚙ C4 · Vista líder         working
   │   └─ …
   └─ ▸ fime
Barra de estado:  $(robot) Memo · 2 esperan   (rojo «Memo offline» si /health falla)
```

- **Nodo de solicitud**: icono por `state`, etiqueta `title`, descripción `state · PR #n`, tooltip = `question` (si hay) o `summary`.
- **Clic** → documento virtual de solo lectura `memo:/<proyecto>/<tid>.md` con la ficha y los mensajes (Markdown sin HTML).
- **Menú contextual**: *Open PR* (abre `prs[0].url`), *Open ticket* (`url`), *Reply…* (si `state == "answer"`).
- **Editor → menú contextual** (solo con selección): **Memo: Create thread from selection**.

## Comandos, endpoint y resultado esperado

Base: `memo.url` (por defecto `http://localhost:8080/api/settings`). Toda escritura lleva `X-Requested-With: memo-agente`
y `Content-Type: application/json`.

| Comando | Endpoint | Cuerpo / query | Resultado esperado |
|---|---|---|---|
| `memo.refresh` (y sondeo cada 20 s con la vista visible) | `GET /projects` y `GET /projects/<id>/requests` | `?sync=1` solo en refresco manual | Árbol con `requests[]`: `id, title, state, prs[{url,number,state}], question, awaiting, url`. Ya vienen ordenadas: primero lo que espera algo de ti. |
| `memo.openThread` | `GET /projects/<id>/requests/<tid>` | — | `{id, ficha, messages[]}`; se pinta cada mensaje con su `resumen` como titular. |
| `memo.openPr` | ninguno | — | `vscode.env.openExternal(prs[0].url)`; sin PR, el comando no aparece. |
| `memo.reply` | `POST /projects/<id>/requests/<tid>/reply` | `{"action":"answer","text":"…"}` (≤ 1500) | `200`; el nodo pasa a *working* tras el siguiente refresco. |
| `memo.createFromSelection` | `POST /projects/<id>/requests` | ver abajo | `{ok, id, number?, url?, woken}` → notificación «Thread #n creado» con botón *Open*; refresco del árbol. |
| `memo.status` (barra) | `GET /health` + `GET /files/latido` | — | Verde con nº de `awaiting`; rojo si falla. |

### Create thread from selection

1. Toma `archivo` relativo a la carpeta del workspace, `líneas` `L<ini>-L<fin>` y el texto (recortado a 80 líneas).
2. Pide el título (input box, 3–140 caracteres) y la talla (quick pick `xs/s/m/l`, opcional).
3. Envía:
```json
{ "title": "Arreglar parseo de fechas", "size": "s", "repo": "<alias si el proyecto tiene varios>", "state": "ready",
  "text": "Archivo: src/agente/hilos.py (L36-L53)\nRama: dev @ a1b2c3d\n\n```python\n…selección…\n```\n\n<nota opcional>" }
```
- `crear_solicitud` exige título de 3–140 caracteres y `text` ≤ 6000 (con GitHub Projects) o ≤ 1500 (Google Tasks):
  la extensión recorta el fragmento antes de enviar y avisa si lo recortó.
- `state: "ready"` hace que el ticket entre a *Ready* y despierte al agente (`_crear_en_github`); sin él, entra en Backlog.
- `repo`: se deduce comparando el remoto `origin` del workspace con los repos del proyecto (`GET /projects`); si no casa, quick pick.

## Casos de error

| Caso | Cómo se detecta | Qué muestra la extensión |
|---|---|---|
| Agente / servicio caído | `fetch` falla o `GET /health` ≠ 200 | Vista con un nodo «Memo no responde en `<url>` · Reintentar · Configurar URL»; barra roja. Los comandos de escritura se desactivan. |
| Sin token / sin sesión (modo equipo) | `401 {"detail":"Sign in with GitHub first."}` | Nodo «Inicia sesión» que abre `<url>/auth/login` en el navegador. **Limitación:** la sesión es una cookie del navegador; la extensión no la tiene → en modo equipo el MVP solo sirve con `AJUSTES_TOKEN` (ver riesgos). |
| Rol sin permiso | `403` con `role` y `required` | Mensaje con `detail`; la vista sigue en lectura. |
| Modo solo lectura | `403 "The workspace is in read-only mode."` | Aviso fijo «Solo lectura»; se ocultan *New thread* y *Reply*. |
| Falta cabecera | `403 "Missing confirmation header."` | Error interno de la extensión (bug): se registra en el canal de salida. |
| Fuente sin conectar | `400 "Connect Google Tasks first…"` / `"Could not reach GitHub."` | Mensaje con `detail` y botón *Open settings* (web). |
| Validación | `400` (título, talla, longitud) | Se repite el input con el error. |
| Proyecto o ticket inexistente | `404` | Refresca el árbol y avisa. |

## Qué se debería cambiar (en orden)

1. **Carpeta nueva `vscode/`** en este repo (decisión por defecto; repo aparte si se prefiere):
   `package.json` (vista `memo.threads`, comandos de la tabla, menú `editor/context` con `when: editorHasSelection`,
   ajustes `memo.url` y `memo.project`), `src/api.ts` (cliente único: base URL, cabecera, token del `SecretStorage`,
   traducción de 401/403/404), `src/arbol.ts` (TreeDataProvider + sondeo), `src/hilo.ts` (documento `memo:`),
   `src/crear.ts` (selección → cuerpo), `src/estado.ts` (barra).
2. **Backend, cambio pequeño:** en `src/agente/permisos.py` no hay fila para `POST /projects/<id>/requests` ni
   `…/reply`; revisar qué hace `permitido` sin regla en modo equipo y añadir filas explícitas (ámbito `P`) con su test en `tests/`.
3. **Token para la extensión:** hoy solo existe `AJUSTES_TOKEN` (`_token_servicio`), que da rol `dev` a cualquiera que lo tenga.
   Para el MVP local basta; para equipos, un token personal (ligado a un login) es trabajo de A3/C5.
4. **Tests de contrato** (`tests/`): que `GET …/requests` mantiene los campos que usa la extensión
   (`id, title, state, prs, question, awaiting, url`) y que `POST …/requests` acepta `state` y `repo`.
5. Documentar en `README.md` cómo apuntar la extensión al agente (`memo.url`, túnel SSH si el agente está en el PC auxiliar).

## Riesgos

- **Autenticación en modo equipo**: con cookie de sesión la extensión no puede entrar; usar `AJUSTES_TOKEN` comparte un rol `dev` sin autoría.
- **Código en el ticket**: el fragmento seleccionado viaja a GitHub/Google Tasks. Puede contener secretos: avisar antes de enviar
  y no permitir archivos como `.env`, `*.pem`, `keystore*`.
- **Límite de 1500 caracteres** con Google Tasks: el fragmento casi siempre se recortará; preferir enlazar `archivo#Lx-Ly` del commit.
- **Contrato compartido con la web** (`ui/projects.js`): un cambio en `solicitudes()` rompe dos clientes; de ahí el paso 4.
- **Sondeo**: `?sync=1` consulta las fuentes; usarlo solo en refresco manual para no gastar cuota de la API de GitHub.
