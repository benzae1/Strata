# Architecture

## Pipeline

Every ingestion and analysis flow follows this layered pipeline:

```text
Data sources (Git, config YAML, incident files, ...)
  |
Extractors          strata.extractors
  |
Canonical events    strata.core.events.CanonicalEvent
  |
Graph projectors    strata.graph.projectors
  |
Graph store         strata.graph.store.GraphStore
  |
Agents              strata.agents
  |
Findings            strata.core.findings.Finding
  |
API / CLI / UI      strata.api / strata.cli / strata.ui
```

Layers communicate through their defined contracts. An extractor never writes to
the graph directly. An agent never calls an extractor. API and UI modules do not
contain business logic.

## Package Responsibilities

| Package | Responsibility |
|---|---|
| `strata.core` | Shared contracts: events, findings, IDs, graph mutations, extractor/agent protocols |
| `strata.config` | Parse and validate `strata.yml`; produce `StrataConfig` |
| `strata.extractors` | Read data sources; emit `CanonicalEvent` lists |
| `strata.graph` | Projectors, graph store adapters, ingestion orchestration, finding persistence |
| `strata.agents` | Query the graph; produce `Finding` objects with evidence |
| `strata.api` | FastAPI routes; serialize internal models to JSON |
| `strata.cli` | Typer commands wrapping ingestion, agents, inspection, and UI startup |
| `strata.ui` | Jinja2 server-rendered pages consuming the API service layer |
| `strata.llm` | Optional LLM client abstraction, providers, cache, and audit support |
| `strata.examples` | Compilable template implementations for new extractors and agents |

## Key Invariants

- **Extractors are read-only.** They receive an `ExtractContext` and return a
  list of events. They do not touch the graph.
- **Projectors are deterministic.** Given the same event list, a projector must
  produce the same `GraphMutationBatch`. Projectors do not fetch external data.
- **Graph mutations are idempotent.** Applying the same batch twice must leave
  the graph identical to applying it once.
- **Findings include evidence.** An agent that emits a `Finding` without evidence
  violates the contract.
- **IDs are deterministic.** Use stable keys and helpers from `strata.core.ids`
  instead of random UUIDs.
- **LLM use is optional and gated.** Hybrid agents run deterministic analysis
  first and use an injected LLM client only when config or caller overrides allow it.

## Main Runtime Flow

`strata.graph.ingestion.IngestionService` wires ingestion together:

1. Load and validate `strata.yml`.
2. Build a graph store from config, environment overrides, or explicit injection.
3. Run registered extractors and collect all `CanonicalEvent` objects.
4. Project events with `ConfigEventProjector`.
5. Apply the resulting `GraphMutationBatch` to the graph store.
6. Return an `IngestionSummary`.

Agent execution happens after ingestion. The shared runtime runner:

1. Looks up the registered agent by stable name.
2. Applies `--llm` / `--no-llm` or API `use_llm` overrides.
3. Builds an LLM client only when the effective config requires one.
4. Runs the agent against the populated graph store.
5. Projects findings into the graph when called by CLI/API flows.
6. Saves agent findings to the communal local findings store when requested.

## Extending The System

| To add... | Read |
|---|---|
| A new data source | [extractors.md](extractors.md) |
| A new analysis | [agents.md](agents.md) |
| A new graph adapter | [graph-schema.md](graph-schema.md#adapters) |
| A new config field | [config.md](config.md) |
| API or UI behavior | [api-ui.md](api-ui.md) |

## Accuracy Checklist

When public behavior changes, check the docs against these source files:

| Surface | Source of truth |
|---|---|
| CLI commands and flags | `strata/cli/main.py` |
| Config schema and defaults | `strata/config/loader.py`, `strata/config/models.py` |
| Canonical event projection | `strata/graph/projectors.py` |
| Graph adapter selection | `strata/graph/factory.py` |
| Agent names and LLM gating | `strata/agents/runtime.py`, `strata/agents/hybrid.py` |
| API routes and payloads | `strata/api/app.py`, `strata/api/models.py` |
| UI routes | `strata/ui/routes.py` |

Run `pytest tests/test_docs_examples.py` after documentation changes that touch
examples, links, or required doc coverage.
