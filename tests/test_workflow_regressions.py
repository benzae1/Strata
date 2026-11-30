"""Regression tests for analysis, policy, and reporting workflows."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from typer.testing import CliRunner

from strata.api.app import create_app
from strata.cli.main import app
from strata.extractors.code import CodeStructureExtractor
from strata.extractors.git import GitRepositoryExtractor
from strata.graph import ingestion as ingestion_module
from strata.graph.ingestion import IngestionService
from strata.persistence.local_store import LocalFindingStore
from tests.project_fixture import Project

runner = CliRunner()


@pytest.fixture
def project(tmp_path: Path) -> Project:
    return Project(tmp_path)


def _run(project: Project, agent: str):
    return runner.invoke(app, [
        "run", agent, "--config", str(project.config), "--store-path", str(project.store),
        "--no-llm",
    ])


def _check(project: Project, *args: str):
    return runner.invoke(app, ["check", "--store-path", str(project.store), *args])


@pytest.mark.parametrize("agent", ["debt", "all"])
def test_incomplete_scan_cannot_resolve_findings_or_pass_ci(project: Project, agent: str) -> None:
    project.configure(medium_risk=0, high_risk=0.1)
    path = project.write("billing.py", "def charge():\n    return 1\n")
    project.commit()
    first = _run(project, agent)
    assert first.exit_code == 0, first.output
    store = LocalFindingStore(project.store)
    prior = store.list_findings()
    assert len(prior) == 1
    assert _check(project).exit_code == 1

    moved = project.repo.rename(project.root / "moved")
    failed = _run(project, agent)
    assert failed.exit_code == 2, failed.output
    assert "incomplete" in failed.output
    assert store.list_findings() == prior
    assert store.list_history().records[prior[0].finding_id].lifecycle.value == "open"
    assert _check(project).exit_code == 2

    moved.rename(project.repo)
    path.unlink()
    resumed = _run(project, agent)
    assert resumed.exit_code == 0, resumed.output
    assert store.list_history().records[prior[0].finding_id].lifecycle.value == "resolved"
    assert _check(project).exit_code == 0


def test_skipped_agent_keeps_loaded_graph_and_findings_view(project: Project) -> None:
    project.write("module.py", "x = 1\n")
    project.config.write_text(project.config.read_text(encoding="utf-8").replace(
        "security: {enabled: true}", "security: {enabled: false}"
    ), encoding="utf-8")
    with TestClient(create_app()) as client:
        config = {"config_path": str(project.config)}
        assert client.post("/ingest", json=config).json()["complete"]
        before = client.get("/graph/stats").json()
        assert before["node_count"] > 0
        response = client.post("/agents/security/run", json={
            **config, "findings_store_path": str(project.store), "use_llm": False,
        })
        assert response.status_code == 200
        assert response.json()["status"] == "skipped"
        assert "disabled" in response.json()["reason"]
        assert client.get("/graph/stats").json() == before
        assert not project.store.exists()


def test_unchanged_sqlite_ingest_skips_code_and_history_extraction(
    project: Project, monkeypatch: pytest.MonkeyPatch,
) -> None:
    project.configure(extra="graph_store: {adapter: sqlite, path: graph.db}")
    source = project.write("module.py", "x = 1\n")
    project.commit()
    first = IngestionService().ingest(project.config)
    assert first.complete and first.events_emitted > 0

    def unexpected(*args, **kwargs):
        pytest.fail("Unchanged ingestion ran an expensive extractor")

    with monkeypatch.context() as patch:
        patch.setattr(CodeStructureExtractor, "extract", unexpected)
        patch.setattr(GitRepositoryExtractor, "_read_git_history", unexpected)
        second = IngestionService().ingest(project.config, explain_plan=True)
    assert second.events_emitted == 0
    assert second.graph_stats == first.graph_stats
    assert {action for _, action in second.plan.extractor_actions} == {"skip"}

    source.write_text("def new_function():\n    return 2\n", encoding="utf-8")
    refresh = IngestionService()
    assert refresh.ingest(project.config).events_emitted > 0
    assert refresh.graph_store.get_node("function:r:module.py:new-function")
    assert IngestionService().ingest(project.config, full=True).events_emitted > 0


def test_checkpoint_expires_when_git_history_ages_out(
    project: Project, monkeypatch: pytest.MonkeyPatch,
) -> None:
    committed = datetime(2026, 7, 1, 10, tzinfo=UTC)

    class Clock(datetime):
        current = committed + timedelta(hours=23)

        @classmethod
        def now(cls, tz=None):
            return cls.current.astimezone(tz)

    monkeypatch.setattr(ingestion_module, "datetime", Clock)
    project.configure(extra=(
        "graph_store: {adapter: sqlite, path: graph.db}\n"
        "extractors: {git: {churn_window_days: 1}}"
    ))
    project.write("module.py", "x = 1\n")
    project.commit(when=committed)
    service = IngestionService()
    assert service.ingest(project.config).events_emitted > 0
    assert service.graph_store.list_nodes(node_type="Commit")
    assert service.ingest(project.config).events_emitted == 0

    Clock.current = committed + timedelta(days=1, seconds=2)
    assert service.ingest(project.config).events_emitted > 0
    assert service.graph_store.list_nodes(node_type="Commit") == []


def test_debt_uses_scoped_test_matches_and_measured_coverage(project: Project) -> None:
    project.configure(medium_risk=0, high_risk=0.95)
    project.write("billing/utils.py", "x = 1\n")
    project.write("billing/pay.py", "x = 1\n")
    project.write("shipping/tests/test_utils.py", "assert True\n")
    project.write("billing/tests/fixtures/test_utils.py", "x = 1\n")
    project.write("billing/tests/utils.json", "{}")
    project.write("tests/billing/test_pay.py", "assert True\n")
    project.config.write_text(project.config.read_text(encoding="utf-8").replace(
        "service: s}]", "service: s, coverage: ./coverage.json}]"
    ), encoding="utf-8")
    (project.root / "coverage.json").write_text(json.dumps({
        "files": {"billing/utils.py": {"summary": {"num_statements": 1, "covered_lines": 1}}},
    }), encoding="utf-8")

    result = _run(project, "debt")
    assert result.exit_code == 0, result.output
    findings = {
        item.locations[0].path: item
        for item in LocalFindingStore(project.store).list_findings()
    }
    utils = findings["billing/utils.py"]
    value = next(item.value for item in utils.evidence if item.evidence_type == "test-gap")
    assert value.startswith("0 direct") and "100%" in value
    assert all(item.summary != "Backfill nearby tests" for item in utils.recommendations)
    value = next(
        item.value for item in findings["billing/pay.py"].evidence
        if item.evidence_type == "test-gap"
    )
    assert value.startswith("1 direct")


def test_cli_baseline_only_gates_new_findings(project: Project) -> None:
    project.configure(medium_risk=0, high_risk=0.1)
    project.write("existing.py", "x = 1\n")
    assert _run(project, "debt").exit_code == 0
    baseline = project.root / "baseline.json"
    export = runner.invoke(app, [
        "export", "--store-path", str(project.store), "--output", str(baseline),
    ])
    assert export.exit_code == 0
    assert _check(project).exit_code == 1
    assert _check(project, "--baseline", str(baseline)).exit_code == 0

    project.write("new.py", "x = 1\n")
    assert _run(project, "debt").exit_code == 0
    check = _check(project, "--baseline", str(baseline))
    assert check.exit_code == 1
    assert "new.py" in check.output and "existing.py" not in check.output
    assert _check(project, "--baseline", str(project.root / "missing.json")).exit_code == 2


def test_sarif_export_keeps_file_and_line_locations(project: Project) -> None:
    project.configure(extra="extractors: {sarif: [{repository: r, path: input.sarif}]}")
    project.write("src/my file.py", "\nx = 1\n")
    (project.root / "input.sarif").write_text(json.dumps({
        "version": "2.1.0",
        "runs": [{
            "tool": {"driver": {"name": "fixture"}},
            "results": [{
                "ruleId": "example-rule",
                "level": "warning",
                "message": {"text": "Example diagnosis"},
                "locations": [{"physicalLocation": {
                    "artifactLocation": {"uri": "src/my%20file.py"}, "region": {"startLine": 2},
                }}],
            }, {
                "ruleId": "file-level",
                "message": {"text": "Example file-level diagnosis"},
                "locations": [{"physicalLocation": {
                    "artifactLocation": {"uri": "src/my%20file.py"},
                }}],
            }],
        }],
    }), encoding="utf-8")
    run = _run(project, "security")
    assert run.exit_code == 0, run.output
    report = project.root / "output.sarif"
    export = runner.invoke(app, [
        "export", "--store-path", str(project.store), "--sarif", "--output", str(report),
    ])
    assert export.exit_code == 0, export.output
    results = {
        item["ruleId"]: item for item in
        json.loads(report.read_text(encoding="utf-8"))["runs"][0]["results"]
    }
    assert len(results) == 2
    assert results["security/fixture/example-rule"]["locations"] == [{"physicalLocation": {
        "artifactLocation": {"uri": "src/my%20file.py"}, "region": {"startLine": 2},
    }}]
    assert results["security/fixture/file-level"]["locations"] == [{"physicalLocation": {
        "artifactLocation": {"uri": "src/my%20file.py"},
    }}]
