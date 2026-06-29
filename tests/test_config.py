"""Tests for Strata configuration loading and validation."""

from __future__ import annotations

from pathlib import Path

import pytest

from strata.config import DEFAULT_CONFIG_YAML, ConfigError, load_config


def test_valid_config_parses_successfully(tmp_path: Path) -> None:
    config_path = tmp_path / "strata.yml"
    config_path.write_text(DEFAULT_CONFIG_YAML, encoding="utf-8")

    loaded = load_config(config_path)

    assert loaded.system.name == "demo-commerce"
    assert loaded.repositories[0].path == (tmp_path / "billing-service").resolve()
    assert loaded.incidents[0].path == (tmp_path / "incidents.json").resolve()
    assert loaded.agents.debt.thresholds.high_risk == 0.75
    assert loaded.extractors.git.churn_window_days == 90


def test_invalid_config_produces_clear_validation_error(tmp_path: Path) -> None:
    config_path = tmp_path / "strata.yml"
    config_path.write_text(
        (
            "system: []\n"
            "repositories: []\n"
            "services: []\n"
            "teams: []\n"
            "capabilities: []\n"
            "incidents: []\n"
            "agents: {}\n"
        ),
        encoding="utf-8",
    )

    with pytest.raises(ConfigError, match="system must be a mapping"):
        load_config(config_path)


def test_duplicate_ids_are_rejected(tmp_path: Path) -> None:
    config_path = tmp_path / "strata.yml"
    config_path.write_text(
        """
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
  - id: payments
    name: Payments Backup Team

capabilities:
  - id: payments
    name: Payments
    implemented_by:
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
        encoding="utf-8",
    )

    with pytest.raises(ConfigError, match="Duplicate value 'payments' found for teams\\[\\]\\.id"):
        load_config(config_path)


def test_missing_referenced_services_or_teams_are_rejected(tmp_path: Path) -> None:
    config_path = tmp_path / "strata.yml"
    invalid = DEFAULT_CONFIG_YAML.replace("team: payments", "team: platform", 1)
    config_path.write_text(invalid, encoding="utf-8")

    with pytest.raises(ConfigError, match="references unknown team 'platform'"):
        load_config(config_path)


def test_relative_paths_resolve_from_config_location(tmp_path: Path) -> None:
    nested_dir = tmp_path / "config"
    nested_dir.mkdir()
    config_path = nested_dir / "strata.yml"
    config_path.write_text(DEFAULT_CONFIG_YAML, encoding="utf-8")

    loaded = load_config(config_path)

    assert loaded.repositories[0].path == (nested_dir / "billing-service").resolve()
    assert loaded.incidents[0].path == (nested_dir / "incidents.json").resolve()
