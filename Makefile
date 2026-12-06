.PHONY: install-global test lint eval eval-papers eval-synthetic eval-table eval-deps web serve examples e2e

install-global:
	./scripts/install.sh

test:
	pytest -q

lint:
	ruff check .
	ruff format --check .

eval:
	@test -n "$(MODEL)" || { echo "usage: make eval MODEL=<model>"; exit 2; }
	python evals/run.py --model "$(MODEL)" $(ARGS)

eval-papers:
	@test -n "$(MODEL)" || { echo "usage: make eval-papers MODEL=<model>"; exit 2; }
	python evals/papers.py --model "$(MODEL)" $(ARGS)

eval-synthetic:
	@test -n "$(MODEL)" || { echo "usage: make eval-synthetic MODEL=<model>"; exit 2; }
	python evals/papers.py --set synthetic --model "$(MODEL)" $(ARGS)

eval-deps:
	@test -n "$(MODEL)" || { echo "usage: make eval-deps MODEL=<model> [ARGS=--llm]"; exit 2; }
	python evals/deps/score.py --model "$(MODEL)" $(ARGS)

eval-table:
	python evals/papers.py --table

web:
	cd web && npm install --no-audit --no-fund && npx tsc -b --noEmit && npx vite build

serve:
	texclaim serve --open

examples:
	python examples/build_examples.py

e2e:
	pytest -q tests/e2e
