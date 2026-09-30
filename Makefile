# Windows has no make: run the commands on the right-hand side directly, e.g.
#   uv run pytest -q; uv run ruff check .
.PHONY: check test lint fmt eval

check: test lint   ## uv run pytest -q; uv run ruff check .

test:              ## uv run pytest -q
	uv run pytest -q

lint:              ## uv run ruff check .
	uv run ruff check .

fmt:               ## uv run ruff check . --fix
	uv run ruff check . --fix

eval:              ## uv run jh --fake-llm eval
	uv run jh --fake-llm eval
