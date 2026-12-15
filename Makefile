.PHONY: setup lint fmt test up down smoke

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

up:
	docker compose up --build --wait -d

down:
	docker compose down -v

# needs `make up` first
smoke:
	TARGET=buggy-shop uv run pytest tests/smoke -m smoke
	TARGET=juice-shop uv run pytest tests/smoke -m smoke
