"""Tests for extractor content fingerprints."""

from __future__ import annotations

from pathlib import Path

from strata.extractors.fingerprints import (
    fingerprint_bytes,
    fingerprint_config,
    fingerprint_file,
    fingerprint_git_state,
    fingerprint_incident_source,
    fingerprint_parser_input,
    fingerprint_parts,
)


def test_bytes_fingerprint_is_deterministic() -> None:
    content = b"stable-content"

    assert fingerprint_bytes(content) == fingerprint_bytes(content)
    assert len(fingerprint_bytes(content)) == 64


def test_file_fingerprint_changes_when_content_changes(
    tmp_path: Path,
) -> None:
    source = tmp_path / "source.py"
    source.write_text(
        "value = 1\n",
        encoding="utf-8",
    )

    original = fingerprint_file(source)

    source.write_text(
        "value = 2\n",
        encoding="utf-8",
    )

    changed = fingerprint_file(source)

    assert original != changed


def test_config_fingerprint_is_deterministic(
    tmp_path: Path,
) -> None:
    config_path = tmp_path / "strata.yml"
    config_path.write_text(
        "system:\n  name: example\n",
        encoding="utf-8",
    )

    first = fingerprint_config(config_path)
    second = fingerprint_config(config_path)

    assert first == second


def test_config_fingerprint_changes_with_extractor_version(
    tmp_path: Path,
) -> None:
    config_path = tmp_path / "strata.yml"
    config_path.write_text(
        "system:\n  name: example\n",
        encoding="utf-8",
    )

    version_one = fingerprint_config(
        config_path,
        extractor_version="1",
    )
    version_two = fingerprint_config(
        config_path,
        extractor_version="2",
    )

    assert version_one != version_two


def test_incident_fingerprint_changes_when_content_changes(
    tmp_path: Path,
) -> None:
    incident_path = tmp_path / "incidents.json"
    incident_path.write_text(
        "[]\n",
        encoding="utf-8",
    )

    original = fingerprint_incident_source(
        incident_path
    )

    incident_path.write_text(
        '[{"incident_id": "INC-1"}]\n',
        encoding="utf-8",
    )

    changed = fingerprint_incident_source(
        incident_path
    )

    assert original != changed


def test_incident_fingerprint_changes_with_extractor_version(
    tmp_path: Path,
) -> None:
    incident_path = tmp_path / "incidents.json"
    incident_path.write_text(
        "[]\n",
        encoding="utf-8",
    )

    version_one = fingerprint_incident_source(
        incident_path,
        extractor_version="1",
    )
    version_two = fingerprint_incident_source(
        incident_path,
        extractor_version="2",
    )

    assert version_one != version_two


def test_git_fingerprint_changes_when_head_changes() -> None:
    first = fingerprint_git_state(
        head_sha="abc123",
        churn_window_days=30,
    )
    second = fingerprint_git_state(
        head_sha="def456",
        churn_window_days=30,
    )

    assert first != second


def test_git_fingerprint_changes_when_window_changes() -> None:
    first = fingerprint_git_state(
        head_sha="abc123",
        churn_window_days=30,
    )
    second = fingerprint_git_state(
        head_sha="abc123",
        churn_window_days=60,
    )

    assert first != second


def test_git_head_is_normalized() -> None:
    first = fingerprint_git_state(
        head_sha="ABC123",
        churn_window_days=30,
    )
    second = fingerprint_git_state(
        head_sha="  abc123  ",
        churn_window_days=30,
    )

    assert first == second


def test_git_fingerprint_changes_with_extractor_version() -> None:
    version_one = fingerprint_git_state(
        head_sha="abc123",
        churn_window_days=30,
        extractor_version="1",
    )
    version_two = fingerprint_git_state(
        head_sha="abc123",
        churn_window_days=30,
        extractor_version="2",
    )

    assert version_one != version_two


def test_parser_fingerprint_changes_when_content_changes(
    tmp_path: Path,
) -> None:
    source = tmp_path / "module.py"
    source.write_text(
        "value = 1\n",
        encoding="utf-8",
    )

    original = fingerprint_parser_input(
        source,
        parser_version="python-ast-v1",
    )

    source.write_text(
        "value = 2\n",
        encoding="utf-8",
    )

    changed = fingerprint_parser_input(
        source,
        parser_version="python-ast-v1",
    )

    assert original != changed


def test_parser_fingerprint_changes_when_parser_version_changes(
    tmp_path: Path,
) -> None:
    source = tmp_path / "module.py"
    source.write_text(
        "value = 1\n",
        encoding="utf-8",
    )

    version_one = fingerprint_parser_input(
        source,
        parser_version="python-ast-v1",
    )
    version_two = fingerprint_parser_input(
        source,
        parser_version="python-ast-v2",
    )

    assert version_one != version_two


def test_parser_fingerprint_changes_when_extractor_version_changes(
    tmp_path: Path,
) -> None:
    source = tmp_path / "module.py"
    source.write_text(
        "value = 1\n",
        encoding="utf-8",
    )

    version_one = fingerprint_parser_input(
        source,
        parser_version="python-ast-v1",
        extractor_version="1",
    )
    version_two = fingerprint_parser_input(
        source,
        parser_version="python-ast-v1",
        extractor_version="2",
    )

    assert version_one != version_two


def test_composite_fingerprint_preserves_component_boundaries() -> None:
    assert fingerprint_parts(
        "ab",
        "c",
    ) != fingerprint_parts(
        "a",
        "bc",
    )
