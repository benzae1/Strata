"""Tests for typed extractor diagnostics and warning compatibility."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

from strata.config import load_config
from strata.diagnostics.models import Diagnostic, DiagnosticSeverity
from strata.extractors import (
    CodeStructureExtractor,
    ExtractContext,
    GitRepositoryExtractor,
    IncidentMetadataExtractor,
)


def _write_config(
    tmp_path: Path,
    *,
    repository_path: Path,
    incident_path: Path,
) -> Path:
    config_path = tmp_path / "strata.yml"

    config_path.write_text(
        f"""
system:
  name: diagnostics-test

repositories:
  - name: missing-repository
    path: {repository_path.as_posix()}
    service: example-service

services:
  - id: example-service
    name: Example Service
    owns:
      team: example-team

teams:
  - id: example-team
    name: Example Team

capabilities:
  - id: example-capability
    name: Example Capability
    implemented_by:
      - example-service

incidents:
  - path: {incident_path.as_posix()}

agents:
  debt:
    enabled: true
    thresholds:
      high_risk: 0.75
      medium_risk: 0.5

extractors:
  git:
    enabled: true
    strict_paths: false
""".strip()
        + "\n",
        encoding="utf-8",
    )

    return config_path


def _extract_context(
    tmp_path: Path,
) -> ExtractContext:
    missing_repository = tmp_path / "missing-repository"
    missing_incidents = tmp_path / "missing-incidents.json"

    config = load_config(
        _write_config(
            tmp_path,
            repository_path=missing_repository,
            incident_path=missing_incidents,
        )
    )

    return ExtractContext(
        config=config,
        observed_at=datetime.now(UTC),
    )


def test_code_extractor_exposes_typed_diagnostic_and_legacy_warning(
    tmp_path: Path,
) -> None:
    extractor = CodeStructureExtractor()

    events = extractor.extract(
        _extract_context(tmp_path)
    )

    assert events == []
    assert len(extractor.warnings) == 1
    assert len(extractor.diagnostics) == 1

    diagnostic = extractor.diagnostics[0]

    assert isinstance(diagnostic, Diagnostic)
    assert diagnostic.code == "extractor.code.repository_missing"
    assert diagnostic.severity == DiagnosticSeverity.WARNING
    assert diagnostic.component == extractor.name

    assert extractor.warnings[0] == diagnostic.message
    assert "Repository path does not exist for code scan" in diagnostic.message


def test_git_extractor_exposes_typed_diagnostic_and_legacy_warning(
    tmp_path: Path,
    monkeypatch,
) -> None:
    monkeypatch.setattr(
        "strata.extractors.git.shutil.which",
        lambda command: "git",
    )

    extractor = GitRepositoryExtractor()

    events = extractor.extract(
        _extract_context(tmp_path)
    )

    assert events == []
    assert len(extractor.warnings) == 1
    assert len(extractor.diagnostics) == 1

    diagnostic = extractor.diagnostics[0]

    assert isinstance(diagnostic, Diagnostic)
    assert diagnostic.code == "extractor.git.repository_missing"
    assert diagnostic.severity == DiagnosticSeverity.WARNING
    assert diagnostic.component == extractor.name

    assert extractor.warnings[0] == diagnostic.message
    assert "Repository path does not exist" in diagnostic.message


def test_incident_extractor_exposes_typed_diagnostic_and_legacy_warning(
    tmp_path: Path,
) -> None:
    extractor = IncidentMetadataExtractor()

    events = extractor.extract(
        _extract_context(tmp_path)
    )

    assert events == []
    assert len(extractor.warnings) == 1
    assert len(extractor.diagnostics) == 1

    diagnostic = extractor.diagnostics[0]

    assert isinstance(diagnostic, Diagnostic)
    assert diagnostic.code == "extractor.incident.source_missing"
    assert diagnostic.severity == DiagnosticSeverity.WARNING
    assert diagnostic.component == extractor.name

    assert extractor.warnings[0] == diagnostic.message
    assert "Incident source file does not exist" in diagnostic.message
