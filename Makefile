.PHONY: setup setup-node build serve dev run test e2e models lint format benchmark clean

# Prefer the project-local Node.js when it exists
export PATH := $(CURDIR)/.nodeenv/bin:$(PATH)
NPM := npm --prefix frontend

setup:      ## Create .venv and install locked dependencies (requires uv)
	uv sync --all-extras

setup-node: ## Install Node.js inside the project (skip if Node.js >= 22 is installed)
	uvx nodeenv --node=26.15.1 --prebuilt --force .nodeenv

frontend/node_modules: frontend/package-lock.json
	$(NPM) ci
	touch $@

build: frontend/node_modules  ## Build the dashboard
	$(NPM) run build

serve: build  ## Serve the API and the dashboard at http://127.0.0.1:8000
	uv run aether6 serve

dev: frontend/node_modules    ## Dashboard with hot reload at :5173; needs `uv run aether6 serve` too
	$(NPM) run dev

run:        ## Run the default scenario and save results under runs/
	uv run aether6 run --config configs/default.yaml

datasets/default/metadata.json:
	uv run aether6 dataset --config configs/default.yaml --duration 900 --seed 1000

models: datasets/default/metadata.json  ## Simulate training data and train the prediction models
	uv run aether6 train

test: frontend/node_modules
	uv run pytest
	$(NPM) test

e2e: build  ## Browser tests; uses the installed Google Chrome
	$(NPM) run e2e

lint: frontend/node_modules
	uv run ruff check backend scripts
	uv run ruff format --check backend scripts
	uv run mypy
	$(NPM) run lint
	$(NPM) run typecheck

format:
	uv run ruff check --fix backend scripts
	uv run ruff format backend scripts

benchmark:  ## Measure speed and memory on this machine
	uv run python scripts/benchmark.py

clean:      ## Remove caches only; saved results in runs/ are kept
	rm -rf .pytest_cache .mypy_cache .ruff_cache
	find backend scripts -name __pycache__ -type d -prune -exec rm -rf {} +
