from pathlib import Path
from unittest.mock import Mock

from strata.application.models import RunStatus
from strata.application.runtime import StrataRuntime
from strata.config import DEFAULT_CONFIG_YAML
from strata.extractors import ConfigExtractor
from strata.graph.memory import InMemoryGraphStore


def _write_config(tmp_path: Path) -> Path:
    config_path = tmp_path / "strata.yml"
    config_path.write_text(DEFAULT_CONFIG_YAML, encoding="utf-8")
    return config_path


def test_run_agent_reports_completed_with_zero_findings(tmp_path: Path) -> None:
    runtime = StrataRuntime(
        graph_store=InMemoryGraphStore(),
        extractors=(ConfigExtractor(),),
    )

    result = runtime.run_agent(
        "debt",
        config_path=_write_config(tmp_path),
        findings_store_path=tmp_path / "findings.json",
        use_llm=False,
    )

    assert result.status is RunStatus.COMPLETED
    assert result.agent_name == "debt"


def test_run_enabled_agents_skips_disabled_agents(tmp_path: Path) -> None:
    runtime = StrataRuntime(
        graph_store=InMemoryGraphStore(),
        extractors=(ConfigExtractor(),),
    )

    summary = runtime.run_enabled_agents(
        config_path=_write_config(tmp_path),
        findings_store_path=tmp_path / "findings.json",
        use_llm=False,
    )

    results = {result.agent_name: result for result in summary.agent_results}

    assert results["debt"].status is RunStatus.COMPLETED
    assert results["security"].status is RunStatus.SKIPPED
    assert results["security"].reason == "Agent is disabled in configuration."

def test_run_enabled_agents_reports_failed_agent(tmp_path: Path) -> None:
    failing_runner = Mock(side_effect=RuntimeError("agent failed"))

    runtime = StrataRuntime(
        graph_store=InMemoryGraphStore(),
        extractors=(ConfigExtractor(),),
        agent_runner=failing_runner,
    )

    summary = runtime.run_enabled_agents(
        config_path=_write_config(tmp_path),
        findings_store_path=tmp_path / "findings.json",
        use_llm=False,
    )

    results = {result.agent_name: result for result in summary.agent_results}

    assert results["debt"].status is RunStatus.FAILED
    assert results["debt"].reason == "agent failed"


def test_run_agent_skips_disabled_agent(tmp_path: Path) -> None:
    runtime = StrataRuntime(
        graph_store=InMemoryGraphStore(),
        extractors=(ConfigExtractor(),),
    )

    result = runtime.run_agent(
        "security",
        config_path=_write_config(tmp_path),
        findings_store_path=tmp_path / "findings.json",
        use_llm=False,
    )

    assert result.status is RunStatus.SKIPPED
    assert result.agent_name == "security"
    assert result.findings == ()
    assert result.reason == "Agent is disabled in configuration."


def test_run_enabled_agents_uses_injected_run_id(tmp_path: Path) -> None:
    runtime = StrataRuntime(
        graph_store=InMemoryGraphStore(),
        extractors=(ConfigExtractor(),),
        run_id_factory=lambda: "test-run-id",
    )

    summary = runtime.run_enabled_agents(
        config_path=_write_config(tmp_path),
        findings_store_path=tmp_path / "findings.json",
        use_llm=False,
    )

    assert summary.run_id == "test-run-id"