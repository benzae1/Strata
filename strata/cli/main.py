"""Typer CLI entry point for Strata."""

from __future__ import annotations

from pathlib import Path
from typing import Annotated

import typer

from strata.core.findings import FindingReference

app = typer.Typer(
    name="strata",
    help="Developer tooling for software-system graph ingestion and analysis.",
    no_args_is_help=True,
)
findings_app = typer.Typer(help="Inspect generated findings.")
graph_app = typer.Typer(help="Inspect graph data and metadata.")

app.add_typer(findings_app, name="findings")
app.add_typer(graph_app, name="graph")


def _render_placeholder(message: str) -> None:
    """Emit a consistent placeholder response for scaffolded commands."""

    typer.echo(message)


@app.command("init")
def init_command() -> None:
    """Initialize a Strata project."""

    _render_placeholder("strata init is scaffolded and not implemented yet.")


@app.command("ingest")
def ingest_command(
    config: Annotated[
        Path,
        typer.Option(
            "--config",
            help="Path to the Strata configuration file.",
        ),
    ] = Path("strata.yml"),
) -> None:
    """Run ingestion from configured data sources."""

    _render_placeholder(f"strata ingest is scaffolded. Config: {config}")


@app.command("run-agent")
def run_agent_command(
    agent_name: Annotated[str, typer.Argument(help="Agent name to execute.")],
    config: Annotated[
        Path,
        typer.Option(
            "--config",
            help="Path to the Strata configuration file.",
        ),
    ] = Path("strata.yml"),
) -> None:
    """Run a named analysis agent."""

    _render_placeholder(
        f"strata run-agent is scaffolded. Agent: {agent_name}. Config: {config}"
    )


@findings_app.command("list")
def findings_list_command() -> None:
    """List findings."""

    _render_placeholder("strata findings list is scaffolded and returns no findings yet.")


@findings_app.command("show")
def findings_show_command(
    finding_id: Annotated[str, typer.Argument(help="Finding identifier.")]
) -> None:
    """Show a single finding."""

    finding = FindingReference(finding_id=finding_id)
    _render_placeholder(f"strata findings show is scaffolded. Finding: {finding.finding_id}")


@graph_app.command("stats")
def graph_stats_command() -> None:
    """Show graph statistics."""

    _render_placeholder("strata graph stats is scaffolded and returns placeholder metrics.")


def main() -> None:
    """Run the Strata CLI."""

    app()
