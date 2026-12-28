# Interfaz unica del repo (propia). `make help` lista los comandos.
PY ?= .venv/bin/python
export VERSION ?= $(shell git rev-parse --short HEAD 2>/dev/null)
.DEFAULT_GOAL := help
.PHONY: help test una politica up ui movil down open demo smoke logs

help:  ## muestra esta ayuda
	@grep -E '^[a-z]+:.*##' $(MAKEFILE_LIST) | awk -F':.*## ' '{printf "  make %-9s %s\n", $$1, $$2}'

test:  ## pytest
	PYTHONPATH=src $(PY) -m pytest tests -q

una:  ## una corrida ahora (necesita .env y sesion de Claude)
	docker compose run --rm agente python -m agente --una

politica:  ## politica efectiva que sale de config/agente.yml
	MEMO_URL=http://x PYTHONPATH=src $(PY) -m agente --politica

up:  ## solo el agente, en Docker
	docker compose up -d --build

ui:  ## agente + workspace web en http://localhost:8080
	docker compose --profile ui up -d --build

movil:  ## agente + workspace web + puente con la app movil (docs/app-movil.md)
	docker compose --profile ui --profile movil up -d --build

down:  ## detiene todo
	docker compose --profile ui --profile movil down

open:  ## abre el workspace en el navegador
	open http://localhost:$${UI_PUERTO:-8080}

demo:  ## carga datos de ejemplo (catalogo, tablas, jobs y runs) para ver el workspace (necesita make ui)
	docker compose --profile ui run --rm --no-deps agente python -m agente.demo

smoke:  ## prueba de seguridad de la interfaz (lista blanca, escrituras solo con cabecera, sin filtrar secretos)
	./scripts/smoke_ui.sh

logs:  ## logs del agente
	docker compose logs -f --tail=100 agente
