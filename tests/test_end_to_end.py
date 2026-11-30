"""End-to-end behavior on real repositories, from ingestion to exit codes."""

from __future__ import annotations

import json
import os
import sys
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

import strata.agents.runtime as agent_runtime
from strata.agents.debt import OwnershipWeightedDebtAgent
from strata.application.models import AgentRunResult, RunStatus
from strata.application.runtime import StrataRuntime
from strata.cli import main as cli
from strata.config import ConfigError, load_config
from strata.core.findings import Finding, Severity
from strata.core.history import FindingLifecycle
from strata.graph import IngestionService, IngestionSummary, InMemoryGraphStore
from strata.graph.sqlite import SQLiteGraphStore
from strata.graph.store import GraphStore
from strata.llm.client import LLMRequest, LLMResponse, LLMTokenUsage
from strata.persistence.atomic import AtomicFile
from strata.persistence.local_store import LocalFindingStore
from tests.project_fixture import Project

runner = CliRunner()


@pytest.fixture
def project(tmp_path: Path) -> Project:
    return Project(tmp_path)


@pytest.fixture(params=["memory", "sqlite"])
def store(request: pytest.FixtureRequest, tmp_path: Path) -> GraphStore:
    if request.param == "memory":
        return InMemoryGraphStore()
    return SQLiteGraphStore(tmp_path / "graph.db")


def _ingest(project: Project, store: GraphStore) -> IngestionSummary:
    return IngestionService(graph_store=store).ingest(project.config)


def _paths(store: GraphStore) -> set[str]:
    return {node.properties["path"] for node in store.list_nodes(node_type="File")}


def _run(project: Project, agent: str, **kwargs: Any) -> AgentRunResult:
    return StrataRuntime().run_agent(
        agent, config_path=project.config, findings_store_path=project.store, **kwargs
    )


def _debt_scores(project: Project) -> dict[str, float]:
    store = InMemoryGraphStore()
    _ingest(project, store)
    records = OwnershipWeightedDebtAgent().run_ranked(
        graph_store=store, config=load_config(project.config)
    )
    return {
        record.finding.affected_nodes[0].node_id.split(":", 2)[2]: record.risk_score
        for record in records
    }


def _file(store: GraphStore, path: str) -> dict[str, str]:
    node = store.get_node(f"file:r:{path}")
    assert node is not None
    return node.properties


# --- odd inputs -------------------------------------------------------------


def test_odd_files_are_skipped_individually(project: Project) -> None:
    project.write("good.py", "def f():\n    return 1\n")
    project.write("latin.py", "x = 'caf\xe9'\n".encode("latin-1"))
    project.write("declared.py", "# -*- coding: latin-1 -*-\nx = 'caf\xe9'\n".encode("latin-1"))
    project.write("nul.py", b"x = 1\0\n")
    project.write("deep.py", "x = " + "(" * 5000 + ")" * 5000)
    project.write("image.png", b"\x89PNG\0\0\n\n\n")
    if os.name != "nt":
        (project.repo / "broken").symlink_to("nowhere")
    store = InMemoryGraphStore()

    summary = _ingest(project, store)

    assert {"good.py", "latin.py", "declared.py", "nul.py", "image.png"} <= _paths(store)
    assert "broken" not in _paths(store)
    assert store.get_node("function:r:good.py:f") is not None
    skipped = {name for name in ("latin", "nul", "deep") if f"{name}.py" in str(summary.warnings)}
    assert skipped == {"latin", "nul", "deep"}
    assert "declared.py" not in str(summary.warnings)
    assert "line_count" not in _file(store, "image.png")


@pytest.mark.skipif(
    os.name == "nt" or getattr(os, "geteuid", lambda: 1)() == 0, reason="needs file permissions"
)
def test_unreadable_file_is_reported(project: Project) -> None:
    project.write("ok.py", "x = 1\n")
    secret = project.write("locked.py", "x = 1\n")
    secret.chmod(0)
    store = InMemoryGraphStore()

    summary = _ingest(project, store)

    assert _paths(store) == {"ok.py", "locked.py"}
    assert "line_count" not in _file(store, "locked.py")
    assert "locked.py" in str(summary.warnings)


def test_author_without_a_valid_email_is_kept(project: Project) -> None:
    project.write("a.py", "x = 1\n")
    project.commit(name="Build Bot", email="builduser")
    store = InMemoryGraphStore()

    _ingest(project, store)

    assert store.get_node("engineer:builduser@no-email.invalid") is not None


def test_repository_without_commits_is_not_an_error(project: Project) -> None:
    project.write("a.py", "x = 1\n")
    store = InMemoryGraphStore()

    assert _ingest(project, store).warnings == ()
    assert _file(store, "a.py")["churn_commit_count"] == "0"


@pytest.mark.parametrize("name", ["café.py", "with space.py", 'quo"te.py', "new\nline.py"])
def test_unusual_names_receive_their_own_history(project: Project, name: str) -> None:
    if os.name == "nt" and not name.isprintable() or os.name == "nt" and '"' in name:
        pytest.skip("not a valid Windows file name")
    project.write(name, "x = 1\n")
    project.commit()
    store = InMemoryGraphStore()

    _ingest(project, store)

    (node,) = store.list_nodes(node_type="File")
    assert node.properties["churn_commit_count"] == "1"
    assert node.properties["line_count"] == "1"


def test_gitignored_and_cache_files_are_not_scanned(project: Project) -> None:
    project.write(".gitignore", "ignored/\n*.log\n")
    project.write("ignored/a.py", "x = 1\n")
    project.write("run.log", "x\n")
    project.write(".mypy_cache/cache.db", "x\n")
    project.write("a.py", "x = 1\n")
    store = InMemoryGraphStore()

    _ingest(project, store)

    assert _paths(store) == {".gitignore", "a.py"}


def test_monorepo_subdirectory_sees_only_its_own_history(tmp_path: Path) -> None:
    project = Project(tmp_path, subdirectory="svc")
    project.write("svc/a.py", "x = 1\n")
    project.commit()
    project.write("other/b.py", "y = 1\n")
    project.commit(email="outsider@example.com")
    store = InMemoryGraphStore()

    _ingest(project, store)

    assert _paths(store) == {"a.py"}
    assert _file(store, "a.py")["churn_commit_count"] == "1"
    assert len(store.list_nodes(node_type="Commit")) == 1
    assert store.get_node("engineer:outsider@example.com") is None


def test_deleted_files_do_not_reappear_from_history(project: Project) -> None:
    project.write("a.py", "x = 1\n")
    project.write("gone.py", "x = 1\n")
    project.commit()
    (project.repo / "gone.py").unlink()
    project.commit()
    store = InMemoryGraphStore()

    _ingest(project, store)

    assert _paths(store) == {"a.py"}


# --- incremental graph state ------------------------------------------------


def test_missing_repository_keeps_last_good_data_and_keeps_warning(
    project: Project, store: GraphStore
) -> None:
    project.write("a.py", "import os\n\n\ndef f():\n    return 1\n")
    project.commit()
    _ingest(project, store)
    before = (store.list_nodes(), store.list_edges())
    project.repo.rename(project.root / "moved")

    first = _ingest(project, store)
    second = _ingest(project, store)

    assert (store.list_nodes(), store.list_edges()) == before
    assert first.warnings and first.warnings == second.warnings

    (project.root / "moved").rename(project.repo)
    project.write("b.py", "x = 1\n")
    (project.repo / "a.py").unlink()
    assert _ingest(project, store).warnings == ()
    assert _paths(store) == {"b.py"}


def test_unreadable_incident_source_keeps_last_good_incidents(
    project: Project, store: GraphStore
) -> None:
    project.write("a.py", "x = 1\n")
    incidents = project.root / "incidents.json"
    incidents.write_text(
        json.dumps(
            [
                {
                    "incident_id": "I1",
                    "title": "t",
                    "severity": "high",
                    "status": "open",
                    "summary": "s",
                    "timestamp": "2026-01-01T00:00:00Z",
                    "linked_services": ["s"],
                }
            ]
        ),
        encoding="utf-8",
    )
    text = project.config.read_text(encoding="utf-8")
    project.config.write_text(
        text.replace("incidents: []", "incidents: [{path: ./incidents.json}]"), encoding="utf-8"
    )
    _ingest(project, store)
    incidents.write_text("{not json", encoding="utf-8")

    _ingest(project, store)

    assert store.get_node("incident:i1") is not None
    assert len(store.list_edges(edge_type="RELATED_TO_INCIDENT")) == 1


def test_stale_properties_and_imports_after_reingestion(
    project: Project, store: GraphStore
) -> None:
    project.write("a.py", "import os\n")
    project.commit()
    _ingest(project, store)
    assert _file(store, "a.py")["churn_commit_count"] == "1"

    project.configure(extra="extractors: {git: {enabled: false}}")
    project.write("b.py", "import sys\n")
    _ingest(project, store)

    assert "churn_commit_count" not in _file(store, "a.py")
    assert {edge.target_id for edge in store.list_edges(edge_type="IMPORTS")} == {
        "module-ref:os",
        "module-ref:sys",
    }


def test_unchanged_source_edges_survive_a_file_disappearing_and_returning(
    project: Project, store: GraphStore
) -> None:
    project.write("a.py", "x = 1\n")
    project.write("b.py", "x = 1\n")
    project.commit()
    _ingest(project, store)
    touched = store.list_edges(edge_type="TOUCHED")
    (project.repo / "a.py").unlink()
    _ingest(project, store)
    assert len(store.list_edges(edge_type="TOUCHED")) == 1
    project.write("a.py", "x = 1\n")

    _ingest(project, store)

    assert store.list_edges(edge_type="TOUCHED") == touched


# --- debt signals -----------------------------------------------------------


def test_complexity_measures_branches_not_declarations(project: Project) -> None:
    branches = "".join(f"    if x == {i}:\n        return {i}\n" for i in range(60))
    project.write("branchy.py", f"def f(x):\n{branches}")
    project.write("trivial.py", "\n".join(f"def f{i}():\n    pass\n" for i in range(20)))
    project.write("package-lock.json", "{}\n" * 9000)
    project.configure(medium_risk=0.0)
    store = InMemoryGraphStore()
    _ingest(project, store)

    assert _file(store, "branchy.py")["max_cyclomatic"] == "61"
    assert _file(store, "trivial.py")["max_cyclomatic"] == "1"
    scores = _debt_scores(project)
    assert scores["branchy.py"] > scores["trivial.py"] + 0.1
    assert "package-lock.json" not in scores


@pytest.mark.parametrize(
    ("authors", "members", "expected"),
    [
        (["a"] * 8, (), 0.7),  # one person holds all knowledge
        (["a", "b"] * 4, (), 0.375),  # two people share it
        (["a", "b"] * 4, ("a@x.org", "b@x.org"), 0.375),
        (["a", "b"] * 4, ("owner@x.org",), 1.0),  # every change is from outside the team
    ],
)
def test_ownership_risk_uses_history_and_declared_team(
    project: Project, authors: list[str], members: tuple[str, ...], expected: float
) -> None:
    project.configure(members=members, medium_risk=0.0)
    for index, author in enumerate(authors):
        project.write("a.py", f"x = {index}\n")
        project.commit(email=f"{author}@x.org")
    text = project.config.read_text(encoding="utf-8")
    weights = (
        "weights: {complexity: 0, churn: 0, ownership_risk: 1, test_gap: 0, incident: 0}, "
        "thresholds:"
    )
    project.config.write_text(text.replace("thresholds:", weights, 1), encoding="utf-8")

    assert _debt_scores(project)["a.py"] == pytest.approx(expected)


def test_tests_are_matched_by_name_or_import_not_substring(project: Project) -> None:
    project.write("src/pkg/app.py", "x = 1\n")
    project.write("src/pkg/core.py", "x = 1\n")
    project.write("src/pkg/lonely.py", "x = 1\n")
    project.write("web/cart.ts", "let x = 1\n")
    project.write("tests/test_application.py", "from pkg.core import x\n")
    project.write("web/__tests__/cart.test.ts", "let x = 1\n")
    project.configure(medium_risk=0.0)
    _run(project, "debt")

    values = {
        finding.affected_nodes[0].node_id: next(
            item.value for item in finding.evidence if item.evidence_type == "test-gap"
        )
        for finding in LocalFindingStore(project.store).list_findings()
    }

    assert values["file:r:src/pkg/app.py"].startswith("0 direct")
    assert values["file:r:src/pkg/core.py"].startswith("1 direct")
    assert values["file:r:src/pkg/lonely.py"].startswith("0 direct")
    assert values["file:r:web/cart.ts"].startswith("1 direct")


# --- security signals -------------------------------------------------------

_VULNERABLE = """
import os, pickle, subprocess as sp, yaml, requests, hashlib
from os import system as run_it


def handler(request, cursor):
    eval(request)
    pickle.loads(request)
    os.system(request)
    run_it(request)
    sp.run(request, shell=True)
    yaml.load(request)
    cursor.execute(f"select * from t where id = {request}")
    requests.get("https://x", verify=False)


db_password = "hunter2-Prod!9"
"""

_SAFE = """
import ast, hashlib, pickle, subprocess, yaml

PASSWORD_FIELD = "password-input-1"
token_url = "https://example.com/token1"
password = "changeme-please1"


def handler(request, cursor, eval_result):
    eval("1 + 1")
    ast.literal_eval(request)
    pickle.dumps(request)
    subprocess.run(["ls", request])
    yaml.load(request, Loader=yaml.SafeLoader)
    cursor.execute("select * from t where id = ?", (request,))
    hashlib.md5(request, usedforsecurity=False)
"""


def test_vulnerable_code_is_found_without_declared_dependencies(project: Project) -> None:
    project.write("app.py", _VULNERABLE)

    findings = _run(project, "security").findings

    by_rule = {finding.rule_id: finding for finding in findings}
    assert set(by_rule) == {
        f"strata/python.{rule}"
        for rule in (
            "dynamic-code",
            "hardcoded-secret",
            "shell-command",
            "sql-string-building",
            "tls-verification-disabled",
            "unsafe-deserialization",
            "unsafe-yaml",
        )
    }
    shell = by_rule["strata/python.shell-command"]
    assert shell.severity is Severity.HIGH
    lines = [item.value for item in shell.evidence if item.evidence_type == "code-pattern"]
    assert lines == ["app.py:9", "app.py:10", "app.py:11"]
    assert "hunter2" not in project.store.read_text(encoding="utf-8")


def test_safe_code_is_not_flagged_by_sensitive_dependency_names(project: Project) -> None:
    project.configure(depends_on=("postgres-auth-db", "vault-secrets"))
    project.write("maths.py", "def a():\n    return 1\n\n\ndef b():\n    return a()\n")
    project.write("app.py", _SAFE)

    assert _run(project, "security").findings == ()


def test_keyword_matching_uses_whole_words(project: Project) -> None:
    project.configure(depends_on=("monkey-authors",))
    project.write("author_tokens_list.py", "def a():\n    return 1\n\n\ndef b():\n    return a()\n")

    assert _run(project, "security").findings == ()


def test_patterns_in_tests_are_low_severity(project: Project) -> None:
    project.write("tests/test_app.py", "import os\n\n\ndef test_x(v):\n    os.system(v)\n")

    (finding,) = _run(project, "security").findings
    assert finding.severity is Severity.LOW


def _sarif(*results: dict[str, Any]) -> str:
    driver = {
        "name": "Bandit",
        "rules": [{"id": "B602", "defaultConfiguration": {"level": "error"}}],
    }
    return json.dumps(
        {"version": "2.1.0", "runs": [{"tool": {"driver": driver}, "results": list(results)}]}
    )


def _sarif_result(uri: str, **extra: Any) -> dict[str, Any]:
    location = {"artifactLocation": {"uri": uri}, "region": {"startLine": 3}}
    return {
        "ruleId": "B602",
        "message": {"text": "shell"},
        "locations": [{"physicalLocation": location}],
        **extra,
    }


def test_sarif_results_become_findings(project: Project) -> None:
    project.write("src/app.py", "x = 1\n")
    project.write("src/b.py", "x = 1\n")
    absolute = (project.repo / "src" / "b.py").as_uri()
    (project.root / "bandit.sarif").write_text(
        _sarif(
            _sarif_result("src/app.py"),
            _sarif_result(absolute, level="note"),
            _sarif_result("../../etc/passwd"),
            _sarif_result("src/b.py", suppressions=[{"kind": "inSource"}]),
        ),
        encoding="utf-8",
    )
    project.configure(
        extra="extractors: {sarif: [{repository: r, path: ./bandit.sarif}]}",
    )

    result = _run(project, "security")

    assert {(item.rule_id, item.title, item.severity) for item in result.findings} == {
        ("bandit/B602", "B602: src/app.py", Severity.HIGH),
        ("bandit/B602", "B602: src/b.py", Severity.LOW),
    }
    assert "1 result(s)" in str(result.diagnostics)


@pytest.mark.parametrize("content", [None, "nope", "[]", '{"runs": [{}]}'])
def test_unreadable_sarif_report_warns(project: Project, content: str | None) -> None:
    project.write("a.py", "x = 1\n")
    if content is not None:
        (project.root / "r.sarif").write_text(content, encoding="utf-8")
    project.configure(extra="extractors: {sarif: [{repository: r, path: ./r.sarif}]}")

    assert "Could not read SARIF" in str(_ingest(project, InMemoryGraphStore()).warnings)


def test_sarif_config_must_name_a_known_repository(project: Project) -> None:
    project.configure(extra="extractors: {sarif: [{repository: nope, path: ./r.sarif}]}")

    with pytest.raises(ConfigError, match="unknown repository 'nope'"):
        load_config(project.config)


# --- identity, triage, and exit codes ---------------------------------------


def _risky(project: Project) -> Finding:
    project.write("a.py", "import os\n\n\ndef f(x):\n    os.system(x)\n")
    (finding,) = _run(project, "security").findings
    return finding


def _check(project: Project) -> int:
    return runner.invoke(cli.app, ["check", "--store-path", str(project.store)]).exit_code


def test_triage_survives_edits_to_the_flagged_file(project: Project) -> None:
    finding = _risky(project)
    assert _check(project) == 1
    store = LocalFindingStore(project.store)
    store.set_lifecycle(finding.finding_id, "accepted_risk", actor="me", reason="ok")
    project.write("a.py", "# one\n# two\nimport os\n\n\ndef f(x):\n    os.system(x)\n")
    project.commit()

    (edited,) = _run(project, "security").findings

    assert edited.finding_id == finding.finding_id
    assert edited.evidence != finding.evidence
    assert _check(project) == 0


def test_debt_finding_id_survives_changing_measurements(project: Project) -> None:
    project.configure(medium_risk=0.0)
    project.write("a.py", "def f():\n    return 1\n")
    (before,) = _run(project, "debt").findings
    project.write("a.py", "def f(x):\n    return 1 if x else 2\n# more\n")
    project.commit()
    (after,) = _run(project, "debt").findings

    assert before.evidence != after.evidence
    assert before.finding_id == after.finding_id


def test_new_rule_in_a_triaged_file_is_a_new_finding(project: Project) -> None:
    finding = _risky(project)
    LocalFindingStore(project.store).set_lifecycle(
        finding.finding_id, "false_positive", actor="me", reason="no"
    )
    project.write(
        "a.py", "import os\n\n\ndef f(x):\n    os.system(x)\n\n\ndef g(x):\n    os.popen(x)\n"
    )
    _run(project, "security")

    assert _check(project) == 1


def test_decision_survives_a_finding_disappearing_and_returning(project: Project) -> None:
    finding = _risky(project)
    store = LocalFindingStore(project.store)
    store.set_lifecycle(finding.finding_id, "false_positive", actor="me", reason="no")
    first_seen = store.list_history().records[finding.finding_id].first_seen_at

    store.save_agent_findings("security", ())
    gone = store.list_history().records[finding.finding_id]
    assert gone.lifecycle is FindingLifecycle.RESOLVED
    store.save_agent_findings("security", (finding,))

    back = store.list_history().records[finding.finding_id]
    assert back.lifecycle is FindingLifecycle.FALSE_POSITIVE
    assert back.first_seen_at == first_seen


def test_undecided_finding_reopens_and_escalation_voids_a_decision(project: Project) -> None:
    finding = replace(_risky(project), severity=Severity.MEDIUM)
    store = LocalFindingStore(project.store)
    store.save_agent_findings("security", (finding,))
    store.set_lifecycle(finding.finding_id, "accepted_risk", actor="me", reason="ok")

    store.save_agent_findings("security", (replace(finding, severity=Severity.CRITICAL),))

    record = store.list_history().records[finding.finding_id]
    assert record.lifecycle is FindingLifecycle.OPEN
    assert _check(project) == 1


def test_check_without_results_is_not_a_pass(project: Project) -> None:
    assert _check(project) == 2


def test_failed_agents_exit_nonzero(project: Project, monkeypatch: pytest.MonkeyPatch) -> None:
    def fail(*args: Any, **kwargs: Any) -> tuple[Finding, ...]:
        raise RuntimeError("boom")

    monkeypatch.setattr(cli, "StrataRuntime", lambda: StrataRuntime(agent_runner=fail))
    result = runner.invoke(
        cli.app,
        ["run", "all", "--config", str(project.config), "--store-path", str(project.store)],
    )

    assert result.exit_code == 1
    assert "boom" in result.stdout


class _StubLLM:
    def __init__(self, verdict: str | None) -> None:
        self._verdict = verdict

    def complete(self, request: LLMRequest) -> LLMResponse:
        if self._verdict is None:
            raise RuntimeError("401 bad key")
        source = json.loads(request.user_content)["source_slices"][0]
        return LLMResponse(
            text="x",
            model_id="m",
            structured_payload={
                "verdict": self._verdict,
                "dismissal_reason": "looks reviewed",
                "reasoning": [
                    {"node_id": source["node_id"], "start_line": 1, "end_line": 1, "summary": "s"}
                ],
            },
            token_usage=LLMTokenUsage(input_tokens=1, output_tokens=1, total_tokens=2),
        )


def _use_llm(project: Project, monkeypatch: pytest.MonkeyPatch, verdict: str | None) -> None:
    project.configure(
        extra=(
            "llm: {enabled: true, provider: local, model: m, prompt_version: v1, "
            "base_url: 'http://127.0.0.1:1/v1', max_output_tokens: 100}"
        )
    )
    monkeypatch.setattr(agent_runtime, "build_llm_client", lambda config: _StubLLM(verdict))


@pytest.mark.parametrize("command", [["run", "security"], ["run", "all"]])
def test_llm_failure_is_degraded_and_keeps_findings(
    project: Project, monkeypatch: pytest.MonkeyPatch, command: list[str]
) -> None:
    _risky(project)
    _use_llm(project, monkeypatch, None)

    result = runner.invoke(
        cli.app,
        [*command, "--llm", "--config", str(project.config), "--store-path", str(project.store)],
    )

    assert result.exit_code == 3
    assert "401 bad key" in result.stdout
    assert len(LocalFindingStore(project.store).list_findings()) == 1


def test_llm_dismissal_is_visible(project: Project, monkeypatch: pytest.MonkeyPatch) -> None:
    _risky(project)
    _use_llm(project, monkeypatch, "dismissed")

    result = _run(project, "security", use_llm=True)

    assert result.status is RunStatus.COMPLETED
    assert result.findings == ()
    assert "looks reviewed" in str(result.diagnostics)


def test_rerun_replaces_projected_findings(project: Project, store: GraphStore) -> None:
    project.write("a.py", "import os\n\n\ndef f(x):\n    os.system(x)\n")
    runtime = StrataRuntime(graph_store=store)
    arguments = {"config_path": project.config, "findings_store_path": project.store}
    runtime.run_agent("security", **arguments)
    evidence = len(store.list_nodes(node_type="Evidence"))
    project.write("a.py", "#\nimport os\n\n\ndef f(x):\n    os.system(x)\n")
    runtime.run_agent("security", **arguments)
    assert len(store.list_nodes(node_type="Evidence")) == evidence

    project.write("a.py", "x = 1\n")
    runtime.run_agent("security", **arguments)
    assert store.list_nodes(node_type="Finding") == []
    assert store.list_nodes(node_type="Evidence") == []


# --- persistence and platform -----------------------------------------------


def test_concurrent_agents_do_not_lose_findings(project: Project) -> None:
    finding = _risky(project)
    path = project.root / "shared.json"

    def save(index: int) -> None:
        name = f"agent-{index}"
        LocalFindingStore(path).save_agent_findings(
            name, (replace(finding, agent_name=name, finding_id=name),)
        )

    with ThreadPoolExecutor(12) as pool:
        list(pool.map(save, range(12)))

    assert len(LocalFindingStore(path).list_findings()) == 12


def test_failed_write_preserves_the_file_and_leaves_no_temporary(tmp_path: Path) -> None:
    target = AtomicFile(tmp_path / "data.json")
    target.write_json({"a": 1})

    with pytest.raises(TypeError):
        target.write_json({"a": object()})

    assert target.read_json() == {"a": 1}
    assert {path.name for path in tmp_path.iterdir()} == {"data.json", "data.json.lock"}


@pytest.mark.skipif(sys.platform == "win32", reason="simulates Windows on other platforms")
def test_persistence_uses_the_windows_lock_api(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import importlib
    import types

    import strata.persistence.atomic as atomic

    calls: list[int] = []
    fake = types.SimpleNamespace(
        LK_NBLCK=1, LK_UNLCK=0, locking=lambda fd, mode, size: calls.append(mode)
    )
    monkeypatch.setitem(sys.modules, "msvcrt", fake)
    monkeypatch.setitem(sys.modules, "fcntl", None)
    with monkeypatch.context() as patch:
        patch.setattr(sys, "platform", "win32")
        importlib.reload(atomic)
    try:
        atomic.AtomicFile(tmp_path / "x.json").write_json({"a": 1})
        assert calls == [1, 0]
    finally:
        monkeypatch.undo()
        importlib.reload(atomic)


def test_local_llm_quickstart_ingests(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    for command in (["init", "--with-llm-local"], ["config", "validate"], ["ingest"]):
        result = runner.invoke(cli.app, command)
        assert result.exit_code == 0, result.output
    assert (tmp_path / ".strata" / "graph.db").is_file()
