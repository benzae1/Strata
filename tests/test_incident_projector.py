"""Tests for incident event projection into graph mutations."""

from __future__ import annotations

from datetime import UTC, datetime

from strata.core.events import CanonicalEvent
from strata.core.ids import file_id, incident_id, service_id
from strata.graph import ConfigEventProjector, InMemoryGraphStore


def test_incident_to_service_projector_creates_incident_edge() -> None:
    incident_ref = incident_id("INC-42")
    events = [
        CanonicalEvent(
            event_type="IncidentDiscovered",
            source_name="incident-metadata",
            subject_id=incident_ref,
            observed_at=datetime(2026, 6, 30, tzinfo=UTC),
            attributes={
                "incident_id": "INC-42",
                "severity": "high",
                "status": "open",
                "summary": "Summary",
                "tags": "payments",
                "timestamp": "2026-06-15T10:30:00Z",
                "title": "Billing issue",
            },
        ),
        CanonicalEvent(
            event_type="IncidentRelatedToService",
            source_name="incident-metadata",
            subject_id=incident_ref,
            observed_at=datetime(2026, 6, 30, tzinfo=UTC),
            attributes={"service_id": service_id("billing")},
        ),
        CanonicalEvent(
            event_type="ServiceDiscovered",
            source_name="config",
            subject_id=service_id("billing"),
            observed_at=datetime(2026, 6, 30, tzinfo=UTC),
            attributes={"name": "Billing Service"},
        ),
    ]
    store = InMemoryGraphStore()

    store.apply_mutations(ConfigEventProjector().project(events))

    assert store.get_node(incident_ref) is not None
    assert any(
        edge.edge_type == "RELATED_TO_INCIDENT"
        and edge.source_id == incident_ref
        and edge.target_id == service_id("billing")
        for edge in store.list_edges(edge_type="RELATED_TO_INCIDENT")
    )


def test_incident_to_file_projector_creates_incident_edge() -> None:
    incident_ref = incident_id("INC-77")
    file_ref = file_id("billing-service", "src/app.py")
    events = [
        CanonicalEvent(
            event_type="IncidentDiscovered",
            source_name="incident-metadata",
            subject_id=incident_ref,
            observed_at=datetime(2026, 6, 30, tzinfo=UTC),
            attributes={
                "incident_id": "INC-77",
                "severity": "medium",
                "status": "resolved",
                "summary": "Summary",
                "tags": "payments",
                "timestamp": "2026-06-10T08:00:00Z",
                "title": "File issue",
            },
        ),
        CanonicalEvent(
            event_type="IncidentRelatedToFile",
            source_name="incident-metadata",
            subject_id=incident_ref,
            observed_at=datetime(2026, 6, 30, tzinfo=UTC),
            attributes={"file_id": file_ref},
        ),
        CanonicalEvent(
            event_type="FileDiscovered",
            source_name="code-structure",
            subject_id=file_ref,
            observed_at=datetime(2026, 6, 30, tzinfo=UTC),
            attributes={
                "repository_id": "repo:billing-service",
                "path": "src/app.py",
            },
        ),
    ]
    store = InMemoryGraphStore()

    store.apply_mutations(ConfigEventProjector().project(events))

    assert any(
        edge.edge_type == "RELATED_TO_INCIDENT"
        and edge.source_id == incident_ref
        and edge.target_id == file_ref
        for edge in store.list_edges(edge_type="RELATED_TO_INCIDENT")
    )
