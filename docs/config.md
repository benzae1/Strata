# Configuration Reference

Strata reads one `strata.yml` file. Relative paths are resolved from the
directory that contains that file, not from your current shell directory.

## Fastest way to start

Create a starter config:

```bash
strata init
```

Create a starter config with a local LLM block:

```bash
strata init --with-llm-local
```

Validate a config before running ingest or agents:

```bash
strata config validate --config strata.yml
```

If you want to print a template instead of writing one to disk:

```bash
strata config template
strata config template --with-llm-local
```

## Full example

```yaml
system:
  name: demo-commerce

repositories:
  - name: billing-service
    path: ./billing-service
    service: billing

services:
  - id: billing
    name: Billing Service
    owns:
      team: payments
    depends_on:
      - postgres-billing
      - kafka-payments

teams:
  - id: payments
    name: Payments Team
    members:
      - alice@example.com
      - bob@example.com

capabilities:
  - id: payments
    name: Payments
    implemented_by:
      - billing

incidents:
  - path: ./incidents.json

agents:
  debt:
    enabled: true
    thresholds:
      high_risk: 0.75
      medium_risk: 0.5
    weights:
      complexity: 0.25
      churn: 0.25
      ownership_risk: 0.20
      test_gap: 0.15
      incident: 0.15
    llm:
      enabled: true
      max_findings: 3

  security:
    enabled: true
    thresholds:
      high_priority: 0.75
      candidate: 0.45
    weights:
      sensitive_dependency: 0.30
      call_path: 0.25
      risky_change_surface: 0.20
      unsafe_import: 0.15
      risky_inheritance: 0.10
    llm:
      enabled: true
      max_findings: 3

llm:
  enabled: true
  provider: local
  model: gemma4:latest
  base_url: http://localhost:11434/v1
  max_output_tokens: 512
  prompt_version: 2026-07-local-v1
  cache:
    enabled: true
    path: .strata/llm-cache.json
    max_tokens_per_run: 50000
    record: true
    record_path: .strata/llm-fixtures.json
    audit_log_path: .strata/llm-audit.jsonl

extractors:
  git:
    enabled: true
    churn_window_days: 90
    strict_paths: false

graph_store:
  adapter: sqlite
  path: .strata/graph.db
```

## Root keys

Accepted top-level keys:

- `system`
- `repositories`
- `services`
- `teams`
- `capabilities`
- `incidents`
- `agents`
- `llm`
- `extractors`
- `graph_store`

Unknown keys are rejected during validation.

## `system`

| Field | Type | Required | Description |
|---|---|---|---|
| `name` | string | yes | Human-readable system name shown in summaries and findings |

## `repositories[]`

| Field | Type | Required | Description |
|---|---|---|---|
| `name` | string | yes | Stable repository name used in deterministic IDs |
| `path` | path | yes | Local repository path |
| `service` | string | yes | Must match a `services[].id` value |
| `coverage` | path | no | Coverage.py JSON report for measured statement coverage |

Run `coverage json` from the repository root and set `coverage` to the report path.
The config file's directory is the base for the report path. File paths inside the
report are relative to the repository root.

## `services[]`

| Field | Type | Required | Description |
|---|---|---|---|
| `id` | string | yes | Stable service identifier |
| `name` | string | yes | Human-readable service name |
| `owns.team` | string | yes | Must match a `teams[].id` value |
| `depends_on` | list[string] | no | Resource IDs such as databases, queues, or external systems |

## `teams[]`

| Field | Type | Required | Description |
|---|---|---|---|
| `id` | string | yes | Stable team identifier |
| `name` | string | yes | Human-readable team name |
| `members` | list[string] | no | Email addresses used to create engineer nodes |

## `capabilities[]`

| Field | Type | Required | Description |
|---|---|---|---|
| `id` | string | yes | Stable capability identifier |
| `name` | string | yes | Human-readable capability name |
| `implemented_by` | list[string] | no | Service IDs that implement the capability |

## `incidents[]`

| Field | Type | Required | Description |
|---|---|---|---|
| `path` | path | yes | JSON or CSV incident file |

### Incident file format

JSON example:

```json
[
  {
    "incident_id": "INC-001",
    "title": "Payment processing outage",
    "severity": "high",
    "timestamp": "2026-07-01T03:00:00Z",
    "status": "resolved",
    "linked_services": ["billing"],
    "linked_repositories": ["billing-service"],
    "linked_files": ["billing-service:billing/payment_rules.py"],
    "tags": ["payments", "outage"],
    "summary": "Payment rules returned 500 for all card types."
  }
]
```

Only `incident_id` and `title` are required. Unknown fields are ignored.

## `agents.debt`

| Field | Type | Required | Default | Description |
|---|---|---|---|---|
| `enabled` | bool | yes | none | Enables the debt agent |
| `thresholds.high_risk` | float | yes | none | Score at or above this becomes high severity |
| `thresholds.medium_risk` | float | yes | none | Score at or above this becomes medium severity |
| `weights.complexity` | float | no | `0.25` | Complexity contribution |
| `weights.churn` | float | no | `0.25` | Churn contribution |
| `weights.ownership_risk` | float | no | `0.20` | Ownership diffusion contribution |
| `weights.test_gap` | float | no | `0.15` | Test gap contribution |
| `weights.incident` | float | no | `0.15` | Incident correlation contribution |
| `llm.enabled` | bool | no | `false` | Enables optional LLM enrichment/generation |
| `llm.provider` | string | no | top-level provider | Optional per-agent provider override |
| `llm.model` | string | no | top-level model | Optional per-agent model override |
| `llm.confidence_cap` | float | no | `0.6` | Caps confidence of LLM-assisted findings |
| `llm.max_findings` | int | no | `5` | Max findings sent for LLM assistance |

`medium_risk` must be less than or equal to `high_risk`.

## `agents.security`

| Field | Type | Required | Default | Description |
|---|---|---|---|---|
| `enabled` | bool | no | `false` | Enables the security agent |
| `thresholds.high_priority` | float | no | `0.75` | Score at or above this becomes high priority |
| `thresholds.candidate` | float | no | `0.45` | Score at or above this becomes a candidate |
| `weights.sensitive_dependency` | float | no | `0.30` | Sensitive dependency contribution |
| `weights.call_path` | float | no | `0.25` | Suspicious call-path contribution |
| `weights.risky_change_surface` | float | no | `0.20` | Churn/change-surface contribution |
| `weights.unsafe_import` | float | no | `0.15` | Unsafe import contribution |
| `weights.risky_inheritance` | float | no | `0.10` | Risky inheritance contribution |
| `llm.enabled` | bool | no | `false` | Enables optional LLM verification |
| `llm.provider` | string | no | top-level provider | Optional per-agent provider override |
| `llm.model` | string | no | top-level model | Optional per-agent model override |
| `llm.confidence_cap` | float | no | `0.6` | Caps confidence of LLM-assisted findings |
| `llm.max_findings` | int | no | `5` | Max candidates sent for LLM assistance |

`candidate` must be less than or equal to `high_priority`.

## `llm`

This is the shared provider configuration used when an agent runs with LLM
assistance.

| Field | Type | Required | Default | Description |
|---|---|---|---|---|
| `enabled` | bool | no | `false` | Enables top-level LLM support |
| `provider` | string | no | `anthropic` | `anthropic`, `openai`, or `local` |
| `model` | string | when enabled | none | Model name |
| `base_url` | string | for `provider: local` | none | OpenAI-compatible base URL |
| `api_key_env` | string | no | none | Environment variable name for API key lookup |
| `max_output_tokens` | int | no | `1024` | Max generated tokens |
| `prompt_version` | string | when enabled | none | Prompt version string stored with requests |

### `llm.cache`

| Field | Type | Required | Default | Description |
|---|---|---|---|---|
| `enabled` | bool | no | `false` | Enables content-addressed caching |
| `path` | path | no | none | Cache file path |
| `max_tokens_per_run` | int | no | none | Per-run token budget |
| `record` | bool | no | `false` | Record live responses for fixture replay |
| `record_path` | path | when `record: true` | none | Fixture output file |
| `audit_log_path` | path | no | none | JSONL audit log path |

When `llm.enabled: true`:

- `llm.model` is required
- `llm.prompt_version` is required
- `llm.base_url` is required if `provider: local`

Default API key environment variables are `ANTHROPIC_API_KEY`, `OPENAI_API_KEY`,
and `LOCAL_OPENAI_API_KEY`. Set `api_key_env` to use a different variable.

## `extractors.git`

| Field | Type | Required | Default | Description |
|---|---|---|---|---|
| `enabled` | bool | no | `true` | Enables Git history extraction |
| `churn_window_days` | int | no | `90` | Number of days used for churn calculations |
| `strict_paths` | bool | no | `false` | If true, a repository that cannot be read fails ingestion instead of warning |

## `extractors.sarif[]`

Optional static-analysis reports in SARIF 2.1.0 format, for example from Bandit or
Semgrep. Results become security findings. Results whose location is not a scanned file
of the repository are skipped with a warning.
Run the tool from the repository root (or with absolute paths) so locations match.

| Field | Type | Required | Description |
|---|---|---|---|
| `repository` | string | yes | Must match a `repositories[].name` value |
| `path` | path | yes | SARIF report file |

```yaml
extractors:
  sarif:
    - repository: billing-service
      path: ./reports/bandit.sarif
```

## `graph_store`

| Field | Type | Required | Default | Description |
|---|---|---|---|---|
| `adapter` | string | no | `memory` | `memory` or `sqlite` |
| `path` | path | no | none | Database path used by the `sqlite` adapter |

The in-memory adapter is reset on each process run. Use `sqlite` if you want the
graph to persist across commands.

Environment variables override the file:

```bash
STRATA_GRAPH_ADAPTER=sqlite
STRATA_GRAPH_PATH=.strata/graph.db
```

## Validation behavior

`strata config validate` catches:

- missing required sections such as `system` or `agents.debt`
- wrong value types
- duplicate IDs
- references to unknown services or teams
- unsupported provider or graph adapter names
- threshold ordering mistakes such as `medium_risk > high_risk`
- unknown keys

That makes it a good first command to run after editing `strata.yml`.
