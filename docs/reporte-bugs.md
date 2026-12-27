# Reporte de bugs desde la interfaz

Botón discreto (icono de bicho) arriba a la derecha → panel lateral.

## En tres pasos
1. **`Alt+B`** (o el botón). El foco ya está en el único campo obligatorio: qué pasó.
2. Escribe **una frase**. Si quieres, pega una captura en cualquier parte del panel.
3. **Enter**. Se crea el issue con el título `[proyecto] #s …` y la etiqueta `bug-report`.

El panel dice siempre qué se va a adjuntar: la pantalla, las peticiones **que fallaron**, los errores de la página y las capturas.

## Parecidos mientras escribes
Tras 600 ms sin teclear compara con los issues **abiertos** del repo (`BUGS_REPO`, por defecto este proyecto).
- Muy parecido (puntaje ≥ 0,6, o texto parecido en un 60 % o más): aparece «Is it #123?». Un clic publica un comentario con tu caso y un 👍; hay 4 segundos para deshacerlo, y cerrar el panel también lo cancela.
- Parecido (≥ 0,30): solo un enlace.
- Si pulsas Enter antes de que termine la comparación, se compara primero. Con uno muy parecido se detiene **una vez** para que elijas; el siguiente Enter crea el reporte nuevo.

## Detalles opcionales («+ details»)
- Qué esperabas, título propio y una segunda captura de cómo llegaste ahí. Se reducen a 1600 px en el navegador; máximo 2 MB cada una.
- **Peticiones** (las últimas 60): todas · solo las que fallaron (por defecto) · ninguna · elegir una a una. Solo viajan método, ruta (sin query), estado y duración. Nunca cabeceras, cuerpos ni tokens.
- **Errores de la página** (los últimos 20): mensaje recortado a 300 caracteres y `archivo:línea`. Nunca los objetos. El servidor oculta correos, direcciones y textos con forma de token. Se pueden quitar.
- La **versión** es el commit con el que se construyó la imagen: la pone `make` (`VERSION`); con `docker compose` a secas queda vacía.

El issue lleva además un comentario HTML (`memo-bug`) con la pantalla y las peticiones fallidas, que sirve para detectar duplicados después.

## Cómo se decide el parecido (`src/agente/bugs.py`)
Embedding barato y gratuito, sin modelo ni dependencias: palabras + pares de palabras + 4-gramas de caracteres (toleran erratas y plurales), con hashing a 4096 dimensiones, pesos IDF sobre los issues abiertos y coseno. Puntaje = 0,6 texto + 0,3 peticiones fallidas en común + 0,1 misma pantalla; por debajo de 0,30 no se ofrece. Una petición fallida idéntica en la misma pantalla basta por sí sola. Es **léxico**: no entiende sinónimos («se queda en blanco» ≠ «no carga» si no comparten palabras); si hace falta, el siguiente paso es un modelo de embeddings local.

## Privacidad
- Si el repo es público, **todo lo que adjuntes es público**: el panel lo avisa. Las capturas se guardan en la rama `bug-evidence` del repo (GitHub no tiene API para subir imágenes a un issue).
- Los `@usuario` del texto se neutralizan para no avisar a nadie.
- Los issues y comentarios los publica la cuenta del token de GitHub guardado (Connections o `GITHUB_TOKEN`): necesita Issues RW y Contents RW en ese repo.

## Pruebas
`tests/test_bugs.py` (parecido, sanitizado, GitHub falso, HTTP) · `node scripts/bugs_jsdom.js` (panel, con jsdom) · `make smoke` (cabecera y rutas).
