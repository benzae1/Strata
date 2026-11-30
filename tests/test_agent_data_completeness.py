"""End-to-end checks that agents see all ingested data."""

from __future__ import annotations

import os
import subprocess
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from strata.agents.debt_context import _GraphDebtContext
from strata.agents.security import DeterministicSecurityCandidateAgent
from strata.agents.security.context import _GraphSecurityContext
from strata.config import load_config
from strata.core.events import CanonicalEvent
from strata.graph import ConfigEventProjector, IngestionService, InMemoryGraphStore
from strata.graph.sqlite import SQLiteGraphStore
from strata.graph.store import GraphStore

_MODULE = (
    "def a():\n    return 1\n\n\ndef b():\n    return a()\n\n\ndef c(x):\n    a()\n    eval(x)\n"
)


@pytest.fixture(params=["memory", "sqlite"])
def store(request: pytest.FixtureRequest, tmp_path: Path) -> GraphStore:
    if request.param == "memory":
        return InMemoryGraphStore()
    return SQLiteGraphStore(tmp_path / "graph.db")


def _write_project(tmp_path: Path, file_count: int) -> tuple[Path, Path]:
    repo = tmp_path / "repo"
    repo.mkdir()
    for index in range(file_count):
        (repo / f"m{index:04}.py").write_text(_MODULE, encoding="utf-8")
    config = tmp_path / "strata.yml"
    config.write_text(
        """
system: {name: test}
repositories: [{name: r, path: ./repo, service: s}]
services:
  - {id: s, name: S, owns: {team: t}, depends_on: [postgres-auth-db]}
teams: [{id: t, name: T}]
capabilities: []
incidents: []
agents:
  debt: {enabled: true, thresholds: {high_risk: 0.75, medium_risk: 0.5}}
  security: {enabled: true}
""",
        encoding="utf-8",
    )
    return repo, config


def _commit(repo: Path, *, when: datetime) -> None:
    identity = {
        "GIT_AUTHOR_NAME": "A",
        "GIT_AUTHOR_EMAIL": "a@example.com",
        "GIT_COMMITTER_NAME": "A",
        "GIT_COMMITTER_EMAIL": "a@example.com",
        "GIT_AUTHOR_DATE": when.isoformat(),
        "GIT_COMMITTER_DATE": when.isoformat(),
    }
    for args in (["add", "-A"], ["-c", "commit.gpgsign=false", "commit", "-qm", "change"]):
        subprocess.run(["git", "-C", str(repo), *args], check=True, env={**os.environ, **identity})


# 1,100 files exceeds the old cap on File nodes; 200 exceeds only the old cap on edges.
@pytest.mark.parametrize("file_count", [200, 1100])
def test_agents_read_past_the_first_thousand_records(
    store: GraphStore, tmp_path: Path, file_count: int
) -> None:
    _, config = _write_project(tmp_path, file_count)
    IngestionService(graph_store=store).ingest(config)
    stats = store.graph_stats()
    assert stats.edge_count > 1000

    for context in (
        _GraphDebtContext.from_store(store),
        _GraphSecurityContext.from_store(store),
    ):
        assert len(context.nodes_by_id) == stats.node_count
        assert sum(map(len, context.edges_by_type.values())) == stats.edge_count

    findings = DeterministicSecurityCandidateAgent().run(
        graph_store=store, config=load_config(config)
    )
    assert len(findings) == file_count


def test_churn_counts_commits_inside_the_window_and_keeps_other_properties(
    store: GraphStore, tmp_path: Path
) -> None:
    repo, config = _write_project(tmp_path, 1)
    subprocess.run(["git", "-C", str(repo), "init", "-q"], check=True)
    now = datetime.now(UTC)
    for days_ago in (400, 300, 20, 10, 1):
        (repo / "m0000.py").write_text(f"{_MODULE}# {days_ago}\n", encoding="utf-8")
        _commit(repo, when=now - timedelta(days=days_ago))

    IngestionService(graph_store=store).ingest(config)

    node = store.get_node("file:r:m0000.py")
    assert node is not None
    assert node.properties["churn_commit_count"] == "3"
    assert node.properties["churn_window_days"] == "90"
    assert node.properties["path"] == "m0000.py"
    assert node.properties["line_count"] == "12"


def test_projector_merges_events_for_one_node_in_any_order() -> None:
    events = [
        CanonicalEvent("FileDiscovered", "t", "file:r:a", attributes={
            "repository_id": "repo:r", "path": "a"}),
        CanonicalEvent("FileChurnMeasured", "t", "file:r:a", attributes={
            "repository_id": "repo:r", "commit_count": "4", "window_days": "90"}),
        CanonicalEvent("FileMetricsMeasured", "t", "file:r:a", attributes={
            "repository_id": "repo:r", "line_count": "7", "size_bytes": "9"}),
    ]  # fmt: skip

    forward = ConfigEventProjector().project(events)

    assert forward == ConfigEventProjector().project(events[::-1])
    (mutation,) = forward.node_mutations
    assert mutation.properties == {
        "churn_commit_count": "4",
        "churn_window_days": "90",
        "line_count": "7",
        "path": "a",
        "repository_id": "repo:r",
        "size_bytes": "9",
    }
