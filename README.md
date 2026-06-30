# Strata

Strata is a developer tool for building a multi-layer graph of a software system and running agent-based analysis over that graph.

This repository currently contains the early MVP foundation, including project scaffolding, core contracts, and strict `strata.yml` config loading.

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

Create an example config:

```bash
strata init
```

Validate and load config through the CLI:

```bash
strata ingest --config strata.yml
```

Incident sources declared in `strata.yml` can be JSON or CSV files. Supported incident fields are
`incident_id`, `title`, `severity`, `timestamp`, `status`, `linked_services`,
`linked_repositories`, `linked_files`, `tags`, and `summary`.

Persisted findings can be inspected through:

```bash
strata findings list --store-path .strata/findings.json
strata findings show <finding-id> --store-path .strata/findings.json
```

The ownership-weighted debt scoring layer is implemented as pure helpers in
`strata.agents`, with independently tested calculators for complexity, churn,
ownership risk, test gap, incident correlation, and system importance.

The first MVP agent can be run with:

```bash
strata run-agent debt --config strata.yml --store-path .strata/findings.json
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

The API exposes health, graph stats, findings, node lookup, ingestion, and debt-agent
execution endpoints, including `POST /ingest` and `POST /agents/debt/run`.
