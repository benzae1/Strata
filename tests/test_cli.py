"""CLI smoke tests for scaffolded commands."""

from __future__ import annotations

from pathlib import Path

import pytest
from typer.testing import CliRunner

from strata.cli.main import app
from strata.config import load_config

runner = CliRunner()


def test_cli_help_smoke() -> None:
    result = runner.invoke(app, ["--help"])

    assert result.exit_code == 0
    assert "Developer tooling for software-system graph ingestion and analysis." in result.stdout


def test_cli_init_smoke(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.chdir(tmp_path)
    result = runner.invoke(app, ["init"])

    assert result.exit_code == 0
    assert "Created strata.yml" in result.stdout
    assert Path("strata.yml").is_file()
    loaded = load_config(Path("strata.yml"))
    assert loaded.system.name == "demo-commerce"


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


def test_cli_graph_stats_smoke(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.chdir(tmp_path)
    runner.invoke(app, ["init"])
    result = runner.invoke(app, ["graph", "stats", "--config", "strata.yml"])

    assert result.exit_code == 0
    assert "Project name: demo-commerce" in result.stdout
    assert "Nodes:" in result.stdout
    assert "Edges:" in result.stdout
