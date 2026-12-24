.PHONY: help init lint typecheck test coverage docs-serve docs-build docs-lint demos

help:
	@echo "Usage: make [target]"
	@echo ""
	@echo "Targets:"
	@echo "  init        Initialize environment and set up git hooks"
	@echo "  lint        Run ruff check linter"
	@echo "  typecheck   Run static type checker"
	@echo "  test        Run pytest unit/integration tests"
	@echo "  coverage    Run tests and print diff coverage report"
	@echo "  docs-serve  Run local documentation server"
	@echo "  docs-build  Build documentation in strict mode"
	@echo "  docs-lint   Audit documentation Markdown and rendered HTML"
	@echo "  demos       Regenerate animated VHS terminal demo GIFs"
	@echo "  help        Show this help message"

init:
	uv sync --all-packages --all-extras --group dev
	git config core.hooksPath .githooks

lint:
	uv run --frozen python scripts/sync_uv_lock.py --check
	uv run ruff check .
	uv run python scripts/lint_tests.py

typecheck:
	uv run ty check

test:
	uv run pytest -n auto

coverage:
	uv run pytest -n auto --cov --cov-report=xml
	uv run diff-cover coverage.xml --compare-branch=origin/main

docs-serve:
	uv run --group docs mkdocs serve

docs-build:
	uv run --group docs mkdocs build --strict

docs-lint:
	uv run --group docs python scripts/lint_docs.py

demos:
	./demos/generate_demos.sh
