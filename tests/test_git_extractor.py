"""Tests for the local Git repository extractor and Git event projection."""

from __future__ import annotations

import shutil
import subprocess
from datetime import UTC, datetime
from pathlib import Path

import pytest

from strata.config import load_config
from strata.core.ids import engineer_id
from strata.extractors import ExtractContext, GitRepositoryExtractor
from strata.graph import ConfigEventProjector, InMemoryGraphStore


def _git_available() -> bool:
    return shutil.which("git") is not None


def _run_git(repo_path: Path, *args: str, env: dict[str, str] | None = None) -> None:
    subprocess.run(
        ["git", "-C", str(repo_path), *args],
        check=True,
        capture_output=True,
        text=True,
        env=env,
    )


def _create_fixture_repo(tmp_path: Path) -> Path:
    repo_path = tmp_path / "billing-service"
    repo_path.mkdir()
    _run_git(repo_path, "init")
    _run_git(repo_path, "config", "user.name", "Local Tester")
    _run_git(repo_path, "config", "user.email", "local@example.com")

    app_file = repo_path / "app.py"
    app_file.write_text("print('v1')\n", encoding="utf-8")
    _run_git(repo_path, "add", "app.py")
    _run_git(
        repo_path,
        "commit",
        "-m",
        "initial commit",
        env={
            "GIT_AUTHOR_NAME": "Alice Example",
            "GIT_AUTHOR_EMAIL": "Alice.Example@Example.com",
            "GIT_COMMITTER_NAME": "Alice Example",
            "GIT_COMMITTER_EMAIL": "Alice.Example@Example.com",
        },
    )

    app_file.write_text("print('v2')\n", encoding="utf-8")
    notes_file = repo_path / "notes.txt"
    notes_file.write_text("tracked note\n", encoding="utf-8")
    _run_git(repo_path, "add", "app.py", "notes.txt")
    _run_git(
        repo_path,
        "commit",
        "-m",
        "second commit",
        env={
            "GIT_AUTHOR_NAME": "Bob Example",
            "GIT_AUTHOR_EMAIL": "Bob.Example@Example.com",
            "GIT_COMMITTER_NAME": "Bob Example",
            "GIT_COMMITTER_EMAIL": "Bob.Example@Example.com",
        },
    )
    return repo_path


def _write_config(tmp_path: Path, repo_path: Path) -> Path:
    config_path = tmp_path / "strata.yml"
    config_path.write_text(
        f"""
system:
  name: demo-commerce

repositories:
  - name: billing-service
    path: {repo_path.as_posix()}
    service: billing

services:
  - id: billing
    name: Billing Service
    owns:
      team: payments

teams:
  - id: payments
    name: Payments Team
    members:
      - alice@example.com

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

extractors:
  git:
    enabled: true
    churn_window_days: 3650
    strict_paths: false
""".strip()
        + "\n",
        encoding="utf-8",
    )
    return config_path


@pytest.mark.skipif(not _git_available(), reason="git CLI is required for Git extractor tests")
def test_git_extractor_emits_expected_events_from_fixture_repo(tmp_path: Path) -> None:
    repo_path = _create_fixture_repo(tmp_path)
    config = load_config(_write_config(tmp_path, repo_path))

    events = GitRepositoryExtractor().extract(
        ExtractContext(config=config, observed_at=datetime.now(UTC))
    )
    event_types = {event.event_type for event in events}

    assert "RepositoryDiscovered" in event_types
    assert "CommitDiscovered" in event_types
    assert "EngineerDiscovered" in event_types
    assert "CommitAuthoredByEngineer" in event_types
    assert "FileTouchedByCommit" in event_types
    assert "FileChurnMeasured" in event_types

    commit_events = [event for event in events if event.event_type == "CommitDiscovered"]
    assert len(commit_events) == 2


@pytest.mark.skipif(not _git_available(), reason="git CLI is required for Git extractor tests")
def test_git_author_emails_are_normalized_into_engineer_ids(tmp_path: Path) -> None:
    repo_path = _create_fixture_repo(tmp_path)
    config = load_config(_write_config(tmp_path, repo_path))

    events = GitRepositoryExtractor().extract(
        ExtractContext(config=config, observed_at=datetime.now(UTC))
    )
    engineer_events = {
        event.subject_id: event for event in events if event.event_type == "EngineerDiscovered"
    }

    assert engineer_id("Alice.Example@Example.com") in engineer_events
    assert engineer_id("Bob.Example@Example.com") in engineer_events


@pytest.mark.skipif(not _git_available(), reason="git CLI is required for Git extractor tests")
def test_git_extractor_emits_file_touch_events(tmp_path: Path) -> None:
    repo_path = _create_fixture_repo(tmp_path)
    config = load_config(_write_config(tmp_path, repo_path))

    events = GitRepositoryExtractor().extract(
        ExtractContext(config=config, observed_at=datetime.now(UTC))
    )
    file_touch_events = [event for event in events if event.event_type == "FileTouchedByCommit"]

    assert file_touch_events
    assert any(event.attributes["path"] == "app.py" for event in file_touch_events)
    assert any(event.attributes["path"] == "notes.txt" for event in file_touch_events)


def test_missing_git_repository_path_produces_warning(tmp_path: Path) -> None:
    missing_repo_path = tmp_path / "missing-repo"
    config = load_config(_write_config(tmp_path, missing_repo_path))
    extractor = GitRepositoryExtractor()

    events = extractor.extract(ExtractContext(config=config, observed_at=datetime.now(UTC)))

    assert events == []
    assert extractor.warnings
    assert "does not exist" in extractor.warnings[0]


@pytest.mark.skipif(not _git_available(), reason="git CLI is required for Git extractor tests")
def test_git_events_project_into_graph_mutations(tmp_path: Path) -> None:
    repo_path = _create_fixture_repo(tmp_path)
    config = load_config(_write_config(tmp_path, repo_path))
    events = GitRepositoryExtractor().extract(
        ExtractContext(config=config, observed_at=datetime.now(UTC))
    )
    batch = ConfigEventProjector().project(events)
    store = InMemoryGraphStore()

    store.apply_mutations(batch)

    assert store.get_node("repo:billing-service") is not None
    assert store.list_nodes(node_type="Commit")
    assert store.list_nodes(node_type="File")
    assert store.list_edges(edge_type="AUTHORED")
    assert store.list_edges(edge_type="TOUCHED")
