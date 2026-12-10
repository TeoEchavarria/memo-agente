#!/bin/sh
# Prueba de seguridad de la interfaz: solo lectura, lista blanca y sin filtrar el token. Uso: make smoke
B="${1:-http://localhost:${UI_PUERTO:-8080}}"
fallos=0
espera() {  # metodo ruta codigo_esperado
  got=$(curl -s -o /dev/null -w '%{http_code}' -X "$1" "$B$2")
  if [ "$got" = "$3" ]; then echo "ok    $1 $2 -> $got"; else echo "FALLA $1 $2 -> $got (esperaba $3)"; fallos=$((fallos+1)); fi
}
espera GET  /                                   200
espera GET  /api/mlflow/health                  200
espera GET  /api/mlflow/assistant/config        404   # el Assistant no existe para la interfaz
espera GET  /api/mlflow/gateway/endpoints/list  404   # ni el AI Gateway
espera POST /api/mlflow/runs/delete             404   # nada que borre
espera GET  /api/mlflow/runs/search             403   # solo POST
espera POST /api/memo/tareas                    403   # Memo: solo lectura
espera PUT  /api/memo/config                    403
espera DELETE /api/memo/memoria/x               403
espera GET  /files/repos/x                      404   # solo memoria, espacio, latido y conexiones
espera GET  /files/                             404
espera GET  /api/otra                           404
# MLflow ya no se publica en el host
if curl -s -o /dev/null -m 3 "http://localhost:5050/health"; then echo "FALLA MLflow responde en :5050"; fallos=$((fallos+1)); else echo "ok    MLflow no se publica en el host"; fi
# el token de Memo nunca llega al navegador
tok=$(grep '^MEMO_TOKEN=' .env 2>/dev/null | cut -d= -f2-)
if [ -n "$tok" ] && [ "$tok" != "pega-aqui-el-token-de-memo" ]; then
  if (curl -s -D- "$B/"; curl -s "$B/app.js"; curl -s "$B/api/memo/config") | grep -qF "$tok"; then echo "FALLA el token aparece en una respuesta"; fallos=$((fallos+1)); else echo "ok    el token no aparece en lo que recibe el navegador"; fi
fi
[ "$fallos" = 0 ] && echo "TODO BIEN" || { echo "$fallos fallo(s)"; exit 1; }
