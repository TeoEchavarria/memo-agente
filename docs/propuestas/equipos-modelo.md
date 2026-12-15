# Propuesta C1 · Equipos: personas, equipos, pertenencia y rol

> Solo propuesta, no hay código. Fuera de alcance: login, permisos (C5) y vista del líder (C4).

## Resumen

- **Persona** = un login de GitHub (único, en minúsculas). Es la identidad; el nombre es solo para mostrar.
- **Equipo** = un id corto + nombre + lista de miembros. Vive en `/ajustes/equipos.json` (al lado de `proyectos.json`).
- **Pertenencia** = `(persona, equipo, rol)`, con rol `lead | dev | viewer`. Se guarda dentro de cada equipo.
  Una persona puede estar en varios equipos, con un rol distinto en cada uno.
- **Proyecto ↔ equipo(s)** = nuevo campo `equipos: [ids]` en cada proyecto de `proyectos.json`.
  Lista vacía (o ausente) = proyecto personal, como hoy: así no se rompe nada de lo existente.

La relación proyecto→equipo se guarda en el **proyecto** (no en el equipo) porque el proyecto ya es la unidad que se edita
en *Ajustes → Proyectos* y la que resuelve `proyectos.resolver()` al leer `[proyecto]` en el título de la tarea.

## Esquema (`/ajustes/equipos.json`)

```json
{
  "version": 1,
  "personas": [
    { "login": "teoechavarria", "nombre": "Teo" },
    { "login": "ana-dev",       "nombre": "Ana" },
    { "login": "luis-qa",       "nombre": "Luis" }
  ],
  "equipos": [
    {
      "id": "plataforma",
      "nombre": "Plataforma",
      "miembros": [
        { "login": "teoechavarria", "rol": "lead" },
        { "login": "ana-dev",       "rol": "dev" }
      ]
    },
    {
      "id": "movil",
      "nombre": "App móvil",
      "miembros": [
        { "login": "ana-dev",  "rol": "lead" },
        { "login": "luis-qa",  "rol": "viewer" }
      ]
    }
  ]
}
```

Y en `/ajustes/proyectos.json`, cada proyecto suma un campo:

```json
{ "id": "memo-agente", "repos": [ { "repo": "TeoEchavarria/memo-agente", "rama_base": "dev" } ], "equipos": ["plataforma"] }
{ "id": "fime",        "repos": [ { "repo": "TeoEchavarria/fime" } ],                            "equipos": ["plataforma", "movil"] }
{ "id": "memo",        "repos": [ { "repo": "TeoEchavarria/memo" } ] }
```

(`ana-dev` está en los dos equipos: `dev` en *plataforma* y `lead` en *movil*. `memo` queda personal.)

### Roles (solo significado; quién puede qué es C5)

| Rol      | Significado |
|----------|-------------|
| `lead`   | Responsable del equipo; administra miembros y proyectos del equipo. |
| `dev`    | Trabaja tareas de los proyectos del equipo. |
| `viewer` | Solo ve tareas, runs y PRs del equipo. |

## Reglas de validación

1. `login`: `^[a-z0-9](?:[a-z0-9-]{0,38})$` (formato de GitHub), se guarda en minúsculas; único en `personas`.
2. `equipos[].id`: mismo patrón que los ids de proyecto (`proyectos.ID`); único.
3. `nombre` (persona y equipo): texto no vacío, ≤ 60 caracteres.
4. `miembros[].login` debe existir en `personas`; un login aparece **una sola vez por equipo** (un rol por equipo).
5. `rol` ∈ `lead | dev | viewer`. Cada equipo tiene **al menos un `lead`**.
6. Un equipo puede quedar sin proyectos; una persona puede quedar sin equipo (no se borra sola).
7. `proyecto.equipos`: lista de ids existentes en `equipos.json`, sin repetidos, máx. 10. Vacía = proyecto personal.
8. No se puede borrar un equipo que aún figure en algún `proyecto.equipos` (error legible: «quítalo antes de los proyectos X, Y»).
9. Borrar una persona la quita de todos los equipos; si deja a un equipo sin `lead`, se rechaza.
10. Escritura atómica (`.tmp` + `os.replace`), igual que `proyectos._guardar_todos`. Sin secretos en el archivo.

## Preguntas del criterio de hecho

- **¿Quién es de mi equipo?** `equipos[id].miembros` → logins con su rol. Unión de los equipos donde aparezco = mis compañeros.
- **¿Qué pasa si tengo más de un equipo?** Aparezco en varios `equipos[].miembros`, con un rol independiente en cada uno.
  Mis proyectos = unión de los proyectos cuyo `equipos` contiene alguno de mis equipos. No hay «equipo activo» global:
  el equipo que aplica lo da el proyecto de la tarea.
- **¿A qué equipo pertenece este proyecto?** `proyectos[id].equipos`. Puede ser más de uno (proyecto compartido) o ninguno (personal).

## Qué se debería cambiar (en orden)

1. **`src/agente/equipos.py` (nuevo)**: dataclasses `Persona`, `Miembro`, `Equipo`; `cargar_equipos(ajustes_dir)`,
   `validar(cuerpo)`, `guardar(...)`, `borrar(...)` y consultas `miembros(equipo)`, `equipos_de(login)`,
   `proyectos_de(login, proyectos)`. Mismo estilo que `proyectos.py` (carga tolerante: un archivo dañado da `{}`).
2. **`src/agente/proyectos.py`**: campo `equipos: tuple[str, ...] = ()` en `Proyecto`; leerlo en `_proyecto()`,
   validarlo en `validar()` (lista de ids con el patrón `ID`), escribirlo en `_a_dict()`. `vista()` lo conserva (usa `replace`).
   La existencia de los ids se comprueba en `ajustes.py`, para no acoplar `proyectos.py` a `equipos.py`.
3. **`src/agente/ajustes.py`**: rutas `GET/PUT/DELETE /api/teams[/<id>]` junto a las de proyectos (~línea 530);
   en `PUT /api/projects/<id>` comprobar que cada `equipos` exista; `lista_proyectos()` devuelve `teams` en cada proyecto.
   Respetar `solo_lectura(env)` igual que el resto de escrituras.
4. **`tests/test_equipos.py`**: el ejemplo de arriba (2 equipos, 3 personas, una en ambos) + cada regla de validación;
   en `tests/test_multirepo.py`, que un `proyectos.json` sin `equipos` siga cargando igual.
5. **`config/proyectos.yml`** (semilla, opcional): documentar el campo `equipos`.
6. **UI (`ui/`)**: selector de equipos en el formulario de proyecto. La pantalla de equipos es parte de C4.

## Riesgos

- **Compatibilidad**: `proyectos.json` actual no trae `equipos`; el valor por defecto `()` lo cubre. No hace falta migración.
- **Integridad entre dos archivos**: un proyecto puede apuntar a un equipo borrado a mano. Mitigación: regla 8 al editar
  y, al cargar, ignorar ids inexistentes con un aviso (no fallar la corrida).
- **Logins de GitHub cambian**: se guardan tal cual; renombrar es una edición manual. Más adelante se podría guardar el `id` numérico.
- **Concurrencia**: dos escrituras a la vez en `equipos.json` pierden una; mismo riesgo que hoy en `proyectos.json` (servidor único).
- **Datos personales en repo público**: `equipos.json` vive en `/ajustes` (volumen), nunca en el repo; no subir ejemplos con logins reales.
