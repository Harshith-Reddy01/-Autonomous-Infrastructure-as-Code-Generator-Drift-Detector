# Enable BuildKit for cache mounts (fast rebuilds)
export DOCKER_BUILDKIT=1
export COMPOSE_DOCKER_CLI_BUILD=1
 
.PHONY: help dev up down restart logs ps build rebuild migrate seed demo test test-unit test-e2e lint format type-check clean prune shell-api shell-db shell-redis shell-ollama train-gnn generate-synthetic tunnel stop-tunnel rebuild-api rebuild-gnn rebuild-frontend update-api update-gnn update-frontend 
ifneq (,$(wildcard .env))
    include .env
    export
endif
 
help:
	@grep -E '^[a-zA-Z_-]+:.*?## .*$$' $(MAKEFILE_LIST) | awk 'BEGIN {FS = ":.*?## "}; {printf "\033[36m%-20s\033[0m %s\n", $$1, $$2}'
 
dev: ## Start full stack in foreground
	docker compose up
 
up: ## Start full stack in background
	docker compose up -d
	@echo "✅ Stack started. Wait ~60s, then: make seed"
 
down: ## Stop stack
	docker compose down
 
restart: ## Restart stack
	$(MAKE) down
	$(MAKE) up
 
logs: ## Tail logs
	docker compose logs -f
 
ps: ## Show running containers
	docker compose ps
 
build: ## Build all images
	docker compose build
 
rebuild: ## Rebuild images
	docker compose build --no-cache
 
migrate: ## Run database migrations
	docker compose exec -T postgres psql -U $(POSTGRES_USER) -d $(POSTGRES_DB) -f /docker-entrypoint-initdb.d/migrations.sql
	@echo "✅ Migrations applied"
 
shell-db: ## Open psql shell
	docker compose exec postgres psql -U $(POSTGRES_USER) -d $(POSTGRES_DB)
 
shell-redis: ## Open redis-cli
	docker compose exec redis redis-cli
 
shell-api: ## Open bash in API container
	docker compose exec api bash
 
shell-ollama: ## Open Ollama shell
	docker compose exec ollama bash
 
seed: ## Seed demo data
	docker compose exec api python scripts/seed.py seed
	@echo "✅ Demo data seeded"
 
demo: ## Seed + show URLs
	$(MAKE) seed
	@echo ""
	@echo "🚀 Demo URLs:"
	@echo "   Dashboard:    http://localhost:3000"
	@echo "   API Docs:     http://localhost:8000/docs"
	@echo "   Grafana:      http://localhost:3001 (admin/admin)"
	@echo "   Prometheus:   http://localhost:9090"
	@echo "   LocalStack:   http://localhost:4566"
	@echo "   Keycloak:     http://localhost:8080 (admin/admin)"
 
generate-synthetic: ## Generate synthetic training graphs
	docker compose exec api python ml/synthetic.py --graphs 1000
 
train-gnn: ## Train GNN model
	docker compose exec api python ml/gnn.py --data /app/ml/synthetic_data/training_data.json --epochs 50
 
## ── Fast rebuild targets (no full re-download) ──────────────────────────────
 
rebuild-api: ## Rebuild only the API/worker image (uses layer cache)
	docker compose build api
 
rebuild-gnn: ## Rebuild only the GNN inference image (uses layer cache)
	docker compose build gnn-inference
 
rebuild-frontend: ## Rebuild only the frontend image (uses layer cache)
	docker compose build frontend
 
update-api: ## Rebuild API image and restart api + worker + beat (no pip re-download)
	docker compose build api
	docker compose up -d --no-deps api worker beat
 
update-gnn: ## Rebuild GNN image and restart gnn-inference only
	docker compose build gnn-inference
	docker compose up -d --no-deps gnn-inference
 
update-frontend: ## Rebuild frontend and restart it only
	docker compose build frontend
	docker compose up -d --no-deps frontend
 
 
test: ## Run all tests
	$(MAKE) test-unit
	$(MAKE) test-e2e
 
test-unit: ## Run unit tests
	docker compose exec api pytest tests_unit.py -v
 
test-e2e: ## Run E2E tests (requires LocalStack)
	docker compose exec api pytest tests_e2e.py -v
 
lint: ## Run linters
	docker compose exec api ruff check backend/ ml/
	docker compose exec api mypy backend/ ml/
 
format: ## Auto-format
	docker compose exec api ruff format backend/ ml/
 
type-check: ## Type check
	docker compose exec api mypy --strict backend/
 
clean: ## Remove generated files
	find . -type d -name __pycache__ -exec rm -rf {} + 2>/dev/null || true
	rm -rf frontend/.next frontend/out
 
prune: ## Remove everything including volumes
	docker compose down -v --remove-orphans
	docker system prune -f
 
tunnel: ## Public URL via Cloudflare
	@command -v cloudflared >/dev/null 2>&1 || { echo "Install cloudflared"; exit 1; }
	cloudflared tunnel --no-autoupdate run --token $(CLOUDFLARE_TUNNEL_TOKEN)