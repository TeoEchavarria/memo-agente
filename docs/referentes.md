# Referentes: de dónde sale cada idea

Este repo no inventa todo desde cero. Aquí queda registrado qué proyecto abierto se consultó, con qué licencia y
qué se tomó. Las versiones son las que se leyeron el 2026-12-10. Si algún día copiamos un archivo, irá en la
columna "Archivos adaptados" con su atribución en el encabezado.

| Proyecto | Licencia | Commit leído | Qué se tomó | Archivos adaptados |
|---|---|---|---|---|
| [thekaveh/atlas](https://github.com/thekaveh/atlas) | Apache-2.0 | `35412bd1f5` | `docker-compose.yml` raíz que agrega fragmentos con `include:`; estructura de `AGENTS.md` (comandos, arquitectura, reglas). | ninguno |
| [kestra-io/kestra](https://github.com/kestra-io/kestra) | Apache-2.0 | `48947956d9` | Forma de la declaración YAML. No se usa su motor. | ninguno |

## Interfaz propia

La interfaz (`ui/`) es una página propia con la estructura del workspace de Azure Databricks (conceptos y términos genéricos), sin copiar
código, logo ni recursos. MLflow se usó en una etapa anterior (como almacén de corridas) y **se eliminó**: los runs y el costo salen del
estado interno del worker (`/work/jobs-estado.json`). Queda en el historial de git.

### Flows (el mapa del programa)
Ideas, sin copiar código ni recursos; el lienzo y el trazado (`ui/flows.js`) son propios y sin librerías.
- **Modelo C4** (https://c4model.com): niveles de zoom. El mapa general se queda simple y solo se amplía el elemento que se pide.
- **ELK / grafos compuestos** (https://reactflow.dev/examples/layout/elkjs): un paso abierto es un contenedor que toma el tamaño de lo que tiene dentro, en su sitio.
- **Mermaid** (sintaxis `flowchart`): se escribe como texto en los tickets, porque GitHub lo dibuja solo. No se incluye la librería.

### El lienzo y las pantallas de Jobs
Se miraron capturas de la documentación pública de Microsoft Learn (2026-12-26). Todo lo dibujado es propio (`ui/canvas.js`, `ui/styles.css`): ni iconos, ni logos, ni código suyo.
- **Dagster** (grafo de assets con cientos de nodos, https://dagster.io/blog/scaling-dag-visualization) y **modelo C4** (niveles de detalle): grupos que se abren en vez de dibujar todo, y buscar para llegar. Solo la idea.
- **Azure Logic Apps** (diseñador e historial de ejecuciones, https://learn.microsoft.com/azure/logic-apps/view-workflow-status-run-history): tarjeta con icono de color según el tipo,
  insignia de estado con duración en la esquina, flechas en ángulo recto, **+** sobre la flecha para insertar un paso y panel lateral con el detalle de lo elegido.
- **Databricks Jobs** (https://learn.microsoft.com/azure/databricks/jobs/monitor): detalle de un run en *Graph · Timeline · List*, y la matriz de runs (barra de duración arriba, un cuadro por task debajo, lo fallido rayado).

## Formatos que se implementan (sin copiar código)
- **Databricks Asset Bundles** (jobs): esquema público de `resources.jobs` (`tasks`, `task_key`, `depends_on`, `run_if`, `schedule`,
  `run_job_task`, `condition_task`…), documentado en https://learn.microsoft.com/azure/databricks/dev-tools/bundles/resources y
  https://learn.microsoft.com/azure/databricks/dev-tools/bundles/job-task-types. Se implementó el **formato**, no la CLI (Databricks License).
- **Agent Skills** (`SKILL.md` con frontmatter `name` y `description`): formato abierto de skills para agentes.
- **MCP** (`mcp.json` con `mcpServers`): el formato estándar de Claude Code.
- Edición de YAML sin perder comentarios: `ruamel.yaml` (MIT).

## Lo que se leyó y se descartó

- **Kestra como motor**: su Compose pide `user: root` y montar `/var/run/docker.sock`, lo contrario del aislamiento del agente
  (`cap_drop: ALL`, sin acceso al host).
- **Langfuse** (MIT salvo `ee/`): necesita ClickHouse, Redis, Postgres y almacén de objetos.
- **`databricks/cli`**: su *Databricks License* solo permite usar el material junto con servicios de Databricks. No se copia código ni esquema.
- **`harrydevforlife/building-lakehouse`**: sin licencia, no hay permiso de copia.
- **Atlas completo**: 59 servicios; el agente corre en un PC de 8 GB.
