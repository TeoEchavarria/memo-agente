# Interfaz unica del repo (propia). `make help` lista los comandos.
PY ?= .venv/bin/python
.DEFAULT_GOAL := help
.PHONY: help test una politica up down obs logs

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

obs:  ## agente + MLflow (pon OBS=1 y MLFLOW_TRACKING_URI=http://mlflow:5000 en .env)
	docker compose --profile obs up -d --build

logs:  ## logs del agente
	docker compose logs -f --tail=100 agente
