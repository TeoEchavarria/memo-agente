# Vigía: app móvil (Android)

App de **seguimiento y ejecución**, no de creación: ver qué te pide el agente y contestarle, ver los PR por revisar, por fusionar, próximos y
fusionados, y lanzar jobs. Código en `android/` (Kotlin + Compose).

```
App ──https──▶ Memo (Vercel, /api/movil) ◀──https── puente (Docker) ──▶ ajustes (red interna de Docker)
```

El equipo no se expone: no hay túnel ni puertos publicados. El servicio `puente` **llama** a Memo, deja una foto del estado y recoge órdenes.

## Montaje
1. Memo desplegado con `backend/app/routers/movil.py` y `MEMO_TOKEN` definido.
2. En el equipo del agente: `MEMO_URL` y `MEMO_TOKEN` en `.env` (o en Connections) y `make movil`. En modo equipo, también `AJUSTES_TOKEN`.
3. `cd android && ./gradlew assembleDebug` (JDK 17 y SDK 35) → `app/build/outputs/apk/debug/app-debug.apk`.
4. En la app: dirección de Memo y el mismo token.

## Qué puede hacer
Lista cerrada en `src/agente/puente.py` (Memo la valida también): correr un job existente, contestar, aprobar, rechazar, validar o pedir cambios
en una solicitud, mandarla al agente, leer su hilo y refrescar. **No** fusiona PR (abre GitHub), no edita jobs ni archivos y no toca credenciales.
Validar sigue las reglas del proyecto: con `auto_merge`, el PR puede fusionarse.

## Comportamiento
- Con la app abierta el puente llama cada 4 s; en reposo, cada 30 s. La primera orden puede tardar hasta 30 s.
- Una orden que nadie recoge en 5 minutos vence y no se ejecuta después. Cada orden se entrega una sola vez.
- Con el equipo apagado se ve la última foto y los botones quedan desactivados.
- Los avisos los mira Android cada 15 min aproximadamente (sin Firebase).
- En Memo queda la última foto (títulos, preguntas, enlaces de PR, runs) y las órdenes durante un día.
