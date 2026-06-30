# Agents

An agent queries the populated graph store and emits `Finding` objects with
structured evidence. Agents must not modify the graph or call extractors.

## Interface

There is no formal `Agent` protocol in the codebase yet; follow this convention:

```python
class MyAgent:
    name: str  # stable agent name used in finding IDs and logs

    def run(
        self,
        *,
        graph_store: GraphStore,
        config: StrataConfig,
    ) -> tuple[Finding, ...]:
        ...
```

## `GraphStore` query API

```python
graph_store.list_nodes(node_type="File")          # all nodes, optionally filtered
graph_store.list_edges(edge_type="TOUCHED")       # all edges, optionally filtered
graph_store.get_node(node_id)                     # single node or None
graph_store.get_neighbors(node_id, edge_type=…)   # outward neighbours
graph_store.graph_stats()                         # counts by type
```

All returned objects are immutable dataclasses (`GraphNode`, `GraphEdge`).
Properties are `dict[str, str]` — all values are strings.

## `Finding` fields

| Field | Type | Description |
|---|---|---|
| `finding_id` | `str` | Deterministic ID via `Finding.create()` |
| `agent_name` | `str` | The `name` attribute of the producing agent |
| `title` | `str` | Short one-line description |
| `severity` | `Severity` | `low`, `medium`, `high`, or `critical` |
| `confidence` | `float` (0–1) | How confident the agent is in the finding |
| `affected_nodes` | `tuple[GraphNodeReference, …]` | Must be non-empty |
| `summary` | `str` | One paragraph explaining *why* this is a problem |
| `evidence` | `tuple[EvidenceItem, …]` | Must be non-empty |
| `recommendations` | `tuple[Recommendation, …]` | Must be non-empty |
| `created_at` | `datetime` | When the finding was generated |

### `EvidenceItem` fields

| Field | Type | Description |
|---|---|---|
| `evidence_type` | `str` | Category label, e.g. `"churn"`, `"ownership"` |
| `label` | `str` | Human-readable short label |
| `value` | `str` | The measured value as a string |
| `source_node_id` | `str \| None` | Graph node the data came from |
| `source_data` | `str \| None` | Inline data if no graph node applies |
| `explanation` | `str \| None` | Optional interpretation sentence |

At least one of `source_node_id` or `source_data` must be provided.

### `Recommendation` fields

| Field | Type | Description |
|---|---|---|
| `summary` | `str` | Short title for the recommendation |
| `action` | `str` | Concrete action the developer should take |
| `priority` | `str` | Free-form priority label, e.g. `"high"`, `"medium"` |

## Debt scoring (reference)

The debt agent (`strata.agents.debt.OwnershipWeightedDebtAgent`) uses this
formula:

```
risk_score =
    weights.complexity     * complexity_score
  + weights.churn          * churn_score
  + weights.ownership_risk * ownership_risk_score
  + weights.test_gap       * test_gap_score
  + weights.incident       * incident_score
```

Default weights: `complexity=0.25, churn=0.25, ownership_risk=0.20,
test_gap=0.15, incident=0.15`.

### Signal calculators (all in `strata.agents.debt_signals`)

| Signal | Input | Output range | Notes |
|---|---|---|---|
| `calculate_complexity_score` | cyclomatic + cognitive complexity + line count | 0–1 | Normalised against configurable high-water marks |
| `calculate_churn_score` | commit count, window days | 0–1 | Annualised rate |
| `calculate_ownership_risk_score` | contributor count, primary-owner share | 0–1 | High share = single point of failure; low share = diffused ownership |
| `calculate_test_gap_score` | direct test count, nearby test count | 0–1 | 0 tests → 1.0 |
| `calculate_incident_correlation_score` | total incidents, recent incidents | 0–1 | Exponential decay on recency |
| `calculate_system_importance_score` | capability count, dependent services | 0–1 | Used for finding prioritisation; not in weighted score |

`calculate_weighted_debt_score(signals, weights)` returns a `WeightedDebtScore`
with `.score` (0–1) and per-signal breakdown.

### Severity mapping

| Score | Severity |
|---|---|
| ≥ `high_risk + 0.10` or ≥ 0.90 | `critical` |
| ≥ `high_risk` | `high` |
| ≥ `medium_risk` | `medium` |
| below | `low` (and the finding is suppressed) |

Findings with score below `medium_risk` are not emitted at all.

### Confidence

Confidence is `min(1.0, 0.35 + 0.10 × available_signal_count)`. A file with
all six signals populated reaches `0.35 + 0.60 = 0.95`.

## How to add a new agent

**1. Create the agent class** in `strata/agents/`.

```python
# strata/agents/my_agent.py
from __future__ import annotations
from strata.config.models import StrataConfig
from strata.core.findings import EvidenceItem, Finding, Recommendation, Severity
from strata.core.references import GraphNodeReference
from strata.graph.store import GraphStore

class MyAgent:
    name = "my-agent"

    def run(
        self,
        *,
        graph_store: GraphStore,
        config: StrataConfig,
    ) -> tuple[Finding, ...]:
        findings: list[Finding] = []
        for node in graph_store.list_nodes(node_type="Service"):
            # … analyse node …
            findings.append(
                Finding.create(
                    agent_name=self.name,
                    title="…",
                    severity=Severity.MEDIUM,
                    confidence=0.75,
                    affected_nodes=(
                        GraphNodeReference(
                            node_id=node.node_id,
                            node_type=node.node_type,
                            labels=node.labels,
                        ),
                    ),
                    summary="…",
                    evidence=(
                        EvidenceItem(
                            evidence_type="my-type",
                            label="My measure",
                            value="42",
                            source_node_id=node.node_id,
                        ),
                    ),
                    recommendations=(
                        Recommendation(
                            summary="Do X",
                            action="Specifically, do X by doing Y.",
                            priority="medium",
                        ),
                    ),
                )
            )
        return tuple(findings)
```

**2. Export from `strata/agents/__init__.py`.**

**3. Call from the CLI or API** the same way `OwnershipWeightedDebtAgent` is
called in `strata/api/services.py`:

```python
findings = MyAgent().run(graph_store=self.graph_store, config=config)
```

**4. Write tests** covering:
- Findings emitted for a known graph state
- Empty result when thresholds are not exceeded
- Evidence content and affected node IDs

## Full compilable example

See [`strata/examples/example_agent.py`](../strata/examples/example_agent.py).
