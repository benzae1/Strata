# Architecture

## Pipeline

Every ingestion run follows this fixed pipeline:

```
Data sources (Git, config YAML, incident files, …)
  ↓
Extractors          strata.extractors
  ↓
Canonical events    strata.core.events.CanonicalEvent
  ↓
Graph projectors    strata.graph.projectors
  ↓
Graph store         strata.graph.store.GraphStore
  ↓
Agents              strata.agents
  ↓
Findings            strata.core.findings.Finding
  ↓
API / CLI / UI      strata.api / strata.cli / strata.ui
```

Layers must only communicate through their defined contracts. An extractor never
writes to the graph directly. An agent never calls an extractor. The API never
contains business logic.

## Package Responsibilities

| Package | Responsibility |
|---|---|
| `strata.core` | Shared contracts: events, findings, IDs, graph mutations, extractor/agent protocols |
| `strata.config` | Parse and validate `strata.yml`; produce `StrataConfig` |
| `strata.extractors` | Read data sources; emit `CanonicalEvent` lists |
| `strata.graph` | Projectors, graph store adapters, ingestion orchestration |
| `strata.agents` | Query the graph; produce `Finding` objects with evidence |
| `strata.api` | FastAPI routes; serialise internal models to JSON |
| `strata.cli` | Typer commands wrapping ingestion, agents, and inspection |
| `strata.ui` | Jinja2 server-rendered pages consuming the API service layer |
| `strata.examples` | Compilable template implementations for new extractors and agents |

## Key Invariants

- **Extractors are read-only.** They receive an `ExtractContext` (config + timestamp)
  and return a list of events. They do not touch the graph.

- **Projectors are deterministic.** Given the same event list, a projector must
  produce the same `GraphMutationBatch`. Projectors do not fetch external data.

- **Graph mutations are idempotent.** Upsert semantics: applying the same batch
  twice must leave the graph identical to applying it once.

- **Findings include evidence.** An agent that emits a `Finding` without evidence
  items violates the contract.

- **IDs are deterministic.** Never use random UUIDs for entities that can be
  identified by stable keys. See `strata.core.ids` for helpers.

## Extending the System

| To add… | Read |
|---|---|
| A new data source | [extractors.md](extractors.md) |
| A new analysis | [agents.md](agents.md) |
| A new graph adapter | [graph-schema.md](graph-schema.md#adapters) |
| A new config field | [config.md](config.md) |

## `IngestionService` Orchestration

`strata.graph.ingestion.IngestionService` wires the pipeline together:

1. Load config from `strata.yml`
2. Build a graph store (from config or explicit injection)
3. Run each registered extractor; collect all `CanonicalEvent` objects
4. Pass the combined event list to the projector (`ConfigEventProjector`)
5. Apply the resulting `GraphMutationBatch` to the graph store
6. Return an `IngestionSummary`

Agents run after ingestion. They query the already-populated graph store and
return findings; they do not modify the pipeline.
