"""Typer CLI entry point for Strata."""

from __future__ import annotations

from pathlib import Path
from textwrap import dedent
from typing import Annotated

import typer

from strata.agents.runtime import run_named_agent, supported_agent_names
from strata.config import DEFAULT_CONFIG_YAML, ConfigError, load_config
from strata.core.findings import Finding, FindingReference
from strata.graph import FindingProjector, IngestionService, LocalFindingStore
from strata.graph.ingestion import IngestionSummary
from strata.ui.serve import main as ui_serve_main

app = typer.Typer(
    name="strata",
    help="Developer tooling for software-system graph ingestion and analysis.",
    no_args_is_help=True,
    add_completion=False,
    context_settings={"help_option_names": ["-h", "--help"]},
)
findings_app = typer.Typer(help="Inspect generated findings.")
graph_app = typer.Typer(help="Inspect graph data and metadata.")
config_app = typer.Typer(help="Create and validate Strata config files.")
run_app = typer.Typer(help="Short aliases for running one agent or all agents.")
DEFAULT_FINDINGS_STORE_PATH = Path(".strata") / "findings.json"

app.add_typer(findings_app, name="findings")
app.add_typer(graph_app, name="graph")
app.add_typer(config_app, name="config")
app.add_typer(run_app, name="run")


def _render_placeholder(message: str) -> None:
    """Emit a consistent placeholder response for scaffolded commands."""

    typer.echo(message)


def _build_template_yaml(
    *,
    with_llm_local: bool,
    llm_model: str,
    llm_base_url: str,
) -> str:
    template = DEFAULT_CONFIG_YAML.rstrip()
    if not with_llm_local:
        return template + "\n"

    llm_block = dedent(
        f"""

        llm:
          enabled: true
          provider: local
          model: {llm_model}
          base_url: {llm_base_url}
          max_output_tokens: 512
          prompt_version: 2026-07-local-v1
          cache:
            enabled: true
            path: .strata/llm-cache.json
            max_tokens_per_run: 50000
            record: true
            record_path: .strata/llm-fixtures.json
            audit_log_path: .strata/llm-audit.jsonl

        graph_store:
          adapter: sqlite
          path: .strata/graph.db
        """
    ).rstrip()
    return template + llm_block + "\n"


def _write_template_file(*, output: Path, content: str, force: bool) -> None:
    if output.exists() and not force:
        raise typer.BadParameter(
            f"{output} already exists. Pass --force to overwrite it.",
            param_hint="--output",
        )
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(content, encoding="utf-8")


def _print_agent_run_summary(store: LocalFindingStore) -> list[str]:
    lines: list[str] = []
    agent_runs = store.list_agent_runs()
    if not agent_runs:
        return lines
    lines.append("Agent runs:")
    for record in sorted(agent_runs, key=lambda item: item.agent_name):
        noun = "finding" if record.findings_count == 1 else "findings"
        lines.append(
            f"- {record.agent_name}: {record.findings_count} {noun} "
            f"({record.updated_at.strftime('%Y-%m-%d %H:%M UTC')})"
        )
    return lines


def _run_agent_with_ingestion(
    *,
    agent_name: str,
    config: Path,
    use_llm: bool | None,
) -> tuple[IngestionSummary, IngestionService, tuple[Finding, ...]]:
    """Load config, ingest the graph, and run one named agent."""

    loaded_config = load_config(config)
    ingestion = IngestionService()
    summary = ingestion.ingest(config)
    findings = run_named_agent(
        agent_name,
        graph_store=ingestion.graph_store,
        config=loaded_config,
        use_llm=use_llm,
    )
    return summary, ingestion, findings


@app.command("init")
def init_command(
    output: Annotated[
        Path,
        typer.Option(
            "--output",
            help="Where to write the starter config.",
        ),
    ] = Path("strata.yml"),
    force: Annotated[
        bool,
        typer.Option(
            "--force",
            help="Overwrite the target file if it already exists.",
        ),
    ] = False,
    with_llm_local: Annotated[
        bool,
        typer.Option(
            "--with-llm-local",
            help="Include a starter Ollama/OpenAI-compatible local LLM block.",
        ),
    ] = False,
) -> None:
    """Initialize a Strata project with a starter config."""

    content = _build_template_yaml(
        with_llm_local=with_llm_local,
        llm_model="gemma4:latest",
        llm_base_url="http://localhost:11434/v1",
    )
    _write_template_file(output=output, content=content, force=force)
    _render_placeholder(f"Created {output} with a starter Strata configuration.")


@app.command("help")
def help_command() -> None:
    """Print a plain-text quickstart that is easy to read in cmd.exe."""

    lines = [
        "Strata quickstart",
        "",
        "1. Create a starter config:",
        "   strata init",
        "   strata init --with-llm-local",
        "",
        "2. Validate it:",
        "   strata config validate --config strata.yml",
        "",
        "3. Ingest a repository:",
        "   strata ingest --config strata.yml",
        "",
        "4. Run agents:",
        "   strata run debt --config strata.yml",
        "   strata run security --config strata.yml --no-llm",
        "   strata run all --config strata.yml",
        "",
        "5. Inspect results:",
        "   strata findings list --store-path .strata/findings.json",
        "   strata ui --config strata.yml --findings-store-path .strata/findings.json",
        "",
        "Documentation:",
        "   README.md",
        "   docs/cli.md",
        "   docs/config.md",
    ]
    typer.echo("\n".join(lines))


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
        summary, ingestion, findings = _run_agent_with_ingestion(
            agent_name=agent_name,
            config=config,
            use_llm=use_llm,
        )
    except (ConfigError, ValueError, RuntimeError) as exc:
        raise typer.BadParameter(str(exc), param_hint="--config") from exc

    ingestion.graph_store.apply_mutations(FindingProjector().project(list(findings)))
    LocalFindingStore(store_path).save_agent_findings(agent_name, findings)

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


@app.command("run-all-agents")
def run_all_agents_command(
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
            help="Path to the communal findings store.",
        ),
    ] = DEFAULT_FINDINGS_STORE_PATH,
    use_llm: Annotated[
        bool | None,
        typer.Option(
            "--llm/--no-llm",
            help="Override hybrid-agent LLM usage for every agent in this run.",
        ),
    ] = None,
) -> None:
    """Run every registered agent and merge their findings into one communal store."""

    agent_names = supported_agent_names()
    try:
        loaded_config = load_config(config)
        ingestion = IngestionService()
        summary = ingestion.ingest(config)
        store = LocalFindingStore(store_path)
        findings_by_agent: list[tuple[str, tuple[Finding, ...]]] = []
        for agent_name in agent_names:
            findings = run_named_agent(
                agent_name,
                graph_store=ingestion.graph_store,
                config=loaded_config,
                use_llm=use_llm,
            )
            findings_by_agent.append((agent_name, findings))
            store.save_agent_findings(agent_name, findings)
    except (ConfigError, ValueError, RuntimeError) as exc:
        raise typer.BadParameter(str(exc), param_hint="--config") from exc

    lines = [
        f"Config: {summary.config_path}",
        f"Agents run: {', '.join(agent_names)}",
        f"Findings store: {store_path}",
    ]
    total_findings = 0
    for agent_name, findings in findings_by_agent:
        total_findings += len(findings)
        lines.append(f"- {agent_name}: {len(findings)} findings")
    lines.append(f"Total findings emitted: {total_findings}")
    typer.echo("\n".join(lines))


@run_app.command("debt")
def run_debt_alias_command(
    config: Annotated[
        Path,
        typer.Option("--config", help="Path to the Strata configuration file."),
    ] = Path("strata.yml"),
    store_path: Annotated[
        Path,
        typer.Option("--store-path", help="Path to the communal findings store."),
    ] = DEFAULT_FINDINGS_STORE_PATH,
    use_llm: Annotated[
        bool | None,
        typer.Option("--llm/--no-llm", help="Override LLM use for this run."),
    ] = None,
) -> None:
    """Run the debt agent."""

    run_agent_command("debt", config=config, store_path=store_path, use_llm=use_llm)


@run_app.command("security")
def run_security_alias_command(
    config: Annotated[
        Path,
        typer.Option("--config", help="Path to the Strata configuration file."),
    ] = Path("strata.yml"),
    store_path: Annotated[
        Path,
        typer.Option("--store-path", help="Path to the communal findings store."),
    ] = DEFAULT_FINDINGS_STORE_PATH,
    use_llm: Annotated[
        bool | None,
        typer.Option("--llm/--no-llm", help="Override LLM use for this run."),
    ] = None,
) -> None:
    """Run the security agent."""

    run_agent_command("security", config=config, store_path=store_path, use_llm=use_llm)


@run_app.command("all")
def run_all_alias_command(
    config: Annotated[
        Path,
        typer.Option("--config", help="Path to the Strata configuration file."),
    ] = Path("strata.yml"),
    store_path: Annotated[
        Path,
        typer.Option("--store-path", help="Path to the communal findings store."),
    ] = DEFAULT_FINDINGS_STORE_PATH,
    use_llm: Annotated[
        bool | None,
        typer.Option("--llm/--no-llm", help="Override LLM use for every agent."),
    ] = None,
) -> None:
    """Run all registered agents."""

    run_all_agents_command(config=config, store_path=store_path, use_llm=use_llm)


@config_app.command("template")
def config_template_command(
    output: Annotated[
        Path | None,
        typer.Option(
            "--output",
            help="Write the template to a file instead of stdout.",
        ),
    ] = None,
    force: Annotated[
        bool,
        typer.Option("--force", help="Overwrite the target file if it already exists."),
    ] = False,
    with_llm_local: Annotated[
        bool,
        typer.Option(
            "--with-llm-local",
            help="Include a starter Ollama/OpenAI-compatible local LLM block.",
        ),
    ] = False,
    llm_model: Annotated[
        str,
        typer.Option("--llm-model", help="Model name to place in the starter local LLM block."),
    ] = "gemma4:latest",
    llm_base_url: Annotated[
        str,
        typer.Option("--llm-base-url", help="Base URL to place in the starter local LLM block."),
    ] = "http://localhost:11434/v1",
) -> None:
    """Print or write a starter config template."""

    content = _build_template_yaml(
        with_llm_local=with_llm_local,
        llm_model=llm_model,
        llm_base_url=llm_base_url,
    )
    if output is None:
        typer.echo(content, nl=False)
        return
    _write_template_file(output=output, content=content, force=force)
    typer.echo(f"Wrote config template to {output}")


@config_app.command("validate")
def config_validate_command(
    config: Annotated[
        Path,
        typer.Option("--config", help="Path to the Strata configuration file."),
    ] = Path("strata.yml"),
) -> None:
    """Validate a config file and print a concise summary."""

    try:
        loaded = load_config(config)
    except ConfigError as exc:
        raise typer.BadParameter(str(exc), param_hint="--config") from exc

    lines = [
        f"Valid config: {loaded.config_path}",
        f"System: {loaded.system.name}",
        f"Repositories: {len(loaded.repositories)}",
        f"Services: {len(loaded.services)}",
        f"Teams: {len(loaded.teams)}",
        f"Capabilities: {len(loaded.capabilities)}",
        f"Incidents sources: {len(loaded.incidents)}",
        "Agents:",
        f"- debt: enabled={loaded.agents.debt.enabled}",
        f"- security: enabled={loaded.agents.security.enabled}",
        (
            "LLM: disabled"
            if not loaded.llm.enabled
            else f"LLM: enabled provider={loaded.llm.provider} model={loaded.llm.model}"
        ),
        f"Graph store: {loaded.graph_store.adapter}",
    ]
    typer.echo("\n".join(lines))


@app.command("ui")
def ui_command(
    config: Annotated[
        Path,
        typer.Option("--config", help="Path to the Strata configuration file to preload."),
    ] = Path("strata.yml"),
    findings_store_path: Annotated[
        Path,
        typer.Option(
            "--findings-store-path",
            help="Path to the findings JSON file the UI should read.",
        ),
    ] = DEFAULT_FINDINGS_STORE_PATH,
    host: Annotated[
        str,
        typer.Option("--host", help="Host interface to bind."),
    ] = "127.0.0.1",
    port: Annotated[
        int,
        typer.Option("--port", help="Port to bind."),
    ] = 8765,
) -> None:
    """Start the preloaded API/UI server."""

    ui_serve_main(
        [
            "--config",
            str(config),
            "--findings-store-path",
            str(findings_store_path),
            "--host",
            host,
            "--port",
            str(port),
        ]
    )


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

    store = LocalFindingStore(store_path)
    findings = store.list_findings()
    lines = _print_agent_run_summary(store)
    if not findings:
        if lines:
            lines.append(f"No findings found in {store_path}.")
            typer.echo("\n".join(lines))
            return
        typer.echo(f"No findings found in {store_path}.")
        return

    lines.extend(
        [
            f"{finding.finding_id} | {finding.severity.value} | "
            f"{finding.agent_name} | {finding.title}"
            for finding in findings
        ]
    )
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


if __name__ == "__main__":
    main()
