# Comun a los endpoints de MLflow permitidos. Se reescribe a /ajax-api/2.0/mlflow/<ruta>.
set $ml http://mlflow:5000;
rewrite ^/api/mlflow/(.*)$ /ajax-api/2.0/mlflow/$1 break;
proxy_pass $ml;
proxy_set_header Host mlflow:5000;
proxy_set_header Origin "";
proxy_connect_timeout 5s;
proxy_read_timeout 20s;
