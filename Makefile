.PHONY: setup lint fmt test e2e up down smoke budget replay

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

# replay every recorded buggy-shop run with no LLM calls; verdicts and steps must match
SHOP_DATE ?= 2026-01-15
replay:
	for flags in $$(uv run web-qa-agent recorded-flags --dir tests/cassettes/buggy_shop); do \
	  BUG_FLAGS=$$flags TEST_HOOKS=1 SHOP_DATE=$(SHOP_DATE) docker compose up --build --wait -d buggy-shop && \
	  LLM_MODE=replay uv run web-qa-agent check-replay --target http://localhost:8100 \
	    --dir tests/cassettes/buggy_shop --bug-flags $$flags --reset || exit 1; \
	done
