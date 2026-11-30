# Extractors

An extractor reads a data source and emits `CanonicalEvent` objects. Extractors
must not write to the graph directly; projectors own conversion from events to
graph mutations.

## Protocol

```python
# strata.extractors.base
class Extractor(Protocol):
    name: str

    def extract(self, context: ExtractContext) -> list[CanonicalEvent]:
        ...
```

`ExtractContext` carries:

| Attribute | Type | Description |
|---|---|---|
| `config` | `StrataConfig` | Fully validated config loaded from `strata.yml` |
| `observed_at` | `datetime` | Timestamp for this ingestion pass, in UTC |
| `source_name` | `str` | Default value for `CanonicalEvent.source_name` |

## Built-In Extractors

| Extractor | Source | Main events |
|---|---|---|
| `ConfigExtractor` | `strata.yml` system, service, team, capability config | Repositories, services, teams, ownership, capabilities, dependencies |
| `GitRepositoryExtractor` | Local Git history | Commits, authors, touched files, file churn |
| `CodeStructureExtractor` | Python, JavaScript, and TypeScript files | Files, modules, imports, functions, classes, and complexity |
| `SarifExtractor` | SARIF reports | Security signals from external tools |
| `IncidentMetadataExtractor` | JSON or CSV incident files | Incidents and incident links to services, repositories, and files |

## File Selection

Inside a Git work tree the code and Git extractors scan tracked and untracked files that
are not ignored by `.gitignore`. Elsewhere they walk the directory. Symlinks and default
tool directories such as `node_modules` and `.mypy_cache` are always skipped. History is
only attached to files that currently exist under the configured path, so a monorepo
subdirectory never picks up its siblings.

JavaScript and TypeScript analysis uses the official Tree-sitter grammars bundled
as Python dependencies. It covers `.js`, `.jsx`, `.mjs`, `.cjs`, `.ts`, `.tsx`,
`.mts`, and `.cts`. Strata records declarations and source lines, measures control
flow, and reads ES imports and re-exports, literal dynamic imports, and literal
CommonJS `require` calls. Unambiguous relative imports link directly to local
modules. Package imports and unresolved references remain module references.
Resolution uses the repository file inventory and relative paths. TypeScript
path aliases and compiler type information require a separate resolver.

Python also provides local call and inheritance edges and built-in security
patterns. For JavaScript and TypeScript security rules, import a SARIF report.

## Partial Failures

Unreadable inputs and unparsable source files produce warnings. The affected extractor
reports an incomplete result, and ingestion keeps any previous data for that source:

| Attribute | Meaning |
|---|---|
| `failed_repository_ids` | Repositories that could not be read; their earlier data is kept |
| `incomplete` | A source without repository scope could not be read; all earlier data is kept |

Unexpected exceptions still abort ingestion without changing the graph.

If a source tree is intentionally outside Git, set `extractors.git.enabled: false`
to run analysis without Git history.

## `CanonicalEvent` Fields

| Field | Type | Description |
|---|---|---|
| `event_type` | `str` | One of the standard event type strings |
| `source_name` | `str` | Which extractor or data source produced the event |
| `subject_id` | `str` | Stable graph node ID this event describes |
| `observed_at` | `datetime` | When the event was observed |
| `attributes` | `dict[str, str]` | Additional properties; all keys and values must be strings |

## Canonical Event Types

These are the event types that `ConfigEventProjector` currently understands.
Use these for new extractor output when possible. New event types that should
change the graph also need projector handling in `strata/graph/projectors.py`.

### Node-Producing Events

| `event_type` | `subject_id` | Required `attributes` |
|---|---|---|
| `RepositoryDiscovered` | `repo:<name>` | `name`, `path` |
| `FileDiscovered` | `file:<repo>:<path>` | `repository_id`, `path` |
| `FileMetricsMeasured` | `file:<repo>:<path>` | `repository_id`, `size_bytes`; `line_count` is omitted for binary, unreadable, or very large files |
| `FileComplexityMeasured` | `file:<repo>:<path>` | `repository_id`, `max_cyclomatic`, `total_cyclomatic`, `max_cognitive` |
| `SecuritySignalDetected` | `signal:<hash>` | `repository_id`, `file_id`, `tool`, `rule_id`, `severity`, `line`, `message`, `symbol` |
| `FileChurnMeasured` | `file:<repo>:<path>` | `repository_id`, `commit_count`, `window_days` |
| `ModuleDiscovered` | `module:<repo>:<path>` | `repository_id`, `file_id`, `module_path` |
| `FunctionDiscovered` | `function:<repo>:<path>:<name>` | `repository_id`, `file_id`, `module_id`, `qualified_name` |
| `ClassDiscovered` | `class:<repo>:<path>:<name>` | `repository_id`, `file_id`, `module_id`, `qualified_name` |
| `CommitDiscovered` | `commit:<repo>:<sha>` | `repository_id`, `sha`, `authored_at` |
| `EngineerDiscovered` | `engineer:<email>` | `email` |
| `TeamDiscovered` | `team:<id>` | `name` |
| `ServiceDiscovered` | `service:<id>` | `name` |
| `CapabilityDiscovered` | `capability:<id>` | `name` |
| `IncidentDiscovered` | `incident:<id>` | `incident_id`, `title`, `severity`, `status`, `timestamp`, `summary`, `tags` |
| `ServiceDependsOnResource` | `service:<id>` | `dependency_id` |

`ServiceDependsOnResource` also upserts a `Resource` node for `dependency_id`.

### Edge-Producing Events

| `event_type` | `subject_id` | Required `attributes` | Edge created |
|---|---|---|---|
| `FileDiscovered` | `file:<repo>:<path>` | `repository_id` | `CONTAINS` repository -> file |
| `SecuritySignalDetected` | `signal:<hash>` | `file_id` | `HAS_SIGNAL` file -> signal |
| `ModuleDiscovered` | `module:<repo>:<path>` | `file_id` | `CONTAINS` file -> module |
| `FunctionDiscovered` | `function:<repo>:<path>:<name>` | `module_id` | `CONTAINS` module -> function |
| `ClassDiscovered` | `class:<repo>:<path>:<name>` | `module_id` | `CONTAINS` module -> class |
| `CommitDiscovered` | `commit:<repo>:<sha>` | `repository_id` | `CONTAINS` repository -> commit |
| `FileTouchedByCommit` | `file:<repo>:<path>` | `commit_id`, `repository_id`, `path` | `TOUCHED` commit -> file and `CONTAINS` repository -> file |
| `CommitAuthoredByEngineer` | `commit:<repo>:<sha>` | `engineer_id` | `AUTHORED` engineer -> commit |
| `EngineerAssignedToTeam` | `engineer:<email>` | `team_id` | `SUPPORTS` engineer -> team |
| `TeamOwnsService` | `service:<id>` | `team_id` | `OWNS` team -> service |
| `ServiceDependsOnResource` | `service:<id>` | `dependency_id` | `DEPENDS_ON` service -> resource |
| `ServiceImplementsCapability` | `service:<id>` | `capability_id` | `IMPLEMENTS` service -> capability |
| `RepositoryMappedToService` | `repo:<name>` | `service_id` | `IMPLEMENTS` repository -> service |
| `ImportDiscovered` | `module:<repo>:<path>` | `imported_module` | `IMPORTS` module -> module reference |
| `FunctionCallDiscovered` | `function:<repo>:<path>:<caller>` | `callee_function_id` | `CALLS` function -> function |
| `ClassInheritanceDiscovered` | `class:<repo>:<path>:<class>` | `base_class_id` | `INHERITS` class -> class |
| `IncidentRelatedToService` | `incident:<id>` | `service_id` | `RELATED_TO_INCIDENT` incident -> service |
| `IncidentRelatedToRepository` | `incident:<id>` | `repository_id` | `RELATED_TO_INCIDENT` incident -> repository |
| `IncidentRelatedToFile` | `incident:<id>` | `file_id` | `RELATED_TO_INCIDENT` incident -> file |

## How To Add A New Extractor

### 1. Create the extractor class

Place the class in `strata/extractors/`.

```python
from __future__ import annotations

from strata.core.events import CanonicalEvent
from strata.core.ids import service_id
from strata.extractors.base import ExtractContext


class MySourceExtractor:
    name = "my-source"

    def extract(self, context: ExtractContext) -> list[CanonicalEvent]:
        events: list[CanonicalEvent] = []
        events.append(
            CanonicalEvent(
                event_type="ServiceDiscovered",
                source_name=self.name,
                subject_id=service_id("my-service"),
                observed_at=context.observed_at,
                attributes={"name": "My Service"},
            )
        )
        return events
```

### 2. Export the extractor

Export it from `strata/extractors/__init__.py` if it is part of the public
extractor set.

### 3. Register or inject it

Register it in `IngestionService` for default ingestion:

```python
self._extractors = tuple(extractors or (
    ConfigExtractor(),
    GitRepositoryExtractor(),
    CodeStructureExtractor(),
    IncidentMetadataExtractor(),
    MySourceExtractor(),
))
```

Or inject it at a call site:

```python
service = IngestionService(extractors=[ConfigExtractor(), MySourceExtractor()])
```

### 4. Add projector handling when needed

If the extractor emits new event types that should mutate the graph, add cases to
`ConfigEventProjector` in `strata/graph/projectors.py`. See
[graph-schema.md](graph-schema.md) for node and edge vocabulary.

### 5. Test the behavior

Write focused tests for:

- Events emitted for a known input.
- Required attributes on those events.
- Projected graph nodes and edges.
- Warnings for non-fatal source problems.

## Warnings

If an extractor encounters non-fatal problems, accumulate them as strings and
expose them via a `warnings` property:

```python
class MySourceExtractor:
    name = "my-source"

    def __init__(self) -> None:
        self._warnings: list[str] = []

    @property
    def warnings(self) -> tuple[str, ...]:
        return tuple(self._warnings)

    def extract(self, context: ExtractContext) -> list[CanonicalEvent]:
        self._warnings.clear()
        self._warnings.append("Could not parse X, skipping.")
        return []
```

`IngestionService` collects `extractor.warnings` after each `extract()` call and
includes them in `IngestionSummary.warnings`.

## Full Compilable Example

See [`strata/examples/example_extractor.py`](../strata/examples/example_extractor.py).
