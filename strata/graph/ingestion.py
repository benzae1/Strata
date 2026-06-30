"""Ingestion pipeline orchestration for Strata."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol

from strata.config import load_config
from strata.core.events import CanonicalEvent
from strata.core.graph import GraphMutationBatch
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

    def ingest(self, config_path: Path) -> IngestionSummary:
        """Run the configured ingestion pipeline and return a summary."""

        config = load_config(config_path)

        if self._explicit_graph_store is None:
            self._graph_store = build_graph_store(
                config.graph_store,
                config_dir=config.config_dir,
            )

        context = ExtractContext(config=config)
        events: list[CanonicalEvent] = []
        warnings: list[str] = []

        for extractor in self._extractors:
            events.extend(extractor.extract(context))
            warnings.extend(getattr(extractor, "warnings", ()))

        projected = self._projector.project(events)
        self._graph_store.apply_mutations(projected)
        graph_stats = self._graph_store.graph_stats()

        return IngestionSummary(
            config_path=config.config_path,
            project_name=config.system.name,
            events_emitted=len(events),
            nodes_upserted=len(projected.node_mutations),
            edges_upserted=len(projected.edge_mutations),
            warnings=tuple(warnings),
            graph_stats=graph_stats,
        )
