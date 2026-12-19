# Reporte de bugs desde la interfaz

Botón discreto (icono de bicho) arriba a la derecha → panel lateral.

## Qué pide
- **Qué encontraste** y **qué esperabas** (obligatorios) y un título opcional.
- **Captura del problema** y **captura de cómo llegaste ahí**: se elige un archivo o se pega (Ctrl/⌘+V) con el recuadro seleccionado. Se reducen a 1600 px en el navegador; máximo 2 MB cada una.
- **Peticiones** que hizo la página (las últimas 60): todas · solo las que fallaron · ninguna · elegir una a una. Solo viajan método, ruta (sin query), estado y duración. Nunca cabeceras, cuerpos ni tokens.

## Qué pasa al enviar
1. «Check for similar reports» compara con los issues **abiertos** del repo (`BUGS_REPO`, por defecto este proyecto). **Todavía no se envió nada.**
2. Si hay parecidos: «It's the same» publica un comentario con tu caso y un 👍 al issue (así sube en votos); «None of these» crea uno nuevo. Sin parecidos: «Create issue».
3. El issue nuevo lleva la etiqueta `bug-report`, las capturas enlazadas y un comentario HTML (`memo-bug`) con la pantalla y las peticiones fallidas, que sirve para detectar duplicados después.

## Cómo se decide el parecido (`src/agente/bugs.py`)
Embedding barato y gratuito, sin modelo ni dependencias: palabras + pares de palabras + 4-gramas de caracteres (toleran erratas y plurales), con hashing a 4096 dimensiones, pesos IDF sobre los issues abiertos y coseno. Puntaje = 0,6 texto + 0,3 peticiones fallidas en común + 0,1 misma pantalla; por debajo de 0,30 no se ofrece. Una petición fallida idéntica en la misma pantalla basta por sí sola. Es **léxico**: no entiende sinónimos («se queda en blanco» ≠ «no carga» si no comparten palabras); si hace falta, el siguiente paso es un modelo de embeddings local.

## Privacidad
- Si el repo es público, **todo lo que adjuntes es público**: el panel lo avisa. Las capturas se guardan en la rama `bug-evidence` del repo (GitHub no tiene API para subir imágenes a un issue).
- Los `@usuario` del texto se neutralizan para no avisar a nadie.
- Los issues y comentarios los publica la cuenta del token de GitHub guardado (Connections o `GITHUB_TOKEN`): necesita Issues RW y Contents RW en ese repo.

## Pruebas
`tests/test_bugs.py` (parecido, sanitizado, GitHub falso, HTTP) · `node scripts/bugs_jsdom.js` (panel, con jsdom) · `make smoke` (cabecera y rutas).
