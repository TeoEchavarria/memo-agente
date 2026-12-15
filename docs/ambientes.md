# Configurar los ambientes con un YAML (`.memo-agente.yml`)

El flujo de ambientes, las validaciones y los workflows de CI de un proyecto se pueden definir en **un archivo versionado dentro de uno de sus repos**.
**Ese archivo manda** sobre lo que se edite en la interfaz: en el panel *Environments* esos campos salen marcados `YAML` y con el interruptor bloqueado.

## Cómo se activa
1. *Projects → el proyecto → Environments → Set up*: elige **qué repo** del proyecto trae el archivo y su **ruta** (por defecto `.memo-agente.yml`).
   El archivo se lee de la **rama de entrada** de ese repo (la primera de su flujo), por la API de GitHub. Nunca del worktree del agente.
2. Si no existe, **Edit config** parte de una plantilla generada con tus ajustes actuales. *Propose change* abre un **PR** contra la rama de entrada; lo fusionas tú.
3. El agente lo relee en cada vuelta (≈3 min, con ETag casi no cuesta); *Refresh* en el panel lo lee ya.
Si el archivo se rompe, se **conserva la última versión buena** y el panel muestra los errores.

## Esquema (versión 1)
```yaml
version: 1
proyecto:                      # opcional
  talla_minima: s              # xs | s | m | l
  max_agentes: 2               # 1..8
  memoria: false
flujo:                         # cadena de ambientes, en orden. La 1.ª recibe los PR del agente; la última es producción.
  - ambiente: dev
    rama: dev                  # una rama para todos los repos, o por repo: {web: develop, api: main}
    auto_merge: true           # lo que llega aquí entra solo (en la 1.ª, tras validar el hilo; en las demás, la promoción desde la anterior)
    auto_validate: true        # el PR del agente cuenta como validado si pasan las comprobaciones (solo se mira el de la 1.ª)
    validar: ["ruff check ."]  # comandos extra para ENTRAR a este ambiente (hoy se aplican en el primero)
    pipelines:                 # workflows de GitHub Actions (necesitan `on: workflow_dispatch`)
      - workflow: ci.yml
        al: promover           # promover = requisito ANTES de entrar a este ambiente · merge = se lanza TRAS fusionar/promover (p. ej. un despliegue)
        requerido: true        # solo `promover`: si no pasó sobre el último commit de la rama de origen, no se promueve
        inputs: {env: staging} # opcional
        ref: ""                # opcional: otra rama
  - ambiente: prod
    rama: main
    autorizacion: persona      # siempre: producción nunca se fusiona ni se promueve sola
repos:
  web:                         # alias del repo dentro del proyecto
    validar: ["npm test"]      # comandos que corren en el worktree antes de entregar
validaciones:
  max_lineas: 1500             # 50..20000: tamaño máximo del diff
  archivos_prohibidos: ["migrations/*"]   # se SUMAN a los de siempre (.env, llaves, workflows, este archivo...)
```
- Lo que el YAML **no define** sigue siendo de los ajustes de la interfaz (se fusiona por campo).
- Los errores salen con la ruta del campo (`flujo[1].rama: invalid branch name`); un YAML mal formado, con línea y columna. Las claves desconocidas son un aviso.
- Máximo 6 ambientes, nombres únicos; los comandos `validar` ≤ 10 por repo.

## Pipelines (GitHub Actions)
- **Requisito para promover** (`al: promover`, `requerido: true`): *Promote* se **deshabilita** con el motivo mientras el workflow corre, falló o pasó sobre un commit viejo
  (`Waiting for ci.yml`, `ci.yml failed on dev`…). Cada ambiente muestra el último resultado de sus workflows y un botón *run*.
- **Tras fusionar** (`al: merge`): al entrar un PR (o una promoción) a ese ambiente se lanza el workflow y queda anotado en el hilo.
- La cascada del auto-merge **se detiene** si falta un requisito y lo dice en el hilo.
- Hace falta un token con permiso `workflow` y acceso de escritura al repo; si falta, el error lo dice con esas palabras.
- Solo se pueden lanzar a mano los workflows que **están en la configuración** del proyecto.

## Seguridad
- El agente **no puede modificar** `.memo-agente.yml` (está entre los archivos prohibidos de la validación) ni sus patrones `archivos_prohibidos` se pueden quitar.
- Producción (la última rama de una cadena de varias) **nunca** se fusiona ni se promueve sola, diga lo que diga el archivo (se avisa al leerlo).
- Quien pueda empujar a la rama de entrada del repo controla los comandos `validar`, que corren en la máquina del agente con el entorno limpio de secretos:
  protege esa rama y revisa los PR que tocan el archivo (la interfaz solo los propone, nunca los fusiona).
