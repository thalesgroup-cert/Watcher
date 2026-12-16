# --- Makefile ---
# The proxy of deployment/.env is used by every make command (docker compose, and the docker run of make docs
# and make front-*): it wins over the one of your shell. Leave HTTP_PROXY empty there to go without a proxy.
-include .env
export HTTP_PROXY HTTPS_PROXY NO_PROXY

.PHONY: help netcheck up dev down build pull deploy migrate test front-build front-lint front-test docs docs-serve backup populate-db superuser create-certs init

NETCHECK_CMD = ./scripts/check-network.sh
REPLACE_TLS_CMD = ./scripts/replace-tls.sh

help:
	@echo "Available commands:"
	@echo "  up            - Start services"
	@echo "  dev           - Start services from the local sources, reloaded at each change (Ctrl+C, then make down)"
	@echo "  down          - Stop services"
	@echo "  build         - Build Docker images"
	@echo "  pull          - Pull Docker images"
	@echo "  deploy        - Deploy application"
	@echo "  migrate       - Run database migrations"
	@echo "  test          - Run the Django unit tests in the running stack (one app: make test APP=dns_finder)"
	@echo "  front-build   - Type check and build the frontend (npm run build), as the CI"
	@echo "  front-lint    - Lint the frontend (npm run lint)"
	@echo "  front-test    - Run the Cypress e2e tests in the running stack (SPEC=cypress/e2e/Overview.cy.js, TIMEOUT=15000)"
	@echo "  docs          - Build the documentation site into ../Watcher/docs/site"
	@echo "  docs-serve    - Serve the documentation on http://localhost:8000 (DOCS_PORT)"
	@echo "  backup        - Backup the database"
	@echo "  populate-db   - Populate database with sample data"
	@echo "  superuser     - Create a superuser account"
	@echo "  create-certs  - Generate TLS certificates"
	@echo "  init          - Initialize the project"

up:
	$(NETCHECK_CMD)
	$(REPLACE_TLS_CMD)
	@echo "Starting services..."
	@docker compose --env-file .env up -d

dev:
	$(NETCHECK_CMD)
	$(REPLACE_TLS_CMD)
	@echo "Starting services in development mode..."
	@DEV_UID=$$(id -u) DEV_GID=$$(id -g) docker compose --env-file .env -f docker-compose.yml -f compose.dev.yaml up --build --watch

down:
	@echo "Stopping services..."
	@docker compose --env-file .env down --remove-orphans

build:
	@echo "Building images..."
	@docker compose --env-file .env build

pull:
	@echo "Pulling images..."
	@docker compose --env-file .env pull

deploy:
	$(NETCHECK_CMD)
	$(REPLACE_TLS_CMD)
	@echo "Deploying..."
	@./scripts/deploy.sh

migrate:
	$(NETCHECK_CMD)
	@echo "Running migrations..."
	@./scripts/migrate.sh

test:
	@./scripts/test.sh $(APP)

front-build:
	@./scripts/frontend.sh build

front-lint:
	@./scripts/frontend.sh lint

front-test:
	@TIMEOUT=$(TIMEOUT) ./scripts/frontend.sh test $(SPEC)

docs:
	@./scripts/docs.sh

docs-serve:
	@./scripts/docs.sh serve

backup:
	@echo "Backing up database..."
	@./scripts/backup-db.sh

populate-db:
	@echo "Populating database with sample data..."
	@./scripts/populate-db.sh

superuser:
	@echo "Creating superuser..."
	@./scripts/create-superuser.sh

create-certs:
	@echo "Generating certificates..."
	@./scripts/openssl-certificates-generator.sh

init:
	@echo "Initializing project..."
	@./scripts/init.sh
	@echo "Initialization complete."
