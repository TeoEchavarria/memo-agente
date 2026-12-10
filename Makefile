# Interfaz unica del repo (propia). `make help` lista los comandos.
PY ?= .venv/bin/python
.DEFAULT_GOAL := help
.PHONY: help test una politica up down obs ui demo smoke logs

help:  ## muestra esta ayuda
	@grep -E '^[a-z]+:.*##' $(MAKEFILE_LIST) | awk -F':.*## ' '{printf "  make %-9s %s\n", $$1, $$2}'

test:  ## pytest
	PYTHONPATH=src $(PY) -m pytest tests -q

una:  ## una corrida ahora (necesita .env y sesion de Claude)
	docker compose run --rm agente python -m agente --una

politica:  ## politica efectiva que sale de config/agente.yml
	MEMO_URL=http://x PYTHONPATH=src $(PY) -m agente --politica

up:  ## agente en Docker
	docker compose up -d --build

down:  ## detiene todo
	docker compose --profile obs down

obs:  ## MLflow (interno) + interfaz en http://localhost:8080 (pon OBS=1 y MLFLOW_TRACKING_URI=http://mlflow:5000 en .env)
	docker compose --profile obs up -d --build

ui:  ## abre la interfaz (http://localhost:8080)
	open http://localhost:$${UI_PUERTO:-8080}

demo:  ## carga corridas de ejemplo para ver la interfaz (necesita make obs)
	docker compose --profile obs run --rm --no-deps -e MLFLOW_TRACKING_URI=http://mlflow:5000 agente python -m agente.demo

smoke:  ## prueba de seguridad de la interfaz (lista blanca, escrituras solo con cabecera, sin filtrar secretos)
	./scripts/smoke_ui.sh

logs:  ## logs del agente
	docker compose logs -f --tail=100 agente
