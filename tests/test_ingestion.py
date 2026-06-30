"""Tests for the ingestion pipeline."""

from __future__ import annotations

from pathlib import Path

from strata.config import DEFAULT_CONFIG_YAML
from strata.core.events import CanonicalEvent
from strata.extractors import ConfigExtractor, ExtractContext, IncidentMetadataExtractor
from strata.graph import IngestionService, InMemoryGraphStore


class ExtraRepositoryExtractor:
    """Simple test extractor to prove multiple extractors can participate."""

    name = "extra-repository"

    def extract(self, context: ExtractContext) -> list[CanonicalEvent]:
        repository_path = (context.config.config_dir / "ops-tools").resolve()
        return [
            CanonicalEvent(
                event_type="RepositoryDiscovered",
                source_name=self.name,
                subject_id="repo:ops-tools",
                observed_at=context.observed_at,
                attributes={
                    "name": "ops-tools",
                    "path": str(repository_path).replace("\\", "/"),
                },
            )
        ]


def _write_config(tmp_path: Path) -> Path:
    config_path = tmp_path / "strata.yml"
    config_path.write_text(DEFAULT_CONFIG_YAML, encoding="utf-8")
    return config_path


def test_ingestion_pipeline_builds_graph_from_sample_config(tmp_path: Path) -> None:
    service = IngestionService()

    summary = service.ingest(_write_config(tmp_path))

    assert summary.project_name == "demo-commerce"
    assert summary.events_emitted > 0
    assert summary.nodes_upserted > 0
    assert summary.edges_upserted > 0
    assert service.graph_store.get_node("service:billing") is not None


def test_ingestion_collects_events_from_multiple_extractors(tmp_path: Path) -> None:
    service = IngestionService(
        extractors=(ConfigExtractor(), ExtraRepositoryExtractor()),
        graph_store=InMemoryGraphStore(),
    )

    summary = service.ingest(_write_config(tmp_path))

    assert summary.events_emitted > 10
    assert service.graph_store.get_node("repo:ops-tools") is not None


def test_ingestion_summary_counts_are_correct(tmp_path: Path) -> None:
    service = IngestionService(
        extractors=(ConfigExtractor(),),
        graph_store=InMemoryGraphStore(),
    )

    summary = service.ingest(_write_config(tmp_path))

    assert summary.nodes_upserted == summary.graph_stats.node_count
    assert summary.edges_upserted == summary.graph_stats.edge_count
    assert summary.warnings == ()


def test_ingestion_populates_incident_runtime_data(tmp_path: Path) -> None:
    incident_path = tmp_path / "incidents.json"
    incident_path.write_text(
        """
[
  {
    "incident_id": "INC-501",
    "title": "Billing degradation",
    "severity": "high",
    "timestamp": "2026-06-29T09:00:00Z",
    "status": "resolved",
    "linked_services": ["billing"],
    "linked_repositories": ["billing-service"],
    "linked_files": ["billing-service:src/app.py"],
    "tags": ["payments"],
    "summary": "Workers recovered after a queue drain."
  }
]
""".strip(),
        encoding="utf-8",
    )
    config_path = tmp_path / "strata.yml"
    config_path.write_text(DEFAULT_CONFIG_YAML, encoding="utf-8")
    service = IngestionService(
        extractors=(ConfigExtractor(), IncidentMetadataExtractor()),
        graph_store=InMemoryGraphStore(),
    )

    summary = service.ingest(config_path)

    assert summary.events_emitted >= 1
    assert service.graph_store.get_node("incident:inc-501") is not None
    assert any(
        edge.edge_type == "RELATED_TO_INCIDENT"
        and edge.source_id == "incident:inc-501"
        and edge.target_id == "service:billing"
        for edge in service.graph_store.list_edges(edge_type="RELATED_TO_INCIDENT")
    )
