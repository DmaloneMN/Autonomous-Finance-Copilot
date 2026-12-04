.PHONY: lock install pre-commit lint format test test-unit test-integration build run run-dev clean

install:
	pip install -e .[dev] -c requirements.lock

pre-commit:
	pre-commit install

lint:
	ruff check src tests
	mypy src

format:
	ruff format src tests

test:
	pytest tests/ -v

test-unit:
	pytest tests/unit/ -v

test-integration:
	pytest tests/integration/ -v

build:
	docker build -t autonomous-finance-copilot:latest .

run:
	docker compose up --build

run-dev:
	uvicorn src.main:app --reload --port 8000

clean:
	find . -type d -name __pycache__ -exec rm -rf {} +
	find . -name '*.pyc' -delete
	rm -rf dist/ build/ .coverage coverage.xml htmlcov/

# Re-pin exact dependency versions after editing pyproject.toml (needs uv: pip install uv)
lock:
	uv pip compile pyproject.toml --python-version 3.11 -o requirements.lock
