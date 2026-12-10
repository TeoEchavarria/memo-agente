# Referentes: de dónde sale cada idea

Este repo no inventa todo desde cero. Aquí queda registrado qué proyecto abierto se consultó, con qué licencia y
qué se tomó. Las versiones son las que se leyeron el 2026-12-10. Si algún día copiamos un archivo, irá en la
columna "Archivos adaptados" con su atribución en el encabezado.

| Proyecto | Licencia | Commit leído | Qué se tomó | Archivos adaptados |
|---|---|---|---|---|
| [mlflow/mlflow](https://github.com/mlflow/mlflow) | Apache-2.0 | `77080a31d6` | **Se usa tal cual**: imagen oficial del servidor y cliente `mlflow-skinny` para registrar corridas. | ninguno |
| [mlflow/mlflow `docker-compose/`](https://github.com/mlflow/mlflow/tree/master/docker-compose) | Apache-2.0 | `77080a31d6` | La idea del healthcheck. La receta completa (Postgres + almacén S3 + job de bucket) se descartó por peso. | ninguno (`compose/mlflow.yml` es propio) |
| [thekaveh/atlas](https://github.com/thekaveh/atlas) | Apache-2.0 | `35412bd1f5` | `docker-compose.yml` raíz que agrega fragmentos con `include:`; estructura de `AGENTS.md` (comandos, arquitectura, reglas). | ninguno |
| [kestra-io/kestra](https://github.com/kestra-io/kestra) | Apache-2.0 | `48947956d9` | Forma de la declaración YAML. No se usa su motor. | ninguno |

## Interfaz propia (por qué no se usa la de MLflow)

La interfaz de MLflow es un bundle de React ya compilado: no permite renombrar ni ocultar su menú, y solo el AI Gateway se apaga con
una variable (`MLFLOW_ENABLE_AI_GATEWAY`). El Assistant no tiene variable para ocultarlo. Por eso MLflow queda como almacén interno
(sin puertos publicados) y `ui/` es una página propia que lee su API REST por una lista blanca de endpoints.
Su organización y nombres se inspiran en el workspace de Databricks (conceptos y términos genéricos), sin copiar código, logo ni recursos.

## Formatos que se implementan (sin copiar código)
- **Databricks Asset Bundles** (jobs): esquema público de `resources.jobs` (`tasks`, `task_key`, `depends_on`, `run_if`, `schedule`,
  `run_job_task`, `condition_task`…), documentado en https://learn.microsoft.com/azure/databricks/dev-tools/bundles/resources y
  https://learn.microsoft.com/azure/databricks/dev-tools/bundles/job-task-types. Se implementó el **formato**, no la CLI (Databricks License).
- **Agent Skills** (`SKILL.md` con frontmatter `name` y `description`): formato abierto de skills para agentes.
- **MCP** (`mcp.json` con `mcpServers`): el formato estándar de Claude Code.
- Edición de YAML sin perder comentarios: `ruamel.yaml` (MIT).

## Lo que se leyó y se descartó

- **`sachua/mlflow-docker-compose`** (Apache-2.0): MySQL + MinIO e imagen base `python:3.11-slim-buster` (Debian sin soporte).
  Más pesado y más viejo de lo necesario.
- **Kestra como motor**: su Compose pide `user: root` y montar `/var/run/docker.sock`, lo contrario del aislamiento del agente
  (`cap_drop: ALL`, sin acceso al host).
- **Langfuse** (MIT salvo `ee/`): necesita ClickHouse, Redis, Postgres y almacén de objetos.
- **Plugin de Claude Code de MLflow** (`mlflow/claude_code`): su runtime ahora es un plugin del marketplace de Claude Code, y el agente
  corre `claude -p` con `--setting-sources ""`, que desactiva plugins y hooks. Por eso registramos las corridas desde la salida JSON
  de `claude -p` con el cliente de tracking.
- **`databricks/cli`**: su *Databricks License* solo permite usar el material junto con servicios de Databricks. No se copia código ni esquema.
- **`harrydevforlife/building-lakehouse`**: sin licencia, no hay permiso de copia.
- **Atlas completo**: 59 servicios; el agente corre en un PC de 8 GB.

## Mediciones propias (para quien quiera reproducirlas)

- MLflow `v3.18.1` con 4 workers y su ejecutor de jobs activo usa ~2,4 GB de RAM; con `--workers 1` y
  `MLFLOW_SERVER_ENABLE_JOB_EXECUTION=false`, ~370 MB. Con un límite de 1 GB y la configuración por defecto, el contenedor se reinicia en bucle.
- En macOS el puerto 5000 lo ocupa AirPlay Receiver (`localhost:5000` responde 403); por eso, cuando MLflow se publicaba, se usaba el 5050.
  Hoy no se publica.
