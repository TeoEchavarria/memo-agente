# Propuesta A3 · Extensión de VS Code: autenticación y empaquetado

> Solo propuesta, sin código. Sigue a A1 (`vscode-plugin.md`) y A2 (`vscode-mvp.md`).
> Fuera de alcance: autenticación de equipos (épica C, C5).

## Punto de partida (lo que hay hoy en `dev`)

- `ajustes` (`src/agente/ajustes.py`, `_atender`) se defiende con **Host permitido** (`localhost`, `127.0.0.1`,
  `[::1]`, `ajustes` + `UI_HOSTS`), **Origin = Host** y la cabecera `X-Requested-With: memo-agente` en toda escritura.
- El puerto queda en `127.0.0.1:8080` (`docker-compose.yml`, `UI_BIND`).
- Ya existe un **token de servicio**: `AJUSTES_TOKEN` (`_token_servicio`, `Authorization: Bearer …`, comparación en
  tiempo constante). Hoy solo cuenta en modo equipo y da rol `dev`.
- El modo equipo usa cookie de sesión tras login con GitHub (épica C): no aplica a la extensión en esta fase.

## Decisión recomendada

### 1. Dónde se guarda cada cosa

| Dato | Dónde | Por qué |
|---|---|---|
| URL del servidor | ajuste `memo.url` (settings), por defecto `http://localhost:8080/api/settings` | No es secreto; se puede poner por workspace y sincronizar. |
| Proyecto por defecto | ajuste `memo.project` | Igual que la URL. |
| Token | `context.secrets` (**SecretStorage**), clave `memo.token:<url>` | Lo cifra el llavero del sistema (Keychain, Credential Manager, libsecret); no se sincroniza ni queda en `settings.json`. Una clave por URL permite tener local y remoto a la vez. |

- La extensión manda `Authorization: Bearer <token>` **solo si hay token** para esa URL. En local (`localhost`) sigue
  funcionando sin token, como hoy.
- Si la URL no es `localhost`/`127.0.0.1` y no es `https://`, la extensión avisa y no envía el token.

### 2. Lado servidor (cambio mínimo)

Reutilizar `AJUSTES_TOKEN` en vez de inventar otro: si está definido **y** la petición no llega desde `localhost`,
`ajustes` exige el Bearer también fuera del modo equipo. Con eso se puede exponer `ajustes` (vía túnel o
`UI_BIND` + `UI_HOSTS`) sin abrir la escritura de credenciales. Un único token, rol `dev`; nada de usuarios (eso es C5).

### 3. Primera configuración (lo que hace la persona una vez)

1. **Local (mismo equipo que el agente):** instalar la extensión. Nada más: `memo.url` ya apunta a `localhost:8080`.
2. **Remoto (agente en el PC auxiliar):**
   1. En el PC del agente: generar un token (`python -c "import secrets;print(secrets.token_urlsafe(32))"`),
      ponerlo en `.env` como `AJUSTES_TOKEN`, añadir el nombre del host a `UI_HOSTS` y exponerlo por
      túnel (Tailscale/SSH; recomendado) o `UI_BIND=0.0.0.0` detrás de HTTPS. `docker compose up -d`.
   2. En VS Code: comando **`Memo: Configurar servidor`** → pide la URL (se guarda en `memo.url`) y el token
      (input con `password: true`, se guarda en SecretStorage). Prueba `GET /health` y una ruta protegida y dice
      «Conectado» o el error (401 = token, 403 = Host).

### 4. Rotación del token

1. Generar uno nuevo y cambiar `AJUSTES_TOKEN` en `.env`; `docker compose up -d` (el viejo deja de valer al instante).
2. En VS Code: **`Memo: Configurar servidor`** (o `Memo: Cambiar token`) y pegar el nuevo; sobrescribe el secreto.
3. Ante un **401**, la extensión muestra «Token rechazado» con botón *Cambiar token*; no reintenta en bucle.
4. **`Memo: Olvidar token`** borra el secreto (`secrets.delete`). Si el token se filtró: rotar ya (paso 1); no hay lista
   de revocación, cambiarlo es revocarlo.

### 5. Distribución y actualización

- **Ahora: `.vsix`** construido con `npx @vscode/vsce package` y adjunto a un **GitHub Release** del repo
  (etiqueta `vscode-v0.x.y`). Instalar: *Extensions → … → Install from VSIX* o `code --install-extension memo-*.vsix`.
- **Actualizar:** subir `version` en `package.json`, nuevo Release, reinstalar el `.vsix` (VS Code lo reemplaza; ajustes y
  secretos se conservan). Opcional barato: al arrancar, la extensión consulta el último Release y avisa
  «Hay versión nueva» con enlace; no se autoinstala.
- **Más adelante:** Open VSX / Marketplace solo si la usa gente fuera del equipo (ver descartes).

## Alternativas descartadas

| Alternativa | Motivo |
|---|---|
| Token en `settings.json` (`memo.token`) | Texto plano, se sincroniza con Settings Sync y acaba en repos si es ajuste de workspace. |
| Variable de entorno en el equipo del desarrollador | No hay UI para rotarla, no funciona igual en Remote/WSL y queda en el entorno de todos los procesos. |
| Login con GitHub (`vscode.authentication`) + cookie de sesión | Es lo correcto para equipos, pero depende de C5 y del modo equipo; para una persona sobra. |
| Token nuevo propio de la extensión (`UI_TOKEN`) | Duplica `AJUSTES_TOKEN`, que ya existe con la comparación segura hecha. |
| Publicar ya en el Marketplace | Exige cuenta de publisher en Azure DevOps y PAT, revisión pública y que la extensión sea usable por terceros; hoy solo sirve con un agente propio. Coste sin beneficio. |
| Open VSX ya | Mismo motivo; tiene sentido solo para usuarios de VSCodium/Cursor, cuando los haya. |
| Repo/CI de publicación automática | Fuera de tamaño S; un Release manual basta mientras haya pocas versiones. |

## Qué se debería cambiar (en orden)

1. **Servidor** – `src/agente/ajustes.py`, `_atender`: si `AJUSTES_TOKEN` está definido y la petición no viene de
   `localhost`/`127.0.0.1`/`[::1]`, exigir `_token_servicio()` (401 si falta). Tests en `tests/` (local sin token = 200;
   remoto sin token = 401; remoto con token = 200; token malo = 401).
2. **Docs/config** – `ejemplo.env`: documentar `AJUSTES_TOKEN` junto a `UI_BIND`/`UI_HOSTS`; `README.md`: sección
   «Usar desde VS Code (remoto)» con los pasos de arriba.
3. **Extensión** (carpeta `vscode/` de A2): `package.json` (ajustes `memo.url`, `memo.project`; comandos
   `memo.configure`, `memo.changeToken`, `memo.forgetToken`), `src/api.ts` (lee el secreto por URL, añade Bearer, maneja
   401/403), `src/config.ts` (flujo de primera configuración).
4. **Empaquetado** – `vscode/.vscodeignore`, script `npm run package` (`vsce package`), y `Makefile`: objetivo
   `vsix`. Release manual en GitHub con el `.vsix`.

## Riesgos

- **Exponer `ajustes` sin HTTPS** filtra el token: recomendar túnel; la extensión se niega a mandar el token por `http`
  remoto.
- **Token único con rol `dev`**: quien lo tenga puede todo lo que `dev` puede; no hay trazabilidad por persona (C5).
- **Cambiar `_atender` puede romper la web** si se accede por un `UI_HOSTS` remoto sin token: la web no manda Bearer.
  Mitigar: aplicar la regla solo a peticiones sin cookie de sesión válida, o documentar que remoto = modo equipo.
- **`.vsix` no se actualiza solo**: versiones viejas en uso; el aviso de versión nueva lo mitiga.
- **SecretStorage en Linux sin llavero** (servidores, algunos WSL) puede caer a almacenamiento débil o fallar: mostrar
  el error y documentarlo.
