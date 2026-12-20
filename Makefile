PROD_COMPOSE = docker compose -f docker-compose.yml -f docker-compose.public.yml

.PHONY: install run test lint fix-lint format typecheck prod down dev logs

install:
	poetry install

run:
	poetry run uvicorn src.main:app --reload

test:
	poetry run pytest

lint:
	poetry run ruff check .

fix-lint:
	poetry run ruff check --fix .

format:
	poetry run ruff format .

typecheck:
	poetry run mypy src

prod:
	$(PROD_COMPOSE) up -d --build

down:
	$(PROD_COMPOSE) down

dev:
	docker compose -f docker-compose.yml -f docker-compose.dev.yml up --build

logs:
	$(PROD_COMPOSE) logs -f

DEMO_COMPOSE = docker compose --env-file demo/.env -p tpumon-lab -f docker-compose.demo.yml
DEMO_SCENARIO = curl -fsS -X POST http://127.0.0.1:18012/scenario

.PHONY: demo-up demo-status demo-load demo-stale demo-recover demo-down demo-run

demo-up:
	sh demo/scenarios/setup.sh
	$(DEMO_COMPOSE) build api
	$(DEMO_COMPOSE) up -d --wait db storage app api
	$(DEMO_COMPOSE) exec -T api alembic current
	sh demo/scenarios/prepare.sh
	$(DEMO_COMPOSE) up -d node exporter prometheus grafana
	curl --retry 20 --retry-all-errors --retry-delay 2 -fsS http://127.0.0.1:13000/api/health

demo-status:
	$(DEMO_COMPOSE) ps
	curl -fsS http://127.0.0.1:18013/services/rasp

demo-load:
	$(DEMO_SCENARIO)/small
	$(DEMO_COMPOSE) run --rm -T load

demo-stale:
	$(DEMO_SCENARIO)/pause

demo-recover:
	$(DEMO_SCENARIO)/large
	$(DEMO_SCENARIO)/resume

demo-run:
	sh demo/scenarios/run.sh

demo-down:
	$(DEMO_COMPOSE) --profile load down
