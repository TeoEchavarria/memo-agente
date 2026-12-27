# B1 · Reporte de bugs: flujo mínimo de captura

> Implementada (ver `docs/reporte-bugs.md`); el atajo quedó en `Alt+B` porque `Ctrl+Shift+B` choca con Chrome. Parte de la Épica B. Fuera de alcance: implementación e integración con VS Code (A2).

## Problema
Hoy hay dos caminos y los dos piden demasiado:
- **Google Tasks / interfaz de tareas**: escribir a mano `[proyecto] #talla título` y el contexto en las notas.
- **Panel de bugs** (`ui/bugs.js`, ver `docs/reporte-bugs.md`): ya captura solo las peticiones (`ui/capture.js`) y la pantalla,
  pero pide dos textos obligatorios (*qué encontraste* y *qué esperabas*), dos capturas opcionales, elegir peticiones y después
  pasar por «Check for similar reports». Son unas 6–8 interacciones, bastante más de 10 segundos.

Criterio de hecho: **reportar en < 10 s, con contexto suficiente para que el agente lo reproduzca.**

## Flujo propuesto (3 interacciones)
1. **Atajo** `Ctrl/⌘+Shift+B` (o el botón del bicho). Abre el panel con todo el contexto ya capturado y el foco en un único campo.
2. **Una frase**: «qué pasó». *Qué esperabas* deja de ser obligatorio (pasa a un «+ detalles» plegado). `Ctrl/⌘+V` pega una
   captura en cualquier momento; si no se pega, se ofrece una captura automática de la pantalla actual.
3. **`Enter`** envía. La búsqueda de parecidos corre **mientras se escribe** (con *debounce*); si hay uno muy cercano
   (puntaje ≥ 0,6) aparece como chip «¿Es #123?» y `Enter` sobre él suma el voto en vez de crear. Si no, crea el issue.

Sin parecidos ni capturas: atajo → frase → Enter. Unos 5–8 s.

## Qué se captura solo
| Dato | De dónde | Ya existe |
|---|---|---|
| Pantalla / ruta (`#/…`) | `location.hash` | sí (`page`) |
| Peticiones recientes (método, ruta sin query, estado, ms) | `NET_LOG` en `ui/capture.js` | sí; por defecto **solo las fallidas** |
| Errores de consola recientes (mensaje + primer marco de pila, sin datos) | nuevo: `window.onerror` y `unhandledrejection` en `capture.js` | no |
| Versión de la interfaz/agente (commit corto) y ambiente (`dev`/`prod`) | nuevo: `GET /api/settings/bugs/config` devuelve `version` y `env` | no |
| Proyecto | proyecto activo en la interfaz; si no, `BUGS_REPO` | parcial |
| Navegador y tamaño de ventana | `navigator.userAgent`, `innerWidth×innerHeight` | no |
| Selección de texto en la página (si la hay) | `getSelection()` al abrir el panel | no |
| Captura de pantalla | pegada por el usuario; opcional automática | parcial (solo pegada/archivo) |

## Qué se pregunta
- **Obligatorio**: una frase «qué pasó» (pasa a ser también el título si tiene ≤ 100 caracteres).
- **Opcional, plegado**: qué esperabas, captura de «cómo llegaste ahí», elegir peticiones una a una.
- **Talla**: no se pregunta. Se pone `#s` por defecto y el triaje del agente la corrige. El título queda
  `[proyecto] #s <frase>` sin que el usuario lo escriba.

## Plantilla del issue
```
[proyecto] #s <frase>

**Qué pasó:** <frase>
**Qué esperaba:** <texto o «—»>
**Pantalla:** #/ruta · **Versión:** abc1234 (dev) · **Navegador:** …
**Peticiones fallidas:** POST /api/x → 500 (120 ms) …
**Errores de consola:** TypeError: … (app.js:120)
<!-- memo-bug {…} -->   ← firma actual para detectar duplicados
```

## Qué se debería cambiar (orden sugerido)
1. `ui/capture.js`: registrar errores de consola (últimos 20, sin argumentos con objetos) junto a `NET_LOG`.
2. `src/agente/ajustes.py` (`/bugs/config`, `_reporte_bugs`): exponer `version`/`env`; aceptar `console`, `ua`, `viewport`,
   `selection`, y permitir `expected` vacío.
3. `src/agente/bugs.py` (`validar`, `titulo_de`, `cuerpo_issue`, `cuerpo_comentario`): `expected` opcional, título
   `[proyecto] #s …`, nuevas secciones de la plantilla.
4. `ui/bugs.js`: atajo `Ctrl/⌘+Shift+B`, formulario de un campo con «+ detalles», peticiones «solo fallidas» por defecto,
   parecidos en vivo con chip y envío con `Enter`.
5. `tests/test_bugs.py` y `scripts/bugs_jsdom.js`: casos para `expected` vacío, título con etiquetas, atajo y chip.
6. `docs/reporte-bugs.md`: actualizar al flujo nuevo.

## Riesgos
- **Privacidad**: errores de consola y selección pueden traer datos personales o tokens. Filtrar (mismo saneo que los
  `@usuario`, recortar a 300 caracteres, nada de objetos) y avisar en el panel si el repo es público.
- **Parecidos en vivo**: llamar a `/bugs/similar` en cada pausa carga la API de GitHub; usar la caché de issues abiertos
  que ya existe en `ajustes.py` y *debounce* ≥ 600 ms.
- **Atajo**: `Ctrl+Shift+B` puede chocar con el navegador (barra de favoritos en Chrome). Alternativa: `Alt+B` o `?` → `b`.
- **Menos texto = peor reproducción**: con una sola frase, el contexto automático (peticiones fallidas, consola, versión)
  es lo que permite reproducir; si no hay nada fallido, el agente debería pedir pasos con `espera_usuario`.
- **Votos por error**: `Enter` sobre el chip suma voto; exigir puntaje alto para mostrarlo y dejar deshacer unos segundos.
