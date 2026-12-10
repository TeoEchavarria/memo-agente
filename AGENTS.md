# AGENTS.md

Guía para agentes de código (Claude Code, Codex…) y para personas que trabajan en este repo.

## Qué es
Agente local en Docker que trabaja la lista **CLAUDE** de Google Tasks. Lee las tareas por la API de Memo,
las resuelve con `claude -p` y reporta: *hecha*, *ya está*, *necesito contexto* o *necesita tu OK*.
Solo habla con la API de Memo por HTTP (`MEMO_URL`, `MEMO_TOKEN`); el servidor y las pantallas viven en otro repo (Memo).

## Comandos (`make help` los lista)
```bash
make test        # pytest
make una         # una corrida ahora (necesita .env y la sesión de Claude)
make politica    # muestra la política efectiva que sale de config/agente.yml
make up / down   # agente en Docker
make obs         # agente + MLflow (interno) + interfaz en http://localhost:8080
make demo        # corridas de ejemplo para ver la interfaz
make smoke       # prueba de seguridad de la interfaz
make logs
```

## Arquitectura
- `src/agente/corrida.py`: una corrida (tareas pendientes → triaje → trabajo → reporte).
- `src/agente/ejecutor.py`: arma y lanza `claude -p`, lee su JSON (`modelUsage`, `total_cost_usd`, `duration_ms`).
- `src/agente/observabilidad.py`: registra cada llamada como corrida de MLflow. **Opcional y a prueba de fallos**.
- `src/agente/config.py`: `Config` (entorno) y `Politica` (declaración en `config/agente.yml`).
- `config/agente.yml`: **la declaración**: herramientas, servidores MCP de solo lectura, comandos `bash`, topes locales.
- `src/agente/estado.py`: escribe `/work/conexiones.json` (solo booleanos) para el panel Connections.
- `compose/mlflow.yml`: fragmento del perfil `obs`, incluido desde `docker-compose.yml`. **MLflow no publica puertos**.
- `ui/`: interfaz de solo lectura (HTML + JS puro, sin build). `nginx/`: lista blanca de rutas; pone el token de Memo del lado del servidor.
- Horarios y tope de consumo viven en Memo (pantalla Claude → Ajustes), no aquí.

## Reglas
- `claude -p` siempre con `--strict-mcp-config --setting-sources ""`: sin ellos carga ~111 herramientas MCP y una tarea trivial cuesta ~60× más.
- Contar tokens con `modelUsage`, no con `usage` (subcuenta).
- La interfaz es de SOLO LECTURA: no añadas rutas de escritura en `nginx/`; ante cualquier cambio corre `make smoke`.
- Nunca guardes valores de credenciales en `conexiones.json`: solo booleanos.
- Nada que lance observabilidad puede romper una corrida: si MLflow no está, se omite.
- Cambios de permisos: solo en `config/agente.yml`; no ampliar `bash` ni MCP sin que el dueño lo pida.
- Repo público: nunca commitear `.env`, `config/mcp.json`, tokens ni datos personales. Revisar antes de cada push.
- Si copias o adaptas código de otro proyecto: comprueba su licencia, pon atribución en el archivo y añádelo a `NOTICE` y `docs/referentes.md`.

## Verificar un cambio
`make test` en verde → `docker compose config -q` → si tocaste `compose/`, `nginx/` o `ui/`: `make obs` y `make smoke`.
