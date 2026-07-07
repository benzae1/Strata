# Agents

An agent queries the populated graph store and emits `Finding` objects with
structured evidence. Agents must not modify the graph or call extractors.

Strata uses a shared `HybridAgent` base for agents that have a deterministic
phase plus optional LLM-assisted phases.

## Interface

Hybrid agents follow this convention:

```python
class MyAgent(HybridAgent):
    name: str

    def analyze(
        self,
        *,
        graph_store: GraphStore,
        config: StrataConfig,
    ) -> tuple[Finding, ...]:
        ...
```

`HybridAgent.run()` executes deterministic analysis first. It only runs LLM
phases when both are true:

1. an LLM client was injected at runtime
2. the agent's `llm.enabled` setting is on, unless a caller overrides it

CLI and API callers can override the gate:

- `--llm` or `use_llm=true`: force LLM-enabled execution when the top-level
  `llm:` config is complete
- `--no-llm` or `use_llm=false`: force deterministic-only execution
- no override: respect `strata.yml`

Fully offline usage means omitting the `llm:` block or forcing `--no-llm`.

Supported registered agent names are currently `debt` and `security`.

## `GraphStore` query API

```python
graph_store.list_nodes(node_type="File")
graph_store.list_edges(edge_type="TOUCHED")
graph_store.get_node(node_id)
graph_store.get_neighbors(node_id, edge_type="OWNS")
graph_store.graph_stats()
```

All returned objects are immutable dataclasses (`GraphNode`, `GraphEdge`).
Properties are `dict[str, str]`.

## `Finding` fields

| Field | Type | Description |
|---|---|---|
| `finding_id` | `str` | Deterministic ID via `Finding.create()` or a stable hybrid helper |
| `agent_name` | `str` | The producing agent's stable name |
| `title` | `str` | Short one-line description |
| `severity` | `Severity` | `low`, `medium`, `high`, or `critical` |
| `confidence` | `float` | Confidence score in the 0-1 range |
| `affected_nodes` | `tuple[GraphNodeReference, ...]` | Must be non-empty |
| `summary` | `str` | Short explanation of why the finding matters |
| `evidence` | `tuple[EvidenceItem, ...]` | Must be non-empty |
| `recommendations` | `tuple[Recommendation, ...]` | Must be non-empty |
| `created_at` | `datetime` | When the finding was produced |

### `EvidenceItem` fields

| Field | Type | Description |
|---|---|---|
| `evidence_type` | `str` | Category label such as `"churn"` or `"verification-reasoning"` |
| `label` | `str` | Human-readable short label |
| `value` | `str` | The measured value as a string |
| `source_node_id` | `str \| None` | Graph node the data came from |
| `source_data` | `str \| None` | Inline data if no graph node applies |
| `explanation` | `str \| None` | Optional interpretation sentence |

At least one of `source_node_id` or `source_data` must be provided.

### Provenance

LLM-assisted findings carry a provenance evidence item with `evidence_type`
`"provenance"` and one of these values:

- `deterministic`
- `llm-enriched`
- `llm-generated`
- `llm-verified`

Security findings may also include a `verification-status` evidence item such as
`unverified`, `confirmed`, or `uncertain`.

## Built-in agents

### Debt

The debt agent (`strata.agents.debt.OwnershipWeightedDebtAgent`) uses a
transparent weighted score:

```text
risk_score =
    weights.complexity     * complexity_score
  + weights.churn          * churn_score
  + weights.ownership_risk * ownership_risk_score
  + weights.test_gap       * test_gap_score
  + weights.incident       * incident_score
```

Default weights are `0.25`, `0.25`, `0.20`, `0.15`, and `0.15`.
The debt agent is required by config and is always available to run.

When enabled, its LLM phases can:

- enrich deterministic finding prose
- generate cross-cutting findings from a bounded graph slice

### Security

The security agent (`strata.agents.security.DeterministicSecurityCandidateAgent`)
starts deterministically and emits low-confidence review candidates using:

- sensitive `Resource` dependency names
- files and functions on resolved `CALLS` paths near those services
- churn on auth/crypto/permission-oriented paths
- suspicious imports such as `pickle` or `subprocess`
- security-flavored `INHERITS` relationships

If `agents.security.enabled` is false or omitted, the security agent returns no
findings even when invoked directly.

When LLM verification is enabled, it uses bounded source slices from
`SourceLocator` to classify each candidate as:

- `confirmed`: retained, upgraded in confidence, and given an LLM fix
- `dismissed`: suppressed, with a dismissal audit record retained by the agent
- `uncertain`: kept as low-confidence human-review work

Grounding still applies: retained reasoning evidence must cite supplied node IDs
and line ranges within the bounded slices.

## Runtime surfaces

CLI:

```bash
strata run-agent debt --config strata.yml
strata run-agent security --config strata.yml --no-llm
strata run-agent security --config strata.yml --llm
```

API:

- `POST /agents/debt/run`
- `POST /agents/security/run`

Both run endpoints accept `use_llm: true | false | null`.

## Adding a new agent

1. Implement the agent class in `strata/agents/`.
2. Export it from `strata/agents/__init__.py`.
3. Register it in the shared runtime runner.
4. Add CLI/API coverage through the shared agent execution path.
5. Write tests for emitted findings, thresholds, evidence, and LLM gating.

See [`strata/examples/example_agent.py`](../strata/examples/example_agent.py)
for a minimal compilable agent example.
