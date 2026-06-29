"""Typer CLI entry point for Strata."""

from __future__ import annotations

from pathlib import Path
from typing import Annotated

import typer

from strata.config import DEFAULT_CONFIG_YAML, ConfigError
from strata.core.findings import FindingReference
from strata.graph import IngestionService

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

    config_path = Path("strata.yml")
    if config_path.exists():
        raise typer.BadParameter(
            f"{config_path} already exists. Move it aside or remove it before running init again."
        )
    config_path.write_text(DEFAULT_CONFIG_YAML, encoding="utf-8")
    _render_placeholder(f"Created {config_path} with an example Strata configuration.")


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

    try:
        summary = IngestionService().ingest(config)
    except ConfigError as exc:
        raise typer.BadParameter(str(exc), param_hint="--config") from exc
    lines = [
        f"Config path: {summary.config_path}",
        f"Project name: {summary.project_name}",
        f"Events emitted: {summary.events_emitted}",
        f"Nodes upserted: {summary.nodes_upserted}",
        f"Edges upserted: {summary.edges_upserted}",
        f"Warnings: {len(summary.warnings)}",
    ]
    for warning in summary.warnings:
        lines.append(f"- {warning}")
    typer.echo("\n".join(lines))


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
def graph_stats_command(
    config: Annotated[
        Path,
        typer.Option(
            "--config",
            help="Path to the Strata configuration file.",
        ),
    ] = Path("strata.yml"),
) -> None:
    """Show graph statistics."""

    try:
        summary = IngestionService().ingest(config)
    except ConfigError as exc:
        raise typer.BadParameter(str(exc), param_hint="--config") from exc
    stats = summary.graph_stats
    lines = [
        f"Config path: {summary.config_path}",
        f"Project name: {summary.project_name}",
        f"Nodes: {stats.node_count}",
        f"Edges: {stats.edge_count}",
    ]
    if stats.node_counts_by_type:
        node_types = ", ".join(
            f"{node_type}={count}" for node_type, count in stats.node_counts_by_type.items()
        )
        lines.append(f"Node types: {node_types}")
    if stats.edge_counts_by_type:
        edge_types = ", ".join(
            f"{edge_type}={count}" for edge_type, count in stats.edge_counts_by_type.items()
        )
        lines.append(f"Edge types: {edge_types}")
    typer.echo("\n".join(lines))


def main() -> None:
    """Run the Strata CLI."""

    app()
