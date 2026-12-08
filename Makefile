.PHONY: install-global test lint eval eval-papers eval-synthetic eval-table eval-deps eval-cascade eval-corpus eval-quotes eval-fast eval-holdout-dev web serve examples e2e

# Tools come from the project's virtual environment when it exists (VENV=... to use another);
# otherwise from PATH, as in CI.
VENV ?= .venv
BIN := $(if $(wildcard $(VENV)/bin/python),$(VENV)/bin/,)

install-global:
	./scripts/install.sh

test:
	$(BIN)pytest -q

lint:
	$(BIN)ruff check .
	$(BIN)ruff format --check .

eval:
	@test -n "$(MODEL)" || { echo "usage: make eval MODEL=<model>"; exit 2; }
	$(BIN)python evals/run.py --model "$(MODEL)" $(ARGS)

eval-papers:
	@test -n "$(MODEL)" || { echo "usage: make eval-papers MODEL=<model>"; exit 2; }
	$(BIN)python evals/papers.py --model "$(MODEL)" $(ARGS)

eval-synthetic:
	@test -n "$(MODEL)" || { echo "usage: make eval-synthetic MODEL=<model>"; exit 2; }
	$(BIN)python evals/papers.py --set synthetic --model "$(MODEL)" $(ARGS)

eval-deps:
	@test -n "$(MODEL)" || { echo "usage: make eval-deps MODEL=<model> [ARGS=--llm]"; exit 2; }
	python evals/deps/score.py --model "$(MODEL)" $(ARGS)

eval-cascade:
	$(BIN)python evals/cascade/run.py
	$(BIN)python evals/cascade/overprop.py $(ARGS)

eval-corpus:
	$(BIN)python evals/corpus/run.py recall
	$(BIN)python evals/corpus/run.py scale
	@if test -n "$(MODEL)"; then $(BIN)python evals/corpus/run.py check --model "$(MODEL)"; fi

eval-quotes:
	$(BIN)python evals/quotes/run.py --model "$(or $(MODEL),demo)" $(ARGS)

eval-fast:
	@test -n "$(MODEL)" || { echo "usage: make eval-fast MODEL=<model> [BUDGET=300] [CONCURRENCY=24]"; exit 2; }
	$(BIN)python evals/fast.py --model "$(MODEL)" --budget $(or $(BUDGET),300) --concurrency $(or $(CONCURRENCY),24) $(ARGS)

eval-holdout-dev:
	$(BIN)python evals/holdout/score.py evals/holdout/configs/$(or $(CONFIG),primary).json --dev $(ARGS)

eval-table:
	$(BIN)python evals/papers.py --table

web:
	cd web && npm install --no-audit --no-fund && npx tsc -b --noEmit && npx vite build

serve:
	$(BIN)texclaim serve --open

examples:
	$(BIN)python examples/build_examples.py

e2e:
	$(BIN)pytest -q tests/e2e
