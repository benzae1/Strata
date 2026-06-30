"""Tests for incident metadata extraction."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

from strata.config import load_config
from strata.core.ids import file_id, incident_id, repo_id, service_id
from strata.extractors import ExtractContext, IncidentMetadataExtractor


def _write_config(tmp_path: Path, incident_path: Path) -> Path:
    config_path = tmp_path / "strata.yml"
    config_path.write_text(
        f"""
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

teams:
  - id: payments
    name: Payments Team

capabilities:
  - id: payments
    name: Payments
    implemented_by:
      - billing

incidents:
  - path: {incident_path.as_posix()}

agents:
  debt:
    enabled: true
    thresholds:
      high_risk: 0.75
      medium_risk: 0.5
""".strip()
        + "\n",
        encoding="utf-8",
    )
    return config_path


def test_valid_json_incident_import_emits_expected_events(tmp_path: Path) -> None:
    incident_path = tmp_path / "incidents.json"
    incident_path.write_text(
        """
[
  {
    "incident_id": "INC-42",
    "title": "Billing queue backlog",
    "severity": "high",
    "timestamp": "2026-06-15T10:30:00Z",
    "status": "resolved",
    "linked_services": ["billing"],
    "linked_repositories": ["billing-service"],
    "linked_files": ["billing-service:src/app.py"],
    "tags": ["payments", "queue"],
    "summary": "Worker lag caused delayed invoice processing."
  }
]
""".strip(),
        encoding="utf-8",
    )
    config = load_config(_write_config(tmp_path, incident_path))
    extractor = IncidentMetadataExtractor()

    events = extractor.extract(
        ExtractContext(config=config, observed_at=datetime(2026, 6, 30, tzinfo=UTC))
    )
    event_map = {
        (event.event_type, event.subject_id, tuple(sorted(event.attributes.items()))): event
        for event in events
    }

    incident_ref = incident_id("INC-42")
    assert any(
        event.event_type == "IncidentDiscovered" and event.subject_id == incident_ref
        for event in events
    )
    assert (
        "IncidentRelatedToService",
        incident_ref,
        (("service_id", service_id("billing")),),
    ) in event_map
    assert (
        "IncidentRelatedToRepository",
        incident_ref,
        (("repository_id", repo_id("billing-service")),),
    ) in event_map
    assert (
        "IncidentRelatedToFile",
        incident_ref,
        (("file_id", file_id("billing-service", "src/app.py")),),
    ) in event_map
    assert extractor.warnings == ()


def test_invalid_incident_record_produces_helpful_warning(tmp_path: Path) -> None:
    incident_path = tmp_path / "incidents.json"
    incident_path.write_text(
        """
[
  {
    "incident_id": "INC-99",
    "title": "Broken import",
    "severity": "critical",
    "timestamp": "not-a-timestamp",
    "status": "open",
    "linked_services": ["billing"],
    "linked_repositories": ["billing-service"],
    "linked_files": ["bad-file-format"],
    "tags": ["payments"],
    "summary": "This record is invalid."
  }
]
""".strip(),
        encoding="utf-8",
    )
    config = load_config(_write_config(tmp_path, incident_path))
    extractor = IncidentMetadataExtractor()

    events = extractor.extract(ExtractContext(config=config))

    assert events == []
    assert extractor.warnings
    assert "Skipping invalid incident record 1" in extractor.warnings[0]
    assert "timestamp must be a valid ISO 8601 datetime" in extractor.warnings[0]


def test_csv_incident_import_supports_delimited_relationship_fields(tmp_path: Path) -> None:
    incident_path = tmp_path / "incidents.csv"
    incident_path.write_text(
        "\n".join(
            [
                "incident_id,title,severity,timestamp,status,linked_services,linked_repositories,linked_files,tags,summary",
                (
                    "INC-43,Checkout outage,medium,2026-06-20T12:00:00+00:00,closed,"
                    "\"billing;checkout\",\"billing-service\","
                    "\"billing-service:src/app.py;billing-service:src/tasks.py\","
                    "\"payments;api\",Recovered after worker restart."
                ),
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    config = load_config(_write_config(tmp_path, incident_path))

    events = IncidentMetadataExtractor().extract(ExtractContext(config=config))

    relationship_events = [
        event for event in events if event.event_type.startswith("IncidentRelated")
    ]
    assert len(relationship_events) == 5
    assert any(
        event.event_type == "IncidentRelatedToService"
        and event.attributes["service_id"] == service_id("checkout")
        for event in relationship_events
    )
