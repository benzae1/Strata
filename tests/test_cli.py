"""CLI smoke tests for scaffolded commands."""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from click.testing import CliRunner as ClickCliRunner
from typer.testing import CliRunner

from strata.cli.main import app
from strata.config import load_config
from strata.core.findings import EvidenceItem, Finding, Recommendation, Severity
from strata.core.references import GraphNodeReference
from strata.graph import LocalFindingStore

runner = CliRunner()
filesystem_runner = ClickCliRunner()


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


def test_cli_help_smoke() -> None:
    result = runner.invoke(app, ["--help"])

    assert result.exit_code == 0
    assert "Developer tooling for software-system graph ingestion and analysis." in result.stdout


def test_cli_plain_help_command() -> None:
    result = runner.invoke(app, ["help"])

    assert result.exit_code == 0
    assert "Strata quickstart" in result.stdout
    assert "strata run all --config strata.yml" in result.stdout
    assert "docs/cli.md" in result.stdout


def test_python_module_entrypoint_prints_help() -> None:
    result = subprocess.run(
        [sys.executable, "-m", "strata.cli.main", "help"],
        check=False,
        capture_output=True,
        text=True,
    )

    assert result.returncode == 0
    assert "Strata quickstart" in result.stdout


def test_cli_init_smoke(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.chdir(tmp_path)
    result = runner.invoke(app, ["init"])

    assert result.exit_code == 0
    assert "Created strata.yml" in result.stdout
    assert Path("strata.yml").is_file()
    loaded = load_config(Path("strata.yml"))
    assert loaded.system.name == "demo-commerce"


def test_cli_config_template_stdout_includes_default_sections() -> None:
    result = runner.invoke(app, ["config", "template"])

    assert result.exit_code == 0
    assert "system:" in result.stdout
    assert "repositories:" in result.stdout
    assert "agents:" in result.stdout


def test_cli_config_template_can_write_local_llm_template(tmp_path: Path) -> None:
    output_path = tmp_path / "strata.local.yml"

    result = runner.invoke(
        app,
        [
            "config",
            "template",
            "--output",
            str(output_path),
            "--with-llm-local",
            "--llm-model",
            "gemma4:test",
        ],
    )

    assert result.exit_code == 0
    assert output_path.is_file()
    content = output_path.read_text(encoding="utf-8")
    assert "provider: local" in content
    assert "model: gemma4:test" in content
    assert "graph_store:" in content


def test_cli_config_validate_smoke(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.chdir(tmp_path)
    runner.invoke(app, ["init"])

    result = runner.invoke(app, ["config", "validate", "--config", "strata.yml"])

    assert result.exit_code == 0
    assert "Valid config:" in result.stdout
    assert "System: demo-commerce" in result.stdout
    assert "LLM: disabled" in result.stdout


def test_cli_ingest_smoke(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.chdir(tmp_path)
    runner.invoke(app, ["init"])
    result = runner.invoke(app, ["ingest", "--config", "strata.yml"])

    assert result.exit_code == 0
    assert "Project name: demo-commerce" in result.stdout
    assert "Events emitted:" in result.stdout
    assert "Nodes upserted:" in result.stdout
    assert "Edges upserted:" in result.stdout


def test_cli_ingest_invalid_config_shows_useful_error(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.chdir(tmp_path)
    Path("strata.yml").write_text("system: []\n", encoding="utf-8")

    result = runner.invoke(app, ["ingest", "--config", "strata.yml"])

    assert result.exit_code != 0
    assert "system must be a mapping" in result.output


def test_cli_run_debt_alias_delegates(monkeypatch: pytest.MonkeyPatch) -> None:
    called: dict[str, object] = {}

    def _fake_run_agent(
        agent_name: str,
        *,
        config: Path,
        store_path: Path,
        use_llm: bool | None,
    ) -> None:
        called["agent_name"] = agent_name
        called["config"] = config
        called["store_path"] = store_path
        called["use_llm"] = use_llm

    monkeypatch.setattr("strata.cli.main.run_agent_command", _fake_run_agent)

    result = runner.invoke(
        app,
        [
            "run",
            "debt",
            "--config",
            "demo.yml",
            "--store-path",
            "findings.json",
            "--no-llm",
        ],
    )

    assert result.exit_code == 0
    assert called == {
        "agent_name": "debt",
        "config": Path("demo.yml"),
        "store_path": Path("findings.json"),
        "use_llm": False,
    }


def test_cli_run_all_alias_delegates(monkeypatch: pytest.MonkeyPatch) -> None:
    called: dict[str, object] = {}

    def _fake_run_all(*, config: Path, store_path: Path, use_llm: bool | None) -> None:
        called["config"] = config
        called["store_path"] = store_path
        called["use_llm"] = use_llm

    monkeypatch.setattr("strata.cli.main.run_all_agents_command", _fake_run_all)

    result = runner.invoke(
        app,
        ["run", "all", "--config", "demo.yml", "--store-path", "findings.json", "--llm"],
    )

    assert result.exit_code == 0
    assert called == {
        "config": Path("demo.yml"),
        "store_path": Path("findings.json"),
        "use_llm": True,
    }


@pytest.mark.skipif(not _git_available(), reason="git CLI is required for debt agent CLI test")
def test_cli_run_agent_smoke(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    repo_path = _create_agent_fixture_repo(tmp_path)
    incident_path = tmp_path / "incidents.json"
    incident_path.write_text(
        """
[
  {
    "incident_id": "INC-901",
    "title": "Billing rules incident",
    "severity": "high",
    "timestamp": "2026-06-28T10:00:00Z",
    "status": "resolved",
    "linked_services": ["billing"],
    "linked_repositories": ["billing-service"],
    "linked_files": ["billing-service:billing/payment_rules.py"],
    "tags": ["payments"],
    "summary": "Retries failed in payment rules."
  },
  {
    "incident_id": "INC-902",
    "title": "Billing rules incident 2",
    "severity": "high",
    "timestamp": "2026-06-29T10:00:00Z",
    "status": "resolved",
    "linked_services": ["billing"],
    "linked_repositories": ["billing-service"],
    "linked_files": ["billing-service:billing/payment_rules.py"],
    "tags": ["payments"],
    "summary": "Queue retries regressed."
  }
]
""".strip(),
        encoding="utf-8",
    )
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
      - bob@example.com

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
      high_risk: 0.45
      medium_risk: 0.2

extractors:
  git:
    enabled: true
    churn_window_days: 30
    strict_paths: false
""".strip()
        + "\n",
        encoding="utf-8",
    )
    monkeypatch.chdir(tmp_path)

    result = runner.invoke(
        app,
        [
            "run-agent",
            "debt",
            "--config",
            str(config_path),
            "--store-path",
            "findings.json",
        ],
    )

    assert result.exit_code == 0
    assert "Agent: debt" in result.stdout
    assert "Findings emitted:" in result.stdout
    assert "payment_rules.py" in result.stdout
    stored_findings = LocalFindingStore(Path("findings.json")).list_findings()
    assert stored_findings


def test_cli_run_security_agent_offline(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    repo_path = _create_security_fixture_repo(tmp_path)
    config_path = tmp_path / "strata.yml"
    config_path.write_text(
        f"""
system:
  name: demo-security

repositories:
  - name: auth-service
    path: {repo_path.as_posix()}
    service: auth

services:
  - id: auth
    name: Auth Service
    owns:
      team: identity
    depends_on:
      - vault-auth-secrets

teams:
  - id: identity
    name: Identity Team

capabilities: []
incidents: []

agents:
  debt:
    enabled: true
    thresholds:
      high_risk: 0.75
      medium_risk: 0.5
  security:
    enabled: true
    thresholds:
      high_priority: 0.75
      candidate: 0.45
    llm:
      enabled: true

extractors:
  git:
    enabled: false
""".strip()
        + "\n",
        encoding="utf-8",
    )
    monkeypatch.chdir(tmp_path)

    result = runner.invoke(
        app,
        [
            "run-agent",
            "security",
            "--config",
            str(config_path),
            "--store-path",
            "findings.json",
            "--no-llm",
        ],
    )

    assert result.exit_code == 0
    assert "Agent: security" in result.stdout
    assert "Findings emitted:" in result.stdout
    stored_findings = LocalFindingStore(Path("findings.json")).list_findings()
    assert stored_findings
    assert any(
        item.value == "unverified"
        for item in stored_findings[0].evidence
        if item.evidence_type == "verification-status"
    )


def test_cli_run_agent_merges_findings_into_communal_store(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    with filesystem_runner.isolated_filesystem():
        store_path = Path("findings.json")
        LocalFindingStore(store_path).save_findings((_sample_security_finding(),))

        class _FakeRuntime:
            def run_agent(
                self,
                agent_name: str,
                *,
                config_path: Path,
                findings_store_path: Path,
                use_llm: bool | None = None,
            ):
                findings = (_sample_finding(),) if agent_name == "debt" else ()
                LocalFindingStore(findings_store_path).save_agent_findings(
                    agent_name,
                    findings,
                )
                return type(
                    "Result",
                    (),
                    {
                        "findings": findings,
                        "status": type("Status", (), {"value": "completed"})(),
                        "reason": None,
                    },
                )()

        monkeypatch.setattr("strata.cli.main.StrataRuntime", _FakeRuntime)

        result = runner.invoke(
            app,
            [
                "run-agent",
                "debt",
                "--config",
                "strata.yml",
                "--store-path",
                str(store_path),
            ],
        )

        assert result.exit_code == 0
        stored_findings = LocalFindingStore(store_path).list_findings()
        assert {finding.agent_name for finding in stored_findings} == {
            "debt",
            "security",
        }


def test_cli_run_all_agents_writes_communal_store(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    with filesystem_runner.isolated_filesystem():
        store_path = Path("findings.json")

        class _FakeRuntime:
            def run_enabled_agents(
                self,
                *,
                config_path: Path,
                findings_store_path: Path,
                use_llm: bool | None = None,
            ):
                debt_findings = (_sample_finding(),)
                security_findings = (_sample_security_finding(),)

                store = LocalFindingStore(findings_store_path)
                store.save_agent_findings("debt", debt_findings)
                store.save_agent_findings("security", security_findings)

                ingestion = type(
                    "Summary",
                    (),
                    {"config_path": config_path},
                )()

                debt_result = type(
                    "Result",
                    (),
                    {
                        "agent_name": "debt",
                        "status": type("Status", (), {"value": "completed"})(),
                        "findings": debt_findings,
                        "reason": None,
                    },
                )()

                security_result = type(
                    "Result",
                    (),
                    {
                        "agent_name": "security",
                        "status": type("Status", (), {"value": "completed"})(),
                        "findings": security_findings,
                        "reason": None,
                    },
                )()

                return type(
                    "Execution",
                    (),
                    {
                        "ingestion": ingestion,
                        "agent_results": (debt_result, security_result),
                    },
                )()

        monkeypatch.setattr("strata.cli.main.StrataRuntime", _FakeRuntime)

        result = runner.invoke(
            app,
            [
                "run-all-agents",
                "--config",
                "strata.yml",
                "--store-path",
                str(store_path),
            ],
        )

        assert result.exit_code == 0
        assert "debt: completed, 1 findings" in result.stdout
        assert "security: completed, 1 findings" in result.stdout
        stored_findings = LocalFindingStore(store_path).list_findings()
        assert {finding.agent_name for finding in stored_findings} == {
            "debt",
            "security",
        }


def test_cli_findings_list_smoke() -> None:
    with filesystem_runner.isolated_filesystem():
        store_path = Path("findings.json")
        LocalFindingStore(store_path).save_findings((_sample_finding(),))
        result = runner.invoke(
            app,
            ["findings", "list", "--store-path", str(store_path)],
        )

        assert result.exit_code == 0
        assert "finding:debt:" in result.stdout
        assert "Billing file has debt" in result.stdout


def test_cli_findings_list_shows_agent_runs_even_when_zero_findings() -> None:
    with filesystem_runner.isolated_filesystem():
        store_path = Path("findings.json")
        store = LocalFindingStore(store_path)
        store.save_agent_findings("security", ())

        result = runner.invoke(
            app,
            ["findings", "list", "--store-path", str(store_path)],
        )

        assert result.exit_code == 0
        assert "Agent runs:" in result.stdout
        assert "security: 0 findings" in result.stdout
        assert f"No findings found in {store_path}." in result.stdout


def test_cli_findings_show_smoke() -> None:
    with filesystem_runner.isolated_filesystem():
        finding = _sample_finding()
        store_path = Path("findings.json")
        LocalFindingStore(store_path).save_findings((finding,))
        result = runner.invoke(
            app,
            [
                "findings",
                "show",
                finding.finding_id,
                "--store-path",
                str(store_path),
            ],
        )

        assert result.exit_code == 0
        assert f"Finding ID: {finding.finding_id}" in result.stdout
        assert "Evidence:" in result.stdout
        assert "Recommendations:" in result.stdout


def test_cli_graph_stats_smoke(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.chdir(tmp_path)
    runner.invoke(app, ["init"])
    result = runner.invoke(app, ["graph", "stats", "--config", "strata.yml"])

    assert result.exit_code == 0
    assert "Project name: demo-commerce" in result.stdout
    assert "Nodes:" in result.stdout
    assert "Edges:" in result.stdout


def test_cli_ui_command_delegates_to_ui_helper(monkeypatch: pytest.MonkeyPatch) -> None:
    called: dict[str, object] = {}

    def _fake_ui_main(argv: list[str]) -> None:
        called["argv"] = argv

    monkeypatch.setattr("strata.cli.main.ui_serve_main", _fake_ui_main)

    result = runner.invoke(
        app,
        [
            "ui",
            "--config",
            "demo.yml",
            "--findings-store-path",
            "findings.json",
            "--host",
            "0.0.0.0",
            "--port",
            "9000",
        ],
    )

    assert result.exit_code == 0
    assert called["argv"] == [
        "--config",
        "demo.yml",
        "--findings-store-path",
        "findings.json",
        "--host",
        "0.0.0.0",
        "--port",
        "9000",
    ]


def _sample_finding() -> Finding:
    file_node = GraphNodeReference(node_id="file:billing-service:src/app.py", node_type="File")
    return Finding.create(
        agent_name="debt",
        title="Billing file has debt",
        severity=Severity.HIGH,
        confidence=0.82,
        affected_nodes=(file_node,),
        summary="The billing file is risky due to churn and incidents.",
        evidence=(
            EvidenceItem(
                evidence_type="churn",
                label="Recent churn",
                value="12 commits in 30 days",
                source_node_id=file_node.node_id,
            ),
        ),
        recommendations=(
            Recommendation(
                summary="Reduce file scope",
                action="Split worker orchestration from request handling.",
                priority="high",
            ),
        ),
    )


def _sample_security_finding() -> Finding:
    file_node = GraphNodeReference(node_id="file:auth-service:src/auth.py", node_type="File")
    return Finding.create(
        agent_name="security",
        title="Security review candidate",
        severity=Severity.LOW,
        confidence=0.41,
        affected_nodes=(file_node,),
        summary="A suspicious security path should be reviewed.",
        evidence=(
            EvidenceItem(
                evidence_type="verification-status",
                label="Verification status",
                value="unverified",
                source_node_id=file_node.node_id,
            ),
        ),
        recommendations=(
            Recommendation(
                summary="Inspect the candidate path",
                action="Review the surrounding authorization checks.",
                priority="medium",
            ),
        ),
    )


def _create_agent_fixture_repo(tmp_path: Path) -> Path:
    repo_path = tmp_path / "billing-service"
    billing_dir = repo_path / "billing"
    billing_dir.mkdir(parents=True)
    _run_git(repo_path, "init")
    _run_git(repo_path, "config", "user.name", "Local Tester")
    _run_git(repo_path, "config", "user.email", "local@example.com")

    payment_rules = billing_dir / "payment_rules.py"
    payment_rules.write_text(
        "\n".join(
            [
                "def load_rules():",
                "    return [1, 2, 3]",
                "",
                "def apply_rules(amount, retries, gateway, ledger, flags):",
                "    total = amount",
                "    if retries > 3:",
                "        total += 1",
                "    if gateway == 'fallback':",
                "        total += 2",
                "    if ledger == 'stale':",
                "        total += 3",
                "    if flags.get('vip'):",
                "        total += 4",
                "    return total",
                "",
                "def retry_failed(events):",
                "    failures = []",
                "    for event in events:",
                "        if event.get('retryable'):",
                "            failures.append(event)",
                "    return failures",
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    _run_git(repo_path, "add", ".")
    _run_git(
        repo_path,
        "commit",
        "-m",
        "initial payment rules",
        env={
            "GIT_AUTHOR_NAME": "Alice Example",
            "GIT_AUTHOR_EMAIL": "alice@example.com",
            "GIT_COMMITTER_NAME": "Alice Example",
            "GIT_COMMITTER_EMAIL": "alice@example.com",
        },
    )

    payment_rules.write_text(
        payment_rules.read_text(encoding="utf-8") + "\n# tweak\n",
        encoding="utf-8",
    )
    _run_git(repo_path, "add", ".")
    _run_git(
        repo_path,
        "commit",
        "-m",
        "adjust retries",
        env={
            "GIT_AUTHOR_NAME": "Bob Example",
            "GIT_AUTHOR_EMAIL": "bob@example.com",
            "GIT_COMMITTER_NAME": "Bob Example",
            "GIT_COMMITTER_EMAIL": "bob@example.com",
        },
    )
    return repo_path


def _create_security_fixture_repo(tmp_path: Path) -> Path:
    repo_path = tmp_path / "auth-service"
    auth_dir = repo_path / "auth"
    auth_dir.mkdir(parents=True)
    (auth_dir / "permissions.py").write_text(
        "\n".join(
            [
                "import pickle",
                "",
                "class BasePermission:",
                "    pass",
                "",
                "class PermissionGuard(BasePermission):",
                "    pass",
                "",
                "def load_policy(payload: bytes):",
                "    return pickle.loads(payload)",
                "",
                "def check_permission(payload: bytes):",
                "    return load_policy(payload)",
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    return repo_path
