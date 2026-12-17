.PHONY: setup lint fmt test e2e up down smoke budget replay compile compiled-test compiled-cosmetic \
	heal-eval suite-replay suite-shop resume-kill resume-continue resume-test chaos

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
SUITE_ARGS = --target http://localhost:8100 --stories stories/buggy_shop --only S02,S05,S07 \
	--mode explore --workers 3 --bug-flags $(SUITE_FLAGS)
SUITE_EXPECTED = tests/cassettes/suite/buggy_shop/$(subst $(COMMA),+,$(SUITE_FLAGS))-explore.expected.json

suite-shop:
	BUG_FLAGS=$(SUITE_FLAGS) TEST_HOOKS=1 SHOP_DATE=$(SHOP_DATE) docker compose up --build --wait -d \
	  buggy-shop buggy-shop-baseline

suite-replay: suite-shop
	LLM_MODE=replay uv run web-qa-agent suite $(SUITE_ARGS) --reset --check $(SUITE_EXPECTED)

# The recorded suite replayed clean, then with every fault kind (faults/chaos.toml, plus
# faults/browser-crash.toml on its own) and with a worker that crashes twice
# (faults/double-crash.toml); prints the recovery table. No LLM.
chaos: suite-shop
	uv run web-qa-agent chaos --expected $(SUITE_EXPECTED) --spec faults/chaos.toml \
	  --spec faults/browser-crash.toml --spec faults/double-crash.toml -- $(SUITE_ARGS)

# The recorded suite, frozen after its 4th finished flow and killed with SIGKILL (exits 137).
# Each kill uses a new folder (RESUME_DIR, or runs/resume-demo-<time>); its name is kept in
# runs/resume-demo.last for resume-continue.
RESUME_DIR ?=
resume-kill: suite-shop
	dir="$(RESUME_DIR)"; [ -n "$$dir" ] || dir="runs/resume-demo-$$(date +%Y%m%dT%H%M%S)"; \
	mkdir -p runs; echo "$$dir" > runs/resume-demo.last; \
	LLM_MODE=replay WEB_QA_FREEZE_AT=flow.end:4 uv run web-qa-agent suite $(SUITE_ARGS) --reset \
	  --run-dir "$$dir" & \
	for i in $$(seq 900); do [ -f "$$dir/frozen" ] && break; sleep 1; done; \
	pid=$$(sed -n 's/^pid=//p' "$$dir/frozen"); kill -KILL $$pid; \
	echo "sent SIGKILL to the suite process $$pid after $$(head -1 "$$dir/frozen")"; \
	wait; exit 137

# SIGKILL the recorded suite after 4 flows, mid-reproduction and mid-judge; resume each (no LLM)
resume-test: suite-shop
	uv run pytest tests/e2e/test_resume.py -m resume -p no:cacheprovider

# Resume the killed run: same conclusions as the recording, no finished work repeated.
resume-continue: suite-shop
	dir="$(RESUME_DIR)"; [ -n "$$dir" ] || dir="$$(cat runs/resume-demo.last)"; \
	WEB_QA_CASSETTE_LOG="$$dir/hits-after-resume.jsonl" LLM_MODE=replay \
	  uv run web-qa-agent suite $(SUITE_ARGS) --reset --resume "$$dir" --check $(SUITE_EXPECTED) && \
	uv run web-qa-agent audit-resume "$$dir" --hits "$$dir/hits-after-resume.jsonl"
