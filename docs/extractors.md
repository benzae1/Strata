# Extractors

An extractor reads a data source and emits a list of `CanonicalEvent` objects.
Extractors must not write to the graph directly.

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
| `observed_at` | `datetime` | Timestamp for this ingestion pass (UTC) |
| `source_name` | `str` | Default value for `CanonicalEvent.source_name` |

## `CanonicalEvent` fields

| Field | Type | Description |
|---|---|---|
| `event_type` | `str` | One of the standard event type strings (see below) |
| `source_name` | `str` | Which extractor or data source produced the event |
| `subject_id` | `str` | The graph node this event describes, as a stable ID |
| `observed_at` | `datetime` | When the event was observed |
| `attributes` | `dict[str, str]` | Additional properties; all values must be strings |

## Canonical event types

These are the event types that `ConfigEventProjector` understands. Use them for
events your extractor emits. New events that need new projector handling require
updating `ConfigEventProjector._project_nodes` / `._project_edges`.

### Node-producing events

| `event_type` | `subject_id` | Required `attributes` |
|---|---|---|
| `RepositoryDiscovered` | `repo:<name>` | `name`, `path` |
| `FileDiscovered` | `file:<repo>:<path>` | `repository_id`, `path` |
| `FileMetricsMeasured` | `file:<repo>:<path>` | `repository_id`, `line_count`, `size_bytes` |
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

### Edge-producing events

| `event_type` | `subject_id` | Required `attributes` | Edge created |
|---|---|---|---|
| `FileTouchedByCommit` | `file:<repo>:<path>` | `commit_id`, `repository_id`, `path` | `TOUCHED` commit→file |
| `CommitAuthoredByEngineer` | `commit:<repo>:<sha>` | `engineer_id` | `AUTHORED` engineer→commit |
| `EngineerAssignedToTeam` | `engineer:<email>` | `team_id` | `SUPPORTS` engineer→team |
| `TeamOwnsService` | `service:<id>` | `team_id` | `OWNS` team→service |
| `ServiceDependsOnResource` | `service:<id>` | `dependency_id` | `DEPENDS_ON` service→resource |
| `ServiceImplementsCapability` | `service:<id>` | `capability_id` | `IMPLEMENTS` service→capability |
| `RepositoryMappedToService` | `repo:<name>` | `service_id` | `IMPLEMENTS` repo→service |
| `ImportDiscovered` | `module:<repo>:<path>` | `imported_module` | `IMPORTS` module→moduleref |
| `IncidentRelatedToService` | `incident:<id>` | `service_id` | `RELATED_TO_INCIDENT` incident→service |
| `IncidentRelatedToRepository` | `incident:<id>` | `repository_id` | `RELATED_TO_INCIDENT` incident→repo |
| `IncidentRelatedToFile` | `incident:<id>` | `file_id` | `RELATED_TO_INCIDENT` incident→file |

## How to add a new extractor

**1. Create the extractor class** in `strata/extractors/`.

```python
# strata/extractors/my_source.py
from __future__ import annotations
from strata.core.events import CanonicalEvent
from strata.core.ids import service_id
from strata.extractors.base import ExtractContext

class MySourceExtractor:
    name = "my-source"

    def extract(self, context: ExtractContext) -> list[CanonicalEvent]:
        events: list[CanonicalEvent] = []
        # … read from context.config, files, APIs …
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

**2. Export from `strata/extractors/__init__.py`.**

**3. Register in `IngestionService`** (or pass via constructor injection):

```python
# default extractors list in strata/graph/ingestion.py
self._extractors = tuple(extractors or (
    ConfigExtractor(),
    GitRepositoryExtractor(),
    CodeStructureExtractor(),
    IncidentMetadataExtractor(),
    MySourceExtractor(),   # ← add here
))
```

Or inject at call sites:

```python
service = IngestionService(extractors=[ConfigExtractor(), MySourceExtractor()])
```

**4. If your events need new projector handling**, add cases to
`ConfigEventProjector._project_nodes` and/or `._project_edges` in
`strata/graph/projectors.py`. See [graph-schema.md](graph-schema.md) for node
and edge types.

**5. Write tests** covering:
- The events your extractor emits for a known input
- That the projected graph contains the expected nodes and edges

## Compiling warnings

If your extractor encounters non-fatal problems (e.g., a file that can't be
parsed), accumulate them as strings and expose them via a `warnings` property:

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
        # …
        self._warnings.append("Could not parse X, skipping.")
        return events
```

`IngestionService` collects `extractor.warnings` after each `extract()` call
and includes them in `IngestionSummary.warnings`.

## Full compilable example

See [`strata/examples/example_extractor.py`](../strata/examples/example_extractor.py).
