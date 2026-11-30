"""Ingestion pipeline orchestration for Strata."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path
from typing import Protocol

from strata.config import load_config
from strata.core.events import CanonicalEvent
from strata.core.graph import (
    GraphEdgeMutation,
    GraphMutationBatch,
    GraphNodeMutation,
    SnapshotScope,
)
from strata.core.references import GraphEdgeReference, GraphNodeReference
from strata.extractors import (
    CodeStructureExtractor,
    ConfigExtractor,
    ExtractContext,
    Extractor,
    GitRepositoryExtractor,
    IncidentMetadataExtractor,
    SarifExtractor,
)
from strata.graph.factory import build_graph_store
from strata.graph.memory import InMemoryGraphStore
from strata.graph.models import GraphStats
from strata.graph.projectors import ConfigEventProjector
from strata.graph.store import GraphStore


@dataclass(frozen=True, slots=True)
class IngestionSummary:
    """Human-readable summary of a completed ingestion run."""

    config_path: Path
    project_name: str
    events_emitted: int
    nodes_upserted: int
    edges_upserted: int
    warnings: tuple[str, ...] = field(default_factory=tuple)
    graph_stats: GraphStats = field(default_factory=lambda: GraphStats(0, 0))
    plan: IngestionPlan = field(default_factory=lambda: IngestionPlan())
    extractor_results: tuple[ExtractorIngestionResult, ...] = ()


@dataclass(frozen=True, slots=True)
class ExtractorIngestionResult:
    name: str
    status: str
    events_emitted: int
    checkpoint_hit: bool
    reason: str | None = None


@dataclass(frozen=True, slots=True)
class IngestionPlan:
    """Stable, presentation-neutral explanation of incremental work."""

    extractor_actions: tuple[tuple[str, str], ...] = ()


class EventProjectorProtocol(Protocol):
    """Minimal projector interface for ingestion orchestration."""

    def project(self, events: list[CanonicalEvent]) -> GraphMutationBatch:
        """Project canonical events into graph mutations."""


class IngestionService:
    """Load config, run extractors, project events, and apply graph mutations."""

    def __init__(
        self,
        *,
        extractors: Sequence[Extractor] | None = None,
        projector: EventProjectorProtocol | None = None,
        graph_store: GraphStore | None = None,
    ) -> None:
        self._extractors: tuple[Extractor, ...] = tuple(
            extractors
            or (
                ConfigExtractor(),
                GitRepositoryExtractor(),
                CodeStructureExtractor(),
                IncidentMetadataExtractor(),
                SarifExtractor(),
            )
        )
        self._projector = projector or ConfigEventProjector()
        self._explicit_graph_store: GraphStore | None = graph_store
        self._graph_store: GraphStore = graph_store or InMemoryGraphStore()

    @property
    def graph_store(self) -> GraphStore:
        """Expose the graph store used by this ingestion service."""

        return self._graph_store

    def ingest(
        self, config_path: Path, *, full: bool = False, explain_plan: bool = False
    ) -> IngestionSummary:
        """Run the configured ingestion pipeline and return a summary."""

        config = load_config(config_path)

        if self._explicit_graph_store is None:
            self._graph_store = build_graph_store(
                config.graph_store,
                config_dir=config.config_dir,
            )

        # The churn window is relative to now; the context default is a fixed epoch.
        context = ExtractContext(config=config, observed_at=datetime.now(UTC))
        store = self._graph_store
        changed_events: list[CanonicalEvent] = []
        replacements: list[tuple[SnapshotScope, GraphMutationBatch]] = []
        checkpoints: list[tuple[str, str]] = []
        warnings: list[str] = []
        results: list[ExtractorIngestionResult] = []
        actions: list[tuple[str, str]] = []

        for extractor in self._extractors:
            # Do all extraction before mutating the graph.  A failed extractor
            # therefore preserves the complete last-good ingestion snapshot.
            events = extractor.extract(context)
            # Warnings describe the current state, so an unchanged run repeats them.
            warnings.extend(getattr(extractor, "warnings", ()))
            fingerprint = _fingerprint(extractor, events)
            checkpoint_key = f"ingestion:v3:{extractor.name}"
            unchanged = not full and store.get_checkpoint(checkpoint_key) == fingerprint
            actions.append((extractor.name, "skip" if unchanged else "scan"))
            if unchanged:
                results.append(
                    ExtractorIngestionResult(
                        extractor.name, "skipped", 0, True, "unchanged checkpoint"
                    )
                )
            else:
                changed_events.extend(events)
                results.append(
                    ExtractorIngestionResult(extractor.name, "completed", len(events), False)
                )
            checkpoints.append((checkpoint_key, fingerprint))
            scope = SnapshotScope(extractor.name, fingerprint)
            retained = _last_good_batch(extractor, store)
            if retained is not None:
                replacements.append((scope, retained))
            replacements.append((scope, self._projector.project(events)))

        if any(action == "scan" for _, action in actions):
            # Sources share nodes, so reapply all of them: replacing one alone could
            # drop edges or properties that an unchanged source contributed.
            store.replace_snapshots(replacements)
            for checkpoint_key, fingerprint in checkpoints:
                store.set_checkpoint(checkpoint_key, fingerprint)

        changed = self._projector.project(changed_events)
        return IngestionSummary(
            config_path=config.config_path,
            project_name=config.system.name,
            events_emitted=len(changed_events),
            nodes_upserted=len(changed.node_mutations),
            edges_upserted=len(changed.edge_mutations),
            warnings=tuple(warnings),
            graph_stats=store.graph_stats(),
            plan=IngestionPlan(tuple(actions)),
            extractor_results=tuple(results),
        )


def _last_good_batch(extractor: Extractor, store: GraphStore) -> GraphMutationBatch | None:
    """Return previously ingested data that this extraction failed to re-read.

    Extractors report ``failed_repository_ids`` for unreadable repositories, or
    ``incomplete`` when a source without repository scope could not be read.
    """

    failed: frozenset[str] = getattr(extractor, "failed_repository_ids", frozenset())
    incomplete: bool = getattr(extractor, "incomplete", False)
    if not failed and not incomplete:
        return None

    nodes, edges = store.read_snapshot(extractor.name)
    by_id = {node.node_id: node for node in nodes}
    if not incomplete:
        kept = {
            node.node_id
            for node in nodes
            if node.node_id in failed or node.properties.get("repository_id") in failed
        }
        edges = tuple(edge for edge in edges if edge.source_id in kept or edge.target_id in kept)
        # Edge endpoints such as commit authors have no repository of their own.
        kept.update(
            endpoint
            for edge in edges
            for endpoint in (edge.source_id, edge.target_id)
            if endpoint in by_id
        )
        nodes = tuple(node for node in nodes if node.node_id in kept)

    def reference(node_id: str) -> GraphNodeReference:
        node = by_id.get(node_id) or store.get_node(node_id)
        node_type = node.node_type if node is not None else "Unknown"
        labels = node.labels if node is not None else ()
        return GraphNodeReference(node_id=node_id, node_type=node_type, labels=labels)

    return GraphMutationBatch(
        batch_name="last-good",
        node_mutations=tuple(
            GraphNodeMutation(node=reference(node.node_id), properties=dict(node.properties))
            for node in nodes
        ),
        edge_mutations=tuple(
            GraphEdgeMutation(
                edge=GraphEdgeReference(
                    edge_type=edge.edge_type,
                    source=reference(edge.source_id),
                    target=reference(edge.target_id),
                    key_parts=edge.key_parts,
                ),
                properties=dict(edge.properties),
            )
            for edge in edges
        ),
    )


def _fingerprint(extractor: Extractor, events: list[CanonicalEvent]) -> str:
    """Versioned deterministic checkpoint value; event content invalidates stale snapshots."""

    version = str(getattr(extractor, "version", "1"))
    payload = "\n".join(
        f"{event.event_type}|{event.subject_id}|{sorted(event.attributes.items())}"
        for event in sorted(
            events,
            key=lambda item: (item.event_type, item.subject_id, sorted(item.attributes.items())),
        )
    )
    return sha256(f"{extractor.name}:{version}:{payload}".encode()).hexdigest()
