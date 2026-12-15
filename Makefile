.PHONY: setup lint fmt test e2e up down smoke budget

setup:
	uv sync
	uv run playwright install chromium

lint:
	uv run ruff check .
	uv run ruff format --check .

fmt:
	uv run ruff check --fix .
	uv run ruff format .

test:
	uv run pytest

# browser and worker tests with scripted actions; needs `make up` (BUG_FLAGS=none)
e2e:
	uv run pytest tests/e2e -m e2e

# today's remaining LLM requests per model
budget:
	uv run web-qa-agent budget

up:
	docker compose up --build --wait -d

down:
	docker compose down -v

# needs `make up` first
smoke:
	TARGET=buggy-shop uv run pytest tests/smoke -m smoke
	TARGET=juice-shop uv run pytest tests/smoke -m smoke
