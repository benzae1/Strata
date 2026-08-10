"""Ingestion pipeline orchestration for Strata."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from hashlib import sha256
from pathlib import Path
from typing import Protocol

from strata.config import load_config
from strata.core.events import CanonicalEvent
from strata.core.graph import GraphMutationBatch, SnapshotScope
from strata.extractors import (
    CodeStructureExtractor,
    ConfigExtractor,
    ExtractContext,
    Extractor,
    GitRepositoryExtractor,
    IncidentMetadataExtractor,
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
            )
        )
        self._projector = projector or ConfigEventProjector()
        self._explicit_graph_store: GraphStore | None = graph_store
        self._graph_store: GraphStore = graph_store or InMemoryGraphStore()

    @property
    def graph_store(self) -> GraphStore:
        """Expose the graph store used by this ingestion service."""

        return self._graph_store

    def ingest(self, config_path: Path, *, full: bool = False, explain_plan: bool = False) -> IngestionSummary:
        """Run the configured ingestion pipeline and return a summary."""

        config = load_config(config_path)

        if self._explicit_graph_store is None:
            self._graph_store = build_graph_store(
                config.graph_store,
                config_dir=config.config_dir,
            )

        context = ExtractContext(config=config)
        events: list[CanonicalEvent] = []
        replacements: list[tuple[SnapshotScope, GraphMutationBatch]] = []
        checkpoints: list[tuple[str, str]] = []
        warnings: list[str] = []
        results: list[ExtractorIngestionResult] = []
        actions: list[tuple[str, str]] = []

        for extractor in self._extractors:
            # Do all extraction before mutating the graph.  A failed extractor
            # therefore preserves the complete last-good ingestion snapshot.
            extractor_events = extractor.extract(context)
            fingerprint = _fingerprint(extractor, extractor_events)
            checkpoint_key = f"ingestion:v1:{extractor.name}"
            checkpoint_hit = not full and self._graph_store.get_checkpoint(checkpoint_key) == fingerprint
            action = "scan" if full else ("skip" if checkpoint_hit else "scan")
            actions.append((extractor.name, action))
            if checkpoint_hit:
                results.append(ExtractorIngestionResult(extractor.name, "skipped", 0, True, "unchanged checkpoint"))
                continue
            events.extend(extractor_events)
            warnings.extend(getattr(extractor, "warnings", ()))
            projected = self._projector.project(extractor_events)
            replacements.append((SnapshotScope(extractor.name, fingerprint), projected))
            checkpoints.append((checkpoint_key, fingerprint))
            results.append(ExtractorIngestionResult(extractor.name, "completed", len(extractor_events), False))

        projected = self._projector.project(events)
        self._graph_store.replace_snapshots(replacements)
        for checkpoint_key, fingerprint in checkpoints:
            self._graph_store.set_checkpoint(checkpoint_key, fingerprint)
        graph_stats = self._graph_store.graph_stats()

        return IngestionSummary(
            config_path=config.config_path,
            project_name=config.system.name,
            events_emitted=len(events),
            nodes_upserted=sum(result.events_emitted for result in results) if explain_plan else len(projected.node_mutations),
            edges_upserted=len(projected.edge_mutations),
            warnings=tuple(warnings),
            graph_stats=graph_stats,
            plan=IngestionPlan(tuple(actions)),
            extractor_results=tuple(results),
        )


def _fingerprint(extractor: Extractor, events: list[CanonicalEvent]) -> str:
    """Versioned deterministic checkpoint value; event content invalidates stale snapshots."""

    version = str(getattr(extractor, "version", "1"))
    payload = "\n".join(
        f"{event.event_type}|{event.subject_id}|{sorted(event.attributes.items())}"
        for event in sorted(events, key=lambda item: (item.event_type, item.subject_id, sorted(item.attributes.items())))
    )
    return sha256(f"{extractor.name}:{version}:{payload}".encode()).hexdigest()
