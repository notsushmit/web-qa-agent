.PHONY: setup lint fmt test e2e up down smoke budget replay compile compiled-test compiled-cosmetic heal-eval suite-replay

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

# browser and worker tests with scripted actions; needs `TEST_HOOKS=1 make up` (BUG_FLAGS=none)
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
COMMA := ,
replay:
	for flags in $$(uv run web-qa-agent recorded-flags --dir tests/cassettes/buggy_shop); do \
	  BUG_FLAGS=$$flags TEST_HOOKS=1 SHOP_DATE=$(SHOP_DATE) docker compose up --build --wait -d buggy-shop && \
	  LLM_MODE=replay uv run web-qa-agent check-replay --target http://localhost:8100 \
	    --dir tests/cassettes/buggy_shop --bug-flags $$flags --reset || exit 1; \
	done

# compile every passing recording into tests/compiled (needs both targets; restarts buggy-shop)
compile:
	docker compose up --build --wait -d
	uv run web-qa-agent compile --all
	BUG_FLAGS=C01,C05 docker compose up --build --wait -d buggy-shop
	uv run web-qa-agent compile --all --target-flags C01,C05
	docker compose up --build --wait -d buggy-shop

# compiled tests against the running targets, healing on, no LLM calls allowed
compiled-test:
	HEAL=on HEAL_LLM=off uv run pytest tests/compiled -m compiled -p no:cacheprovider \
	  --output test-results/compiled --tracing retain-on-failure

# compiled buggy-shop tests with no flags and with each cosmetic flag (restarts buggy-shop)
compiled-cosmetic:
	for flags in none C01 C02 C03 C04 C05; do \
	  BUG_FLAGS=$$flags docker compose up --build --wait -d buggy-shop && \
	  HEAL=on HEAL_LLM=off uv run pytest tests/compiled/buggy_shop -m compiled -p no:cacheprovider \
	    --output test-results/compiled-$$flags --tracing retain-on-failure || exit 1; \
	done

# heal and mask evaluation (no LLM); writes runs/heal-eval/results.json
heal-eval:
	uv run web-qa-agent heal-eval

# the recorded suite (Task 6 flags) replayed with three workers and no LLM; must conclude the same
SUITE_FLAGS ?= B01,B02,B05,B07,B08
suite-replay:
	BUG_FLAGS=$(SUITE_FLAGS) TEST_HOOKS=1 SHOP_DATE=$(SHOP_DATE) docker compose up --build --wait -d \
	  buggy-shop buggy-shop-baseline
	LLM_MODE=replay uv run web-qa-agent suite --target http://localhost:8100 \
	  --stories stories/buggy_shop --only S02,S05,S07 --mode explore --workers 3 \
	  --bug-flags $(SUITE_FLAGS) --reset \
	  --check tests/cassettes/suite/buggy_shop/$(subst $(COMMA),+,$(SUITE_FLAGS))-explore.expected.json
