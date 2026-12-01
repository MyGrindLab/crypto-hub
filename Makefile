# Root Makefile: the one entry point. Every target runs inside a container;
# nothing runs on the host. `devops` owns this file.
#
# Dev stack (infrastructure/docker-compose.yml): backend (FastAPI, :8000), worker (background
# sync), frontend (Vite, :5173), PostgreSQL (db, db-data volume).
# Production stack (infrastructure/docker-compose.prod.yml, `prod-*` targets): nginx web (:8080),
# backend, worker, db; configured by infrastructure/.env.prod.

COMPOSE       := docker compose --env-file /dev/null -f infrastructure/docker-compose.yml
PROD_ENV      := infrastructure/.env.prod
PROD          := docker compose --env-file $(PROD_ENV) -f infrastructure/docker-compose.prod.yml
RUN           := $(COMPOSE) run --rm --no-deps
RUN_DB        := $(COMPOSE) run --rm               # also starts the database
TEST_DB_URL   := postgresql+psycopg://crypto_hub:crypto_hub@db:5432/crypto_hub_test
FRONTEND_TEST := npm test
FRONTEND_LINT := npm run lint
BACKEND_TEST  := pytest -q
BACKEND_LINT  := sh -c "ruff check . && ruff format --check ."
BACKEND_FMT   := sh -c "ruff format . && ruff check --fix --exit-zero ."

.DEFAULT_GOAL := help
.PHONY: help up up-frontend up-backend down restart ps logs build rebuild \
        sh-frontend sh-backend test test-frontend test-backend e2e \
        lint lint-frontend lint-backend fmt check migrate import-keys psql clean secret \
        prod-check-env prod-build prod-up prod-down prod-ps prod-logs prod-user prod-psql

help: ## Show available targets
	@grep -hE '^[a-zA-Z0-9_-]+:.*## ' $(MAKEFILE_LIST) \
	  | awk 'BEGIN{FS=":.*?## "}{printf "  \033[36m%-16s\033[0m %s\n", $$1, $$2}'

## --- run ---------------------------------------------------------------

up: ## Start the full stack (detached): http://localhost:5173
	$(COMPOSE) up -d --build

up-frontend: ## Start only the frontend and what it depends on
	$(COMPOSE) up -d --build frontend

up-backend: ## Start only the backend, its background sync worker and the database
	$(COMPOSE) up -d --build backend worker

down: ## Stop the stack, keep volumes
	$(COMPOSE) down

restart: down up ## Restart the full stack

ps: ## Show container status
	$(COMPOSE) ps

logs: ## Tail logs from all services (make logs S=<service> for one)
	$(COMPOSE) logs -f $(S)

## --- build -------------------------------------------------------------

build: ## Build all images
	$(COMPOSE) build

rebuild: ## Rebuild all images from scratch
	$(COMPOSE) build --no-cache

sh-frontend: ## Shell into the frontend container
	$(RUN) frontend sh

sh-backend: ## Shell into the backend container
	$(RUN) backend bash

## --- verify ------------------------------------------------------------

test: test-frontend test-backend ## Run every test suite

test-frontend: ## Run frontend tests in its container
	$(RUN) frontend $(FRONTEND_TEST)

test-backend: ## Run backend tests in its container (against a separate crypto_hub_test database)
	$(RUN_DB) -e TEST_DATABASE_URL=$(TEST_DB_URL) backend $(BACKEND_TEST)

e2e: up ## Bring the stack up for browser E2E (driven via the Playwright MCP)

lint: lint-frontend lint-backend ## Lint every component

lint-frontend:
	$(RUN) frontend $(FRONTEND_LINT)

lint-backend:
	$(RUN) backend $(BACKEND_LINT)

fmt: ## Format all code in place
	$(RUN) backend $(BACKEND_FMT)

check: lint test ## Full pre-PR gate; must be green before a PR is opened

## --- data --------------------------------------------------------------

migrate: ## Create any missing database tables (also done on every backend start)
	$(RUN_DB) backend python -c "from app import db; db.configure()"

import-keys: ## Check + copy the API keys in infrastructure/.env to a user: make import-keys USER_NAME=<name>
	@test -n "$(USER_NAME)" || (echo "usage: make import-keys USER_NAME=<username>"; exit 1)
	$(COMPOSE) --profile tools run --rm cli python -m app.cli import-keys $(USER_NAME)

psql: ## Open a psql shell on the app database
	$(COMPOSE) exec db psql -U crypto_hub crypto_hub

clean: ## Stop everything and delete volumes (the database!) and images
	$(COMPOSE) down -v --rmi local

secret: ## Print a new random key (for APP_SECRET / POSTGRES_PASSWORD in .env.prod)
	@$(RUN) backend python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"

## --- production ----------------------------------------------------------

prod-check-env:
	@test -f $(PROD_ENV) || (echo "missing $(PROD_ENV): cp infrastructure/.env.prod.example $(PROD_ENV) and fill it in"; exit 1)

prod-build: prod-check-env ## Build the production images
	$(PROD) build

prod-up: prod-check-env ## Start the production stack: http://127.0.0.1:8080 (put TLS in front)
	$(PROD) up -d --build

prod-down: prod-check-env ## Stop the production stack, keep its database
	$(PROD) down

prod-ps: prod-check-env ## Production container status and health
	$(PROD) ps

prod-logs: prod-check-env ## Tail production logs (make prod-logs S=worker for one service)
	$(PROD) logs -f $(S)

prod-user: prod-check-env ## Create a user on the production stack: make prod-user USER_NAME=<name>
	@test -n "$(USER_NAME)" || (echo "usage: make prod-user USER_NAME=<username>"; exit 1)
	$(PROD) run --rm backend python -m app.cli create-user $(USER_NAME)

prod-psql: prod-check-env ## psql shell on the production database
	$(PROD) exec db psql -U crypto_hub crypto_hub
