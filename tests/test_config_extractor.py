"""Tests for the config-backed canonical event extractor."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

from strata.config import DEFAULT_CONFIG_YAML, load_config
from strata.core.ids import capability_id, engineer_id, repo_id, service_id, team_id
from strata.extractors import ConfigExtractor, ExtractContext


def _load_sample_config(tmp_path: Path, *, content: str = DEFAULT_CONFIG_YAML):
    config_path = tmp_path / "strata.yml"
    config_path.write_text(content, encoding="utf-8")
    return load_config(config_path)


def test_config_extractor_emits_expected_canonical_events(tmp_path: Path) -> None:
    config = _load_sample_config(tmp_path)
    extractor = ConfigExtractor()
    context = ExtractContext(
        config=config,
        observed_at=datetime(2026, 1, 1, tzinfo=UTC),
    )

    events = extractor.extract(context)
    event_map = {(event.event_type, event.subject_id): event for event in events}

    assert ("TeamDiscovered", team_id("payments")) in event_map
    assert ("EngineerDiscovered", engineer_id("alice@example.com")) in event_map
    assert ("ServiceDiscovered", service_id("billing")) in event_map
    assert ("CapabilityDiscovered", capability_id("payments")) in event_map
    assert ("RepositoryDiscovered", repo_id("billing-service")) in event_map

    ownership_event = event_map[("TeamOwnsService", service_id("billing"))]
    assert ownership_event.attributes["team_id"] == team_id("payments")

    mapping_event = event_map[("ServiceImplementsCapability", service_id("billing"))]
    assert mapping_event.attributes["capability_id"] == capability_id("payments")

    repository_mapping = event_map[("RepositoryMappedToService", repo_id("billing-service"))]
    assert repository_mapping.attributes["service_id"] == service_id("billing")


def test_config_extractor_is_deterministic_for_equivalent_contexts(tmp_path: Path) -> None:
    config = _load_sample_config(tmp_path)
    extractor = ConfigExtractor()
    observed_at = datetime(2026, 1, 1, tzinfo=UTC)

    left = extractor.extract(ExtractContext(config=config, observed_at=observed_at))
    right = extractor.extract(ExtractContext(config=config, observed_at=observed_at))

    assert left == right


def test_duplicate_config_values_do_not_create_duplicate_events(tmp_path: Path) -> None:
    config = _load_sample_config(
        tmp_path,
        content="""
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
      - postgres-billing

teams:
  - id: payments
    name: Payments Team
    members:
      - alice@example.com
      - alice@example.com

capabilities:
  - id: payments
    name: Payments
    implemented_by:
      - billing
      - billing

incidents:
  - path: ./incidents.json

agents:
  debt:
    enabled: true
    thresholds:
      high_risk: 0.75
      medium_risk: 0.5
""".strip()
        + "\n",
    )
    extractor = ConfigExtractor()

    events = extractor.extract(ExtractContext(config=config))

    engineer_events = [
        event
        for event in events
        if event.event_type == "EngineerDiscovered"
        and event.subject_id == engineer_id("alice@example.com")
    ]
    dependency_events = [
        event
        for event in events
        if event.event_type == "ServiceDependsOnResource"
        and event.attributes["dependency_id"] == "resource:postgres-billing"
    ]
    capability_events = [
        event
        for event in events
        if event.event_type == "ServiceImplementsCapability"
        and event.subject_id == service_id("billing")
    ]

    assert len(engineer_events) == 1
    assert len(dependency_events) == 1
    assert len(capability_events) == 1


def test_config_extractor_does_not_require_a_graph_store(tmp_path: Path) -> None:
    config = _load_sample_config(tmp_path)
    extractor = ConfigExtractor()
    context = ExtractContext(config=config)

    events = extractor.extract(context)

    assert events
    assert not hasattr(context, "graph_store")


def test_config_extractor_emits_stable_subject_ids(tmp_path: Path) -> None:
    config = _load_sample_config(tmp_path)
    events = ConfigExtractor().extract(ExtractContext(config=config))

    subject_ids = {event.subject_id for event in events}

    assert team_id("payments") in subject_ids
    assert engineer_id("alice@example.com") in subject_ids
    assert service_id("billing") in subject_ids
    assert capability_id("payments") in subject_ids
    assert repo_id("billing-service") in subject_ids
