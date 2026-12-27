#!/bin/sh
# Prueba de seguridad de la interfaz: lista blanca, escrituras solo en /api/settings con cabecera, y sin filtrar secretos. Uso: make smoke
B="${1:-http://localhost:${UI_PUERTO:-8080}}"
fallos=0
espera() {  # metodo ruta codigo_esperado
  got=$(curl -s -o /dev/null -w '%{http_code}' -X "$1" "$B$2")
  if [ "$got" = "$3" ]; then echo "ok    $1 $2 -> $got"; else echo "FALLA $1 $2 -> $got (esperaba $3)"; fallos=$((fallos+1)); fi
}
espera GET  /                                   200
espera PUT  /api/settings/projects/web/epics/x/autopilot 403   # encender el modo autonomo de una epica sin la cabecera X-Requested-With
espera GET  /api/mlflow/health                 404   # MLflow ya no forma parte del proyecto
espera POST /api/memo/tareas                    403   # Memo: solo lectura
espera PUT  /api/memo/config                    403
espera DELETE /api/memo/memoria/x               403
espera GET  /files/repos/x                      404   # solo latido, conexiones y estado de jobs
espera GET  /files/memoria/                     404   # los volumenes pasan por /api/settings/catalog
espera GET  /files/                             404
espera GET  /api/otra                           404
# lo unico que escribe es /api/settings y exige la cabecera de confirmacion y un Host local
espera GET  /api/settings/connections           200
espera GET  /api/settings/jobs                  200
espera GET  /api/settings/skills                200
espera GET  /api/settings/mcp                   200
espera GET  /api/settings/projects              200
espera PUT  /api/settings/projects/web          403   # sin la cabecera X-Requested-With
espera DELETE /api/settings/projects/web        403
espera GET  /api/settings/projects/web/threads  200
espera GET  /api/settings/projects/activity     200
espera GET  /api/settings/team                  200   # C4: vista del lider
espera GET  /team.js                            200
espera GET  /api/settings/teams                 200
espera PUT  /api/settings/teams                 403   # sin la cabecera X-Requested-With
espera GET  /api/settings/sources               200
espera GET  /api/settings/agent/limits          200
espera GET  /api/settings/projects/web/config   404   # el detalle del .memo-agente.yml de un proyecto (aqui no existe)
espera PUT  /api/settings/projects/web/config-source 403   # elegir el archivo de configuracion sin la cabecera X-Requested-With
espera POST /api/settings/projects/web/config/propose 403   # abrir el PR del archivo de configuracion sin la cabecera
espera POST /api/settings/projects/web/config/validate 403
espera POST /api/settings/projects/web/pipelines/run 403   # lanzar un workflow de CI sin la cabecera
espera PUT  /api/settings/agent/limits          403   # cambiar los topes de gasto del agente sin la cabecera X-Requested-With
espera GET  /api/settings/projects/web/requests 200
espera GET  /api/settings/projects/web/flow     404   # el mapa del programa (pestaña Flows): aqui el proyecto no existe
espera POST /api/settings/projects/web/flow/build   403   # sin la cabecera X-Requested-With
espera POST /api/settings/projects/web/flow/expand  403
espera POST /api/settings/projects/web/flow/correct 403
espera POST /api/settings/projects/web/flow/request 403
espera POST /api/settings/projects/web/flow/owner   403
espera GET  /api/settings/projects/web/events   200
espera GET  /api/settings/projects/web/environments 200
espera POST /api/settings/projects/web/promote  403   # promover a produccion sin la cabecera X-Requested-With
espera POST /api/settings/projects/web/requests 403   # crear un thread sin la cabecera X-Requested-With
espera POST /api/settings/projects/web/requests/x/merge 403   # aceptar un PR sin la cabecera X-Requested-With
espera POST /api/settings/projects/web/requests/x/reply 403   # sin la cabecera X-Requested-With
espera POST /api/settings/projects/web/requests/x/feedback 403   # feedback con adjuntos sin la cabecera X-Requested-With
espera PUT  /api/settings/projects/web/requests/x 403   # editar un ticket sin la cabecera X-Requested-With
espera POST /api/settings/projects/web/requests/x/delete 403   # borrar un issue sin la cabecera X-Requested-With
espera PUT  /api/settings/sources/google        403   # sin la cabecera X-Requested-With
espera DELETE /api/settings/sources/google      403
espera PUT  /api/settings/connections/github    403   # sin la cabecera X-Requested-With
espera DELETE /api/settings/jobs/memo_agent     403
espera POST /api/settings/jobs/memo_agent/run   403
espera GET  /api/settings/otra                  404
# C5: login de GitHub (en modo local, sin AUTH=github ni equipos, no se exige sesion)
espera GET  /api/settings/me                    200
espera GET  /api/settings/auth/check            200   # sin modo equipo: abierto, como hoy
espera GET  /api/settings/auth/login            400   # sin GITHUB_OAUTH_CLIENT_ID/SECRET
espera GET  /api/settings/auth/callback         302   # sin code ni state: vuelve con login=error
espera POST /api/settings/auth/logout           403   # sin la cabecera X-Requested-With
espera POST /api/settings/projects/web/promote  403   # sin la cabecera X-Requested-With
espera GET  /api/settings/bugs/config           200   # reporte de bugs: solo dice repo y si hay token
espera POST /api/settings/bugs/similar          403   # sin la cabecera X-Requested-With
espera POST /api/settings/bugs/report           403   # sin la cabecera X-Requested-With
espera GET  /api/settings/bugs/report           403   # solo POST (limit_except)
espera GET  /capture.js                         200
got=$(curl -s -o /dev/null -w '%{http_code}' -H 'Host: evil.example' "$B/api/settings/connections")
if [ "$got" = "403" ]; then echo "ok    Host ajeno -> 403"; else echo "FALLA Host ajeno -> $got (esperaba 403)"; fallos=$((fallos+1)); fi
got=$(curl -s -o /dev/null -w '%{http_code}' -X PUT -H 'X-Requested-With: memo-agente' -H 'Origin: http://evil.example' -H 'Content-Type: application/json' -d '{"token":"x"}' "$B/api/settings/connections/github")
if [ "$got" = "403" ]; then echo "ok    Origin ajeno -> 403"; else echo "FALLA Origin ajeno -> $got (esperaba 403)"; fallos=$((fallos+1)); fi
for ruta in connections mcp; do
  if curl -s "$B/api/settings/$ruta" | grep -Eqi '"(token|password|secret|api_key)": *"[^"]{4,}'; then echo "FALLA /api/settings/$ruta devuelve un valor secreto"; fallos=$((fallos+1)); else echo "ok    /api/settings/$ruta no devuelve valores secretos"; fi
done
# las cabeceras de seguridad llegan en la pagina, los scripts, los archivos de estado y el API
for ruta in / /app.js /files/latido /api/settings/jobs; do
  cab=$(curl -s -D- -o /dev/null "$B$ruta")
  for h in "Content-Security-Policy: .*frame-ancestors 'none'" "X-Content-Type-Options: nosniff" "Referrer-Policy: no-referrer"; do
    if echo "$cab" | grep -qi "^$h"; then echo "ok    $ruta trae ${h%%:*}"; else echo "FALLA $ruta sin ${h%%:*}"; fallos=$((fallos+1)); fi
  done
done
# archivos del workspace y consultas SQL: sin cabecera 403; con ella, rutas fuera de /Workspace/ y sentencias de escritura 400
espera GET  /api/settings/workspace/files       200
espera PUT  "/api/settings/workspace/file?path=/Workspace/x.md" 403
espera POST /api/settings/query                 403
H='X-Requested-With: memo-agente'
got=$(curl -s -o /dev/null -w '%{http_code}' -X PUT -H "$H" -H 'Content-Type: application/json' -d '{"content":"x"}' "$B/api/settings/workspace/file?path=/Workspace/../conexiones.json")
if [ "$got" = "400" ]; then echo "ok    ruta fuera del workspace -> 400"; else echo "FALLA ruta fuera del workspace -> $got (esperaba 400)"; fallos=$((fallos+1)); fi
got=$(curl -s -o /dev/null -w '%{http_code}' -X POST -H "$H" -H 'Content-Type: application/json' -d '{"sql":"DROP TABLE agent.job_runs"}' "$B/api/settings/query")
if [ "$got" = "400" ]; then echo "ok    consulta de escritura -> 400"; else echo "FALLA consulta de escritura -> $got (esperaba 400)"; fallos=$((fallos+1)); fi
# catalogo: sin cabecera 403; con ella, nombres invalidos y rutas fuera del volumen 400
espera GET  /api/settings/catalog/tree          200
espera POST /api/settings/catalog/objects       403
espera PUT  "/api/settings/catalog/file?volume=a.b.c&path=x.txt" 403
got=$(curl -s -o /dev/null -w '%{http_code}' -X POST -H "$H" -H 'Content-Type: application/json' -d '{"kind":"catalog","parent":"","name":"../x"}' "$B/api/settings/catalog/objects")
if [ "$got" = "400" ]; then echo "ok    nombre de catalogo invalido -> 400"; else echo "FALLA nombre de catalogo invalido -> $got (esperaba 400)"; fallos=$((fallos+1)); fi
got=$(curl -s -o /dev/null -w '%{http_code}' -X PUT -H "$H" -d x "$B/api/settings/catalog/file?volume=memo_agente.default.nada&path=../../x")
if [ "$got" = "400" ] || [ "$got" = "404" ]; then echo "ok    ruta fuera del volumen -> $got"; else echo "FALLA ruta fuera del volumen -> $got"; fallos=$((fallos+1)); fi
# el token de Memo nunca llega al navegador
tok=$(grep '^MEMO_TOKEN=' .env 2>/dev/null | cut -d= -f2-)
if [ -n "$tok" ] && [ "$tok" != "pega-aqui-el-token-de-memo" ]; then
  if (curl -s -D- "$B/"; curl -s "$B/app.js"; curl -s "$B/api/memo/config") | grep -qF "$tok"; then echo "FALLA el token aparece en una respuesta"; fallos=$((fallos+1)); else echo "ok    el token no aparece en lo que recibe el navegador"; fi
fi
[ "$fallos" = 0 ] && echo "TODO BIEN" || { echo "$fallos fallo(s)"; exit 1; }
