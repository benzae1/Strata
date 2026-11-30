# Graph Schema

Strata uses a property graph: nodes have a type, an optional set of labels, and
a flat `dict[str, str]` of properties. Edges have a type and also carry properties.

## Node Types

### File
Properties set by ingestion:

| Property | Set by |
|---|---|
| `repository_id` | `FileDiscovered` |
| `path` | `FileDiscovered` |
| `line_count` | `FileMetricsMeasured` (text files only) |
| `size_bytes` | `FileMetricsMeasured` |
| `max_cyclomatic` | `FileComplexityMeasured` for Python, JavaScript, and TypeScript |
| `total_cyclomatic` | `FileComplexityMeasured` for Python, JavaScript, and TypeScript |
| `max_cognitive` | `FileComplexityMeasured` for Python, JavaScript, and TypeScript |
| `churn_commit_count` | `FileChurnMeasured` |
| `churn_window_days` | `FileChurnMeasured` |

### Repository
| Property | Set by |
|---|---|
| `name` | `RepositoryDiscovered` |
| `path` | `RepositoryDiscovered` |

### Module
| Property | Set by |
|---|---|
| `repository_id` | `ModuleDiscovered` |
| `file_id` | `ModuleDiscovered` |
| `module_path` | `ModuleDiscovered` |
| `language` | `ModuleDiscovered` for JavaScript and TypeScript |

### Function / Class
| Property | Set by |
|---|---|
| `repository_id` | `FunctionDiscovered` / `ClassDiscovered` |
| `file_id` | same |
| `module_id` | same |
| `qualified_name` | same |
| `start_line`, `end_line` | Source span for JavaScript and TypeScript declarations |

### Service
| Property | Set by |
|---|---|
| `name` | `ServiceDiscovered` |

### Team
| Property | Set by |
|---|---|
| `name` | `TeamDiscovered` |

### Engineer
| Property | Set by |
|---|---|
| `email` | `EngineerDiscovered` |

### Commit
| Property | Set by |
|---|---|
| `repository_id` | `CommitDiscovered` |
| `sha` | `CommitDiscovered` |
| `authored_at` | `CommitDiscovered` |

### Incident
| Property | Set by |
|---|---|
| `incident_id` | `IncidentDiscovered` |
| `title` | `IncidentDiscovered` |
| `severity` | `IncidentDiscovered` |
| `status` | `IncidentDiscovered` |
| `timestamp` | `IncidentDiscovered` |
| `summary` | `IncidentDiscovered` |
| `tags` | `IncidentDiscovered` |

### Capability
| Property | Set by |
|---|---|
| `name` | `CapabilityDiscovered` |

### Resource
External dependency declared via `depends_on` in a service config.

| Property | Set by |
|---|---|
| `dependency_id` | `ServiceDependsOnResource` |

### SecuritySignal
One security rule match in source, from Strata's Python rules or a SARIF report. The
matched text is never stored.

| Property | Set by |
|---|---|
| `repository_id` | `SecuritySignalDetected` |
| `file_id` | `SecuritySignalDetected` |
| `tool` | `SecuritySignalDetected` |
| `rule_id` | `SecuritySignalDetected` |
| `severity` | `SecuritySignalDetected` |
| `line` | `SecuritySignalDetected` |
| `message` | `SecuritySignalDetected` |
| `symbol` | `SecuritySignalDetected` |

### ModuleReference
| Property | Set by |
|---|---|
| `name` | `ImportDiscovered` |

### Finding / Evidence / Recommendation
Written by `FindingProjector` after an agent run. Not produced by extractors.

## Edge Types

| Edge type | Source type | Target type | Meaning |
|---|---|---|---|
| `CONTAINS` | Repository | File | File belongs to the repository |
| `CONTAINS` | File | Module | Module is declared in the file |
| `CONTAINS` | Module | Function | Function is declared in the module |
| `CONTAINS` | Module | Class | Class is declared in the module |
| `CONTAINS` | Repository | Commit | Commit belongs to the repository |
| `IMPORTS` | Module | Module / ModuleReference | A resolved local module or an external or unresolved import |
| `HAS_SIGNAL` | File | SecuritySignal | Security rule matched in the file |
| `CALLS` | Function | Function | Resolved same-file call from one Python function or method to another |
| `INHERITS` | Class | Class | Resolved intra-repo Python class inheritance relationship |
| `TOUCHED` | Commit | File | Commit modified the file |
| `AUTHORED` | Engineer | Commit | Engineer authored the commit |
| `SUPPORTS` | Engineer | Team | Engineer is a member of the team |
| `OWNS` | Team | Service | Team owns the service |
| `IMPLEMENTS` | Service | Capability | Service implements the capability |
| `IMPLEMENTS` | Repository | Service | Repository implements the service |
| `DEPENDS_ON` | Service | Resource | Service declares a runtime dependency |
| `RELATED_TO_INCIDENT` | Incident | Service / Repository / File | Incident linked to a node |
| `AFFECTS` | Finding | File | Finding targets a graph node |
| `SUPPORTED_BY` | Finding | Evidence | Evidence item supports the finding |
| `RECOMMENDS` | Finding | Recommendation | Finding carries a recommendation |

`CALLS` and `INHERITS` are emitted only for relationships the Python AST extractor
can resolve confidently within one file. Ambiguous or dynamic
references are skipped rather than guessed.

Resolved JavaScript and TypeScript imports carry a `specifier` and `import_kind`
on the edge.

## Node ID Conventions

JavaScript and TypeScript modules use `module:<repo>:js/<relative-path>`.
The path includes the file extension, and the `js/` prefix keeps script modules
distinct from Python's dotted module names.

All IDs are deterministic. Use helpers from `strata.core.ids`:

```python
from strata.core.ids import (
    repo_id,       # repo:<name>
    file_id,       # file:<repo>:<path>
    module_id,     # module:<repo>:<path>
    function_id,   # function:<repo>:<path>:<qualified-name>
    class_id,      # class:<repo>:<path>:<qualified-name>
    service_id,    # service:<id>
    team_id,       # team:<id>
    engineer_id,   # engineer:<email>
    commit_id,     # commit:<repo>:<sha>
    incident_id,   # incident:<id>
    capability_id, # capability:<id>
    finding_id,    # finding:<agent>:<hash>
)
```

IDs are lowercased, whitespace-collapsed, and separated with colons. Path
segments preserve slashes. Use `stable_hash(parts)` for content-addressed IDs.

## Adapters

The `GraphStore` protocol is defined in `strata.graph.store`. Two adapters ship
with the MVP:

| Adapter | Class | Use case |
|---|---|---|
| In-memory | `strata.graph.memory.InMemoryGraphStore` | Tests, single-process runs |
| SQLite | `strata.graph.sqlite.SQLiteGraphStore` | Persistent runs, survives restarts |

Select via `strata.yml`:

```yaml
graph_store:
  adapter: sqlite
  path: ./strata.db
```

Or override with environment variables:

```
STRATA_GRAPH_ADAPTER=sqlite
STRATA_GRAPH_PATH=./strata.db
```

To add a new adapter, implement the `GraphStore` protocol and register it in
`strata.graph.factory.build_graph_store`.
