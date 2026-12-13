.PHONY: install test lint format

install:
	python -m pip install -e ".[dev,analysis]"

test:
	pytest --cov=opinion_morality --cov-report=term-missing

lint:
	ruff check .
	ruff format --check .
	mypy src

format:
	ruff check --fix .
	ruff format .

