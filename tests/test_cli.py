"""CLI smoke tests for scaffolded commands."""

from typer.testing import CliRunner

from strata.cli.main import app

runner = CliRunner()


def test_cli_help_smoke() -> None:
    result = runner.invoke(app, ["--help"])

    assert result.exit_code == 0
    assert "Developer tooling for software-system graph ingestion and analysis." in result.stdout


def test_cli_init_smoke() -> None:
    result = runner.invoke(app, ["init"])

    assert result.exit_code == 0
    assert "strata init is scaffolded" in result.stdout


def test_cli_ingest_smoke() -> None:
    result = runner.invoke(app, ["ingest", "--config", "strata.yml"])

    assert result.exit_code == 0
    assert "Config: strata.yml" in result.stdout


def test_cli_run_agent_smoke() -> None:
    result = runner.invoke(app, ["run-agent", "debt", "--config", "strata.yml"])

    assert result.exit_code == 0
    assert "Agent: debt" in result.stdout


def test_cli_findings_list_smoke() -> None:
    result = runner.invoke(app, ["findings", "list"])

    assert result.exit_code == 0
    assert "returns no findings yet" in result.stdout


def test_cli_findings_show_smoke() -> None:
    result = runner.invoke(app, ["findings", "show", "finding:debt:example"])

    assert result.exit_code == 0
    assert "Finding: finding:debt:example" in result.stdout


def test_cli_graph_stats_smoke() -> None:
    result = runner.invoke(app, ["graph", "stats"])

    assert result.exit_code == 0
    assert "placeholder metrics" in result.stdout
