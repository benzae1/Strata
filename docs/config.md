# Configuration Reference

Strata reads a single `strata.yml` file. All paths in the file are resolved
relative to the directory that contains it.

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

extractors:
  git:
    enabled: true
    churn_window_days: 90
    strict_paths: false

graph_store:
  adapter: sqlite
  path: ./strata.db
```

## `system`

| Field | Type | Required | Description |
|---|---|---|---|
| `name` | string | yes | Human-readable system name used in logs and findings |

## `repositories[]`

| Field | Type | Required | Description |
|---|---|---|---|
| `name` | string | yes | Unique repository name; used as part of deterministic IDs |
| `path` | path | yes | Path to the local repository directory |
| `service` | string | yes | Must match a service `id` declared under `services` |

## `services[]`

| Field | Type | Required | Description |
|---|---|---|---|
| `id` | string | yes | Unique service identifier (used in IDs and cross-references) |
| `name` | string | yes | Human-readable service name |
| `owns.team` | string | yes | Must match a team `id` declared under `teams` |
| `depends_on` | list[string] | no | External resource IDs (databases, queues, …) |

## `teams[]`

| Field | Type | Required | Description |
|---|---|---|---|
| `id` | string | yes | Unique team identifier |
| `name` | string | yes | Human-readable team name |
| `members` | list[email] | no | Engineer email addresses |

## `capabilities[]`

| Field | Type | Required | Description |
|---|---|---|---|
| `id` | string | yes | Unique capability identifier |
| `name` | string | yes | Human-readable capability name |
| `implemented_by` | list[string] | no | Service IDs that implement this capability |

## `incidents[]`

| Field | Type | Required | Description |
|---|---|---|---|
| `path` | path | yes | Path to a JSON or CSV incident file |

### Incident file format (JSON)

```json
[
  {
    "incident_id": "INC-001",
    "title": "Payment processing outage",
    "severity": "high",
    "timestamp": "2025-11-14T03:00:00Z",
    "status": "resolved",
    "linked_services": ["billing"],
    "linked_repositories": ["billing-service"],
    "linked_files": ["billing/payment_rules.py"],
    "tags": "payments,outage",
    "summary": "Payment rules returned 500 for all card types."
  }
]
```

All fields are optional except `incident_id` and `title`. Unknown fields are
ignored.

## `agents.debt`

| Field | Type | Required | Default | Description |
|---|---|---|---|---|
| `enabled` | bool | yes | — | If false, the agent is skipped |
| `thresholds.high_risk` | float 0–1 | yes | — | Score at or above which severity is HIGH or CRITICAL |
| `thresholds.medium_risk` | float 0–1 | yes | — | Score at or above which severity is MEDIUM |
| `weights.complexity` | float 0–1 | no | 0.25 | Weight for complexity signal |
| `weights.churn` | float 0–1 | no | 0.25 | Weight for churn signal |
| `weights.ownership_risk` | float 0–1 | no | 0.20 | Weight for ownership risk signal |
| `weights.test_gap` | float 0–1 | no | 0.15 | Weight for test gap signal |
| `weights.incident` | float 0–1 | no | 0.15 | Weight for incident correlation signal |

`medium_risk` must be ≤ `high_risk`.

## `extractors.git`

| Field | Type | Required | Default | Description |
|---|---|---|---|---|
| `enabled` | bool | no | true | Enable or disable the Git extractor |
| `churn_window_days` | int | no | 90 | Number of days of history to use for churn measurement |
| `strict_paths` | bool | no | false | If true, skip commits that touch paths not under the repository root |

## `graph_store`

| Field | Type | Required | Default | Description |
|---|---|---|---|---|
| `adapter` | string | no | `memory` | Adapter to use: `memory` or `sqlite` |
| `path` | path | no | `strata.db` | Database file path (only used for `sqlite`) |

The `memory` adapter loses data on process exit. Use `sqlite` for persistent
runs.

Environment variable overrides (take precedence over `strata.yml`):

```
STRATA_GRAPH_ADAPTER=sqlite
STRATA_GRAPH_PATH=/var/data/strata.db
```
