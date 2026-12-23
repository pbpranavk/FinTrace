.PHONY: ui-build ui ui-dev ui-test ui-deploy install lint format typecheck test eval run web docker-build docker-up docker-down

PYTHON ?= python3
PORT ?= 8000

install:
	$(PYTHON) -m pip install --upgrade pip
	$(PYTHON) -m pip install -e ".[dev]"

lint:
	ruff check .
	ruff format --check .

format:
	ruff check --fix .
	ruff format .

typecheck:
	mypy earnings_research_agent fintrace_pipeline

test:
	pytest

eval:
	$(PYTHON) scripts/eval_gate.py

run:
	adk run earnings_research_agent

web:
	adk web --host 0.0.0.0 --port $(PORT) .

docker-build:
	docker compose build

docker-up:
	docker compose up --build

docker-down:
	docker compose down

# US4: run the production React build and FastAPI together.
ui-build:
	npm --prefix frontend ci
	npm --prefix frontend run build

ui:
	UI_STATIC_DIR=$(CURDIR)/frontend/dist uvicorn earnings_research_agent.ui_server:create_ui_app --factory --host 127.0.0.1 --port $(PORT)

ui-dev:
	npm --prefix frontend run dev

ui-test:
	npm --prefix frontend test
	npm --prefix frontend run test:e2e

ui-deploy:
	./scripts/deploy_us4_cloud_run.sh
