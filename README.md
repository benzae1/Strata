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
| [docs/cli.md](docs/cli.md) | CLI commands, install flow, quickstart, and common workflows |
| [docs/extractors.md](docs/extractors.md) | Extractor protocol, canonical events, how to add a new extractor |
| [docs/agents.md](docs/agents.md) | Agent interface, debt scoring, how to add a new agent |

## Requirements

- Python 3.11+

## Local Development

```bash
python -m pip install -e ".[dev]"
```

### Windows one-step install

If you're developing on Windows and want editable install plus PATH setup in one step,
run this from `cmd.exe` at the repo root:

```cmd
scripts\install-windows.cmd
```

To include extras:

```cmd
scripts\install-windows.cmd --extras llm-openai
scripts\install-windows.cmd --extras dev,llm-openai
```

This installs Strata with `pip install --user -e ...`, adds the user Scripts
directory to your persistent PATH, and updates the current `cmd.exe` session too.

## Usage

### Create an example config

```bash
strata init
strata init --with-llm-local
strata config template --output strata.yml
strata config validate --config strata.yml
```

### Run ingestion

```bash
strata ingest --config strata.yml
```

### Run an agent

```bash
strata run-agent debt --config strata.yml --store-path .strata/findings.json
strata run-agent security --config strata.yml --store-path .strata/findings.json --no-llm
strata run debt --config strata.yml
strata run security --config strata.yml --no-llm
```

Use `--llm` to force LLM use for a hybrid agent when the config is otherwise complete, or
`--no-llm` to force deterministic-only behavior even if `strata.yml` enables LLM verification.
Running fully offline is simply `--no-llm`, or omitting the `llm:` block entirely.

When multiple agents write to the same findings store, Strata now keeps a communal
store: rerunning one agent replaces only that agent's findings and preserves the
latest results from every other agent already in the file.

### Run all agents into one communal store

```bash
strata run-all-agents --config strata.yml --store-path .strata/findings.json
strata run all --config strata.yml
```

This runs every registered agent and merges their latest findings into the same
communal findings store used by the UI.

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

### Start the UI with preloaded data

If you already have a `strata.yml` and findings JSON file, you can start the UI
without manual API POST calls:

```bash
strata ui --config strata.yml --findings-store-path .strata/findings.json --port 8765
strata-ui --config strata.yml --findings-store-path .strata/findings.json --port 8765
```

This ingests the config into the in-memory API service before startup and points
the UI at the chosen findings store. If you use the default communal store path,
the UI will show the latest saved findings from every agent that has been run
into that file. Then open `http://127.0.0.1:8765/ui/`.

### Windows PATH setup

If you prefer the manual route, or want to verify where the installer wrote scripts:

After installing Strata in editable mode:

```bash
python -m pip install -e .
```

find your Python scripts directory:

```bash
python -c "import sysconfig; print(sysconfig.get_path('scripts'))"
```

In `cmd.exe`, add that directory to the current session:

```cmd
set PATH=%PATH%;C:\Path\To\Python\Scripts
```

To persist it for future `cmd.exe` windows:

```cmd
setx PATH "%PATH%;C:\Path\To\Python\Scripts"
```

After reopening the terminal, both `strata` and `strata-ui` should be available.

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
