# Developer shortcuts. Activate the conda env first:  conda activate teamwork-graph
.PHONY: help env test test-unit test-db test-db-up test-db-down lint fmt eval frontend-test up down backup restore

TEST_DB_URL ?= postgresql+psycopg://postgres:postgres@localhost:55432/postgres

help:
	@grep -E '^[a-zA-Z_-]+:.*?## ' $(MAKEFILE_LIST) | awk 'BEGIN{FS=":.*?## "}{printf "  %-16s %s\n",$$1,$$2}'

env: ## Create/update the conda environment
	conda env update -f backend/environment.yml --prune

test-db-up: ## Start the throwaway PostgreSQL+pgvector used by DB tests (port 55432)
	docker compose -f docker-compose.test.yml up -d --wait

test-db-down: ## Stop the test database
	docker compose -f docker-compose.test.yml down -v

test-unit: ## Backend unit tests (no database needed)
	cd backend && python -m pytest -m "not db"

test-db: test-db-up ## Backend DB/integration tests
	cd backend && TEST_DATABASE_SUPERUSER_URL=$(TEST_DB_URL) python -m pytest -m db

test: test-db-up ## All backend tests with coverage
	cd backend && TEST_DATABASE_SUPERUSER_URL=$(TEST_DB_URL) python -m pytest --cov --cov-report=term-missing

lint: ## Ruff lint
	cd backend && ruff check . && ruff format --check .

fmt: ## Ruff autoformat
	cd backend && ruff format . && ruff check --fix .

eval: test-db-up ## Retrieval quality gate: Recall@5 on the labelled synthetic set (prints per-question report)
	cd backend && TEST_DATABASE_SUPERUSER_URL=$(TEST_DB_URL) python -m pytest -q -s tests/db/test_retrieval.py -k recall

frontend-test: ## Frontend unit tests
	cd frontend && npm test

up: ## Build and start the full stack (docker compose)
	docker compose up --build -d

down: ## Stop the stack (data volume is KEPT)
	docker compose down

backup: ## Dump the database to ./backups
	./scripts/backup.sh

restore: ## Restore a dump: make restore FILE=backups/xxx.dump
	./scripts/restore.sh $(FILE)
