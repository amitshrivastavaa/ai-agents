# Agent Eval Platform — developer entry points. Run from evals/.
SHELL := /bin/bash
WEB := apps/web

.PHONY: help install check lint format typecheck test contract contract-check api web dev seed-demo clean

help: ## Show targets
	@grep -E '^[a-zA-Z_-]+:.*?## ' $(MAKEFILE_LIST) | awk -F':.*?## ' '{printf "  \033[36m%-16s\033[0m %s\n", $$1, $$2}'

install: ## Install Python (uv) and web (pnpm) dependencies
	uv sync --all-packages --all-extras
	cd $(WEB) && pnpm install --frozen-lockfile

check: lint typecheck test contract-check ## Everything CI runs

lint: ## ruff + eslint + prettier check
	uv run ruff check .
	uv run ruff format --check .
	cd $(WEB) && pnpm lint && pnpm format:check

format: ## Auto-format Python and web code
	uv run ruff check --fix .
	uv run ruff format .
	cd $(WEB) && pnpm format

typecheck: ## mypy (strict) + tsc
	uv run mypy packages/evalkit/src apps/api/src projects/*/src
	cd $(WEB) && pnpm typecheck

test: ## pytest + vitest
	uv run pytest
	cd $(WEB) && pnpm test

contract: ## Regenerate OpenAPI + registry JSON + TS types for the UI
	cd $(WEB) && pnpm gen:contract

contract-check: contract ## Fail if the committed contract is stale
	git diff --exit-code -- $(WEB)/src/lib/api/generated

api: ## Run the API with reload on :8000
	uv run uvicorn evals_api.main:create_app --factory --reload --port 8000

web: ## Run the UI dev server on :3000
	cd $(WEB) && pnpm dev

dev: ## Run API and UI together
	@trap 'kill 0' EXIT; $(MAKE) api & $(MAKE) web & wait

seed-demo: ## Write one labelled demo run (refuses in prod)
	uv run python -m evals_api.dev_seed

clean: ## Remove caches and build output
	rm -rf .mypy_cache .pytest_cache .ruff_cache .hypothesis $(WEB)/.next
