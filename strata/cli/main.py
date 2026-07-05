"""Typer CLI entry point for Strata."""

from __future__ import annotations

from pathlib import Path
from typing import Annotated

import typer

from strata.agents.runtime import run_named_agent, supported_agent_names
from strata.config import DEFAULT_CONFIG_YAML, ConfigError, load_config
from strata.core.findings import FindingReference
from strata.graph import FindingProjector, IngestionService, LocalFindingStore

app = typer.Typer(
    name="strata",
    help="Developer tooling for software-system graph ingestion and analysis.",
    no_args_is_help=True,
)
findings_app = typer.Typer(help="Inspect generated findings.")
graph_app = typer.Typer(help="Inspect graph data and metadata.")
DEFAULT_FINDINGS_STORE_PATH = Path(".strata") / "findings.json"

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
    store_path: Annotated[
        Path,
        typer.Option(
            "--store-path",
            help="Path to the local findings store.",
        ),
    ] = DEFAULT_FINDINGS_STORE_PATH,
    use_llm: Annotated[
        bool | None,
        typer.Option(
            "--llm/--no-llm",
            help="Override hybrid-agent LLM usage for this run.",
        ),
    ] = None,
) -> None:
    """Run a named analysis agent."""

    if agent_name not in supported_agent_names():
        supported = ", ".join(supported_agent_names())
        raise typer.BadParameter(
            f"Unsupported agent: {agent_name}. Supported agents: {supported}",
            param_hint="agent-name",
        )

    try:
        loaded_config = load_config(config)
        ingestion = IngestionService()
        summary = ingestion.ingest(config)
        findings = run_named_agent(
            agent_name,
            graph_store=ingestion.graph_store,
            config=loaded_config,
            use_llm=use_llm,
        )
    except (ConfigError, ValueError, RuntimeError) as exc:
        raise typer.BadParameter(str(exc), param_hint="--config") from exc

    ingestion.graph_store.apply_mutations(FindingProjector().project(list(findings)))
    LocalFindingStore(store_path).save_findings(findings)

    lines = [
        f"Agent: {agent_name}",
        f"Config: {summary.config_path}",
        f"Findings emitted: {len(findings)}",
        f"Findings store: {store_path}",
    ]
    for finding in findings[:5]:
        lines.append(
            f"- {finding.severity.value} | {finding.finding_id} | {finding.title}"
        )
    typer.echo("\n".join(lines))


@findings_app.command("list")
def findings_list_command(
    store_path: Annotated[
        Path,
        typer.Option(
            "--store-path",
            help="Path to the local findings store.",
        ),
    ] = DEFAULT_FINDINGS_STORE_PATH,
) -> None:
    """List findings."""

    findings = LocalFindingStore(store_path).list_findings()
    if not findings:
        typer.echo(f"No findings found in {store_path}.")
        return

    lines = [
        f"{finding.finding_id} | {finding.severity.value} | "
        f"{finding.agent_name} | {finding.title}"
        for finding in findings
    ]
    typer.echo("\n".join(lines))


@findings_app.command("show")
def findings_show_command(
    finding_id: Annotated[str, typer.Argument(help="Finding identifier.")],
    store_path: Annotated[
        Path,
        typer.Option(
            "--store-path",
            help="Path to the local findings store.",
        ),
    ] = DEFAULT_FINDINGS_STORE_PATH,
) -> None:
    """Show a single finding."""

    finding = FindingReference(finding_id=finding_id)
    stored_finding = LocalFindingStore(store_path).get_finding(finding.finding_id)
    if stored_finding is None:
        raise typer.BadParameter(
            f"Finding not found: {finding.finding_id}",
            param_hint="finding-id",
        )

    lines = [
        f"Finding ID: {stored_finding.finding_id}",
        f"Agent: {stored_finding.agent_name}",
        f"Title: {stored_finding.title}",
        f"Severity: {stored_finding.severity.value}",
        f"Confidence: {stored_finding.confidence:.2f}",
        f"Summary: {stored_finding.summary}",
        "Affected nodes: "
        + ", ".join(node.node_id for node in stored_finding.affected_nodes),
        "Evidence:",
    ]
    for item in stored_finding.evidence:
        evidence_source = item.source_node_id or item.source_data or "unknown"
        evidence_line = f"- {item.label}: {item.value} [{evidence_source}]"
        if item.explanation is not None:
            evidence_line = f"{evidence_line} ({item.explanation})"
        lines.append(evidence_line)
    lines.append("Recommendations:")
    for recommendation in stored_finding.recommendations:
        lines.append(
            f"- {recommendation.priority}: {recommendation.summary} | {recommendation.action}"
        )
    typer.echo("\n".join(lines))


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
