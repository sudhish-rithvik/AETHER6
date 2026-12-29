.PHONY: setup run test lint format benchmark clean

setup:      ## Create .venv and install locked dependencies (requires uv)
	uv sync --all-extras

run:        ## Run the default scenario and save results under runs/
	uv run aether6 run --config configs/default.yaml

test:
	uv run pytest

lint:
	uv run ruff check backend scripts
	uv run ruff format --check backend scripts
	uv run mypy

format:
	uv run ruff check --fix backend scripts
	uv run ruff format backend scripts

benchmark:  ## Measure speed and memory on this machine
	uv run python scripts/benchmark.py

clean:      ## Remove caches only; saved results in runs/ are kept
	rm -rf .pytest_cache .mypy_cache .ruff_cache
	find backend scripts -name __pycache__ -type d -prune -exec rm -rf {} +
