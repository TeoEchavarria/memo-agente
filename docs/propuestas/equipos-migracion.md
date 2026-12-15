# Propuesta C7 · Equipos: migración individual → equipo y despliegue

> Solo propuesta, no hay código. Depende de C1 (`equipos.json`), C2 (`owner` del ticket), C3 (`yo`, ámbitos),
> C5 (roles y login) y C6 (presupuesto por equipo). Fuera de alcance: infraestructura concreta (proveedor, DNS, TLS).

## Situación de hoy

- Cada persona corre `docker compose up` en su máquina, con su `MEMO_TOKEN`, su `GITHUB_TOKEN` (fine-grained, personal)
  y su sesión de `claude` (volumen `sesion`).
- Su estado vive en volúmenes locales: `datos:/work` (hilos en `/work/hilos/<proyecto>/<hilo>.jsonl`, `jobs-estado.json`,
  espacios de trabajo, `costes.jsonl`) y `ajustes:/ajustes` (fuentes, proyectos, horarios).
- Los PR salen con el token de esa persona: GitHub los muestra como abiertos por ella.

## Decisión de despliegue (recomendación)

| Opción | A favor | En contra |
|---|---|---|
| **A. Un agente compartido por equipo (servidor) + token bot** ✅ | Una sola cola, un solo presupuesto (C6), candados reales entre tareas (`candados.py`), hilos y vista del líder (C4) sobre los mismos datos, nadie depende de que su PC esté encendido | Un punto único de fallo; el token bot es un secreto de alto valor; hay que decir explícitamente quién pidió cada PR |
| B. Un agente por persona + tokens personales | Cero cambios; autoría nativa en GitHub | Dos agentes pueden tomar el mismo ticket; presupuesto y vista del líder fragmentados; hilos repartidos por máquinas |

**Recomendación: A.** Un agente por equipo (o uno para varios equipos si comparten presupuesto, C6), corriendo como servicio.

### Token bot y autoría de los PR

- GitHub: **GitHub App** del equipo (preferida; tokens de 1 h, permisos por repo: Contents RW, Pull requests RW,
  Issues RW, Projects RW, Metadata R). Si no se puede, una cuenta máquina con token fine-grained. Nunca tokens personales en el servidor.
- Claude: una sola sesión/clave del equipo en el servidor; el gasto se imputa por equipo (C6) y por `owner` en `costes.jsonl`.
- **Quién lo pidió** (el PR lo abre el bot, así que se dice de tres formas):
  1. Cuerpo del PR: línea `Pedido por: @<owner>` (owner de C2; si es `null`, `Pedido por: leads de <equipo>`) y enlace al ticket.
  2. Revisores: se pide revisión al `owner` y, si su rol no valida (C2), a los `lead`.
  3. Commits: trailer `Requested-by: <login> <id+login@users.noreply.github.com>` además del `Co-Authored-By` actual.
     El autor git sigue siendo el bot; no se suplanta a nadie.

## Fases

| Fase | Qué se hace | Criterio de salida |
|---|---|---|
| **0. Preparar** (sin cambio visible) | Se mergean C1–C6 con `equipos.json` vacío: todo se comporta como hoy. Se añade `exportar`/`importar` de datos y el campo `Pedido por` en los PR | Tests verdes; un agente individual sin `equipos.json` se comporta exactamente igual |
| **1. Servidor en sombra** | Se levanta el agente compartido con el token bot, leyendo las mismas fuentes **en solo lectura** (`AGENTE_MODO=sombra`: triaje sí, sin trabajo ni comentarios) | Una semana sin errores de sincronización; los `owner` y equipos resueltos coinciden con lo esperado |
| **2. Migrar personas una a una** | Cada persona: `exportar` en su máquina → `importar` en el servidor (hilos con prefijo de proyecto, sin pisar) → apaga su agente o lo pasa a `AGENTE_MODO=personal` (solo proyectos sin equipos) | Sus hilos aparecen en la web del servidor con el mismo `id`; un ticket nuevo suyo sale como PR del bot con `Pedido por: @ella` |
| **3. Equipo completo** | Se activa el login (C5) y el presupuesto por equipo (C6); se revocan los `GITHUB_TOKEN` personales de los repos del equipo | Ningún PR del equipo abierto con token personal en 2 semanas; consumo dentro del presupuesto |
| **4. Limpieza** | Se retira la ruta individual para proyectos con equipo (el agente local rechaza tickets de proyectos con `equipos`) | Documentación y README actualizados; `ejemplo.env` con la variante servidor |

**Vuelta atrás** en cualquier fase: apagar el servidor y volver a encender los agentes locales; los datos exportados no se borran.

## Conservar los hilos (criterio de hecho)

- Formato de exportación: un `.tar.gz` con `hilos/`, `jobs-estado.json` (solo las tareas abiertas), `ajustes/proyectos*.json`
  y `costes.jsonl`. Sin `.env`, sin sesión de Claude, sin tokens.
- Al importar: los hilos de solicitud (`<proyecto>/<id>.jsonl`) se copian si no existen; si existen (dos personas con el mismo
  ticket) se **intercalan por `t`** sin duplicar líneas idénticas. El hilo `universal` se fusiona igual.
- Cada línea importada gana `"origen": "<login>"` para saber de qué máquina vino; `de` no se cambia.
- Los ids de tarea son los de la fuente (GitHub Projects/Google Tasks), así que el servidor reconoce el hilo al volver a ver el ticket.

## Qué se debería cambiar (en orden)

1. `src/agente/hilos.py`: `exportar(raiz) -> bytes` e `importar(raiz, tar, origen)` con la fusión por `t`.
2. `src/agente/__main__.py`: subcomandos `--exportar <archivo>` y `--importar <archivo> --origen <login>`.
3. `src/agente/config.py`: `AGENTE_MODO` (`personal` | `sombra` | `equipo`) y `GITHUB_APP_ID`/`GITHUB_APP_KEY_FILE` (ruta, no valor).
4. `src/agente/github.py`: obtener token de instalación de la App (caché < 1 h) si hay App; si no, `GITHUB_TOKEN` como hoy.
5. `src/agente/entrega.py`: en `abrir_pr`, línea `Pedido por`, revisores (owner/leads) y trailer `Requested-by`.
6. `src/agente/corrida.py`: respetar `AGENTE_MODO` (sombra = solo triaje; personal = salta proyectos con equipos).
7. `docker-compose.yml` / `ejemplo.env`: variante servidor documentada (sin valores reales). `README.md`: guía de migración.
8. Tests: `tests/test_hilos.py` (export/import, fusión, idempotencia), `tests/test_entrega.py` (cuerpo y revisores), modo sombra.

## Riesgos

- **Token bot comprometido** = acceso a todos los repos del equipo → GitHub App con permisos mínimos por repo y tokens de 1 h;
  la clave como archivo montado, nunca en el repo.
- **Doble trabajo durante la fase 2** (agente local y servidor toman el mismo ticket) → el local en `personal` salta proyectos
  con equipos; los candados del servidor solo protegen dentro del servidor.
- **Atribución débil**: GitHub mostrará al bot como autor; si el cuerpo/trailer falla, se pierde quién lo pidió → test obligatorio.
- **Punto único de fallo** → la vuelta atrás a agentes locales sigue disponible hasta la fase 4.
- **Fusión de hilos** con relojes distintos entre máquinas puede desordenar algunas líneas; aceptable (son registros, no estado).
- **Privacidad**: en el servidor, los hilos personales quedan visibles para el equipo → los proyectos sin equipos no se importan
  salvo que la persona lo pida.
