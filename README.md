# Strata

Strata is a developer tool for building a multi-layer graph of a software system and running agent-based analysis over that graph.

This repository currently contains Step 01 of the MVP: project scaffolding with a CLI, API app, and test/tooling setup.

## Requirements

- Python 3.11+

## Local Development

Install the project in editable mode with development tooling:

```bash
python -m pip install -e ".[dev]"
```

Run the CLI help:

```bash
strata --help
```

Run a stub command:

```bash
strata graph stats
```

Run the test suite:

```bash
pytest
```

Run linting:

```bash
ruff check .
```

Run type checking:

```bash
mypy strata
```

Import or serve the FastAPI app locally:

```bash
python -c "from strata.api.app import app; print(app.title)"
uvicorn strata.api.app:app --reload
```
