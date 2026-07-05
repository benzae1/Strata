# Strata

Strata builds a multi-layer graph of a software system and runs agent-based analysis over it.

The current agent set includes:

- an **Ownership-Weighted Technical Debt** scorer that combines code complexity, Git churn,
  ownership diffusion, test gaps, and incident history into explainable findings
- a **Security Review Candidate** agent that surfaces suspicious code paths and can optionally
  verify them with an LLM using bounded source slices

## Documentation

| Doc | Contents |
|---|---|
| [docs/architecture.md](docs/architecture.md) | Pipeline, module boundaries, key invariants |
| [docs/graph-schema.md](docs/graph-schema.md) | Node types, edge types, ID conventions, graph adapters |
| [docs/config.md](docs/config.md) | Full `strata.yml` reference |
| [docs/extractors.md](docs/extractors.md) | Extractor protocol, canonical events, how to add a new extractor |
| [docs/agents.md](docs/agents.md) | Agent interface, debt scoring, how to add a new agent |

## Requirements

- Python 3.11+

## Local Development

```bash
python -m pip install -e ".[dev]"
```

## Usage

### Create an example config

```bash
strata init
```

### Run ingestion

```bash
strata ingest --config strata.yml
```

### Run an agent

```bash
strata run-agent debt --config strata.yml --store-path .strata/findings.json
strata run-agent security --config strata.yml --store-path .strata/findings.json --no-llm
```

Use `--llm` to force LLM use for a hybrid agent when the config is otherwise complete, or
`--no-llm` to force deterministic-only behavior even if `strata.yml` enables LLM verification.
Running fully offline is simply `--no-llm`, or omitting the `llm:` block entirely.

### Inspect findings

```bash
strata findings list --store-path .strata/findings.json
strata findings show <finding-id> --store-path .strata/findings.json
```

### Inspect graph stats

```bash
strata graph stats
```

### Serve the API

```bash
uvicorn strata.api.app:app --reload
```

The API exposes `/health`, `/graph/stats`, `/findings`, `/findings/{id}`,
`/nodes/{id}`, `/ingest`, `/agents/debt/run`, and `/agents/security/run`.

Hybrid-agent run endpoints accept `use_llm: true | false | null`:

- `true`: force LLM execution when the top-level `llm` config is complete
- `false`: force deterministic-only execution
- `null` or omitted: respect `strata.yml`

### Open the UI

With the API running, visit `http://localhost:8000/ui/` to browse findings,
evidence chains, provenance badges, confidence, and graph stats.

## Incident files

Incident sources declared in `strata.yml` can be JSON or CSV files.
Supported fields: `incident_id`, `title`, `severity`, `timestamp`, `status`,
`linked_services`, `linked_repositories`, `linked_files`, `tags`, `summary`.

## Persistent graph

By default Strata uses an in-memory graph that resets on each run. To persist:

```yaml
graph_store:
  adapter: sqlite
  path: ./strata.db
```

Or set `STRATA_GRAPH_ADAPTER=sqlite` and `STRATA_GRAPH_PATH=./strata.db`.

## Tests

```bash
pytest
```

## Linting

```bash
ruff check .
```

## Type checking

```bash
mypy strata
```
