from collections.abc import Callable, Sequence
from pathlib import Path
from uuid import uuid4

from strata.agents.runtime import (
    AgentOutcome,
    run_agent_with_diagnostics,
    supported_agent_names,
)
from strata.application.models import AgentRunResult, ExecutionSummary, RunStatus
from strata.config import ConfigError, load_config
from strata.config.models import StrataConfig
from strata.core.findings import Finding
from strata.core.graph import SnapshotScope
from strata.diagnostics.models import Diagnostic, DiagnosticSeverity
from strata.diagnostics.sinks import CollectingDiagnosticSink, DiagnosticSink
from strata.diagnostics.timing import RunEventTimer
from strata.extractors import Extractor
from strata.graph.ingestion import IngestionService, IngestionSummary
from strata.graph.projectors import FindingProjector
from strata.graph.store import GraphStore
from strata.persistence.local_store import LocalFindingStore


class StrataRuntime:
    def __init__(
        self,
        *,
        graph_store: GraphStore | None = None,
        extractors: Sequence[Extractor] | None = None,
        findings_store_factory: Callable[[Path], LocalFindingStore] = LocalFindingStore,
        agent_names_provider: Callable[[], tuple[str, ...]] = supported_agent_names,
        agent_runner: Callable[
            ..., AgentOutcome | tuple[Finding, ...]
        ] = run_agent_with_diagnostics,
        run_id_factory: Callable[[], str] = lambda: uuid4().hex,
        diagnostic_sink: DiagnosticSink | None = None,
    ) -> None:
        self._explicit_graph_store = graph_store
        self._graph_store = graph_store
        self._extractors = extractors
        self._findings_store_factory = findings_store_factory
        self._agent_names_provider = agent_names_provider
        self._agent_runner = agent_runner
        self._run_id_factory = run_id_factory
        self._diagnostic_sink = diagnostic_sink

    @property
    def graph_store(self) -> GraphStore | None:
        return self._graph_store

    def ingest(
        self, config_path: Path, *, full: bool = False, explain_plan: bool = False
    ) -> IngestionSummary:
        ingestion = IngestionService(
            extractors=self._extractors,
            graph_store=self._explicit_graph_store,
        )
        summary = ingestion.ingest(config_path, full=full, explain_plan=explain_plan)
        self._graph_store = ingestion.graph_store
        return summary

    def run_agent(
        self,
        agent_name: str,
        *,
        config_path: Path,
        findings_store_path: Path,
        use_llm: bool | None = None,
        force_disabled: bool = False,
    ) -> AgentRunResult:
        agent_names = self._agent_names_provider()
        if agent_name not in agent_names:
            supported = ", ".join(agent_names)
            raise ValueError(
                f"Unsupported agent: {agent_name}. Supported agents: {supported}."
            )
        store = self._findings_store_factory(findings_store_path)
        config = _load_scan_config(config_path, store, (agent_name,))

        agent_config = getattr(config.agents, agent_name)
        if not agent_config.enabled and not force_disabled:
            return AgentRunResult(
                agent_name=agent_name,
                status=RunStatus.SKIPPED,
                reason="Agent is disabled in configuration.",
            )

        ingestion = self._ingest_for_agents(config_path, store, (agent_name,))
        if not ingestion.complete:
            return _incomplete_result(agent_name, ingestion)

        graph_store = self._graph_store
        if graph_store is None:
            raise RuntimeError("Graph store is unavailable after ingestion.")

        run_id = self._run_id_factory()
        sink = self._diagnostic_sink or CollectingDiagnosticSink()
        with RunEventTimer(run_id=run_id, component=f"agent.{agent_name}", sink=sink) as timer:
            outcome = _as_outcome(
                self._agent_runner(
                    agent_name,
                    graph_store=graph_store,
                    config=config,
                    use_llm=use_llm,
                )
            )
            timer.increment("findings", len(outcome.findings))

        _project_findings(graph_store, agent_name, run_id, outcome.findings)
        store.save_agent_findings(agent_name, outcome.findings)

        return AgentRunResult(
            agent_name=agent_name,
            status=_status(outcome),
            findings=outcome.findings,
            diagnostics=(
                _diagnostics_from_ingestion(ingestion) + outcome.diagnostics + _sink_events(sink)
            ),
        )

    def run_enabled_agents(
        self,
        *,
        config_path: Path,
        findings_store_path: Path,
        use_llm: bool | None = None,
    ) -> ExecutionSummary:
        store = self._findings_store_factory(findings_store_path)
        agent_names = self._agent_names_provider()
        config = _load_scan_config(config_path, store)
        run_id = self._run_id_factory()
        sink = self._diagnostic_sink or CollectingDiagnosticSink()
        enabled = tuple(name for name in agent_names if getattr(config.agents, name).enabled)
        ingestion = self._ingest_for_agents(config_path, store, enabled)

        graph_store = self._graph_store
        if graph_store is None:
            raise RuntimeError("Graph store is unavailable after ingestion.")

        results: list[AgentRunResult] = []

        for agent_name in agent_names:
            if agent_name not in enabled:
                results.append(
                    AgentRunResult(
                        agent_name=agent_name,
                        status=RunStatus.SKIPPED,
                        reason="Agent is disabled in configuration.",
                    )
                )
                continue
            if not ingestion.complete:
                results.append(_incomplete_result(agent_name))
                continue

            try:
                with RunEventTimer(
                    run_id=run_id,
                    component=f"agent.{agent_name}",
                    sink=sink,
                ) as timer:
                    outcome = _as_outcome(
                        self._agent_runner(
                            agent_name,
                            graph_store=graph_store,
                            config=config,
                            use_llm=use_llm,
                        )
                    )
                    timer.increment("findings", len(outcome.findings))

                _project_findings(graph_store, agent_name, run_id, outcome.findings)
                store.save_agent_findings(agent_name, outcome.findings)
            except Exception as exc:
                results.append(
                    AgentRunResult(
                        agent_name=agent_name,
                        status=RunStatus.FAILED,
                        reason=str(exc),
                    )
                )
                continue

            results.append(
                AgentRunResult(
                    agent_name=agent_name,
                    status=_status(outcome),
                    findings=outcome.findings,
                    diagnostics=outcome.diagnostics,
                )
            )

        return ExecutionSummary(
            run_id=run_id,
            ingestion=ingestion,
            agent_results=tuple(results),
            diagnostics=_diagnostics_from_ingestion(ingestion) + _sink_events(sink),
        )

    def _ingest_for_agents(
        self, config_path: Path, store: LocalFindingStore, agent_names: tuple[str, ...]
    ) -> IngestionSummary:
        try:
            ingestion = self.ingest(config_path)
        except (OSError, ValueError, RuntimeError, ConfigError):
            if agent_names:
                store.mark_incomplete(agent_names)
            raise
        if not ingestion.complete and agent_names:
            store.mark_incomplete(agent_names)
        return ingestion


def _incomplete_result(
    agent_name: str, ingestion: IngestionSummary | None = None
) -> AgentRunResult:
    return AgentRunResult(
        agent_name=agent_name,
        status=RunStatus.INCOMPLETE,
        reason="Ingestion was incomplete. Previous findings were preserved.",
        diagnostics=_diagnostics_from_ingestion(ingestion) if ingestion is not None else (),
    )


def _load_scan_config(
    config_path: Path, store: LocalFindingStore, agent_names: tuple[str, ...] | None = None
) -> StrataConfig:
    try:
        return load_config(config_path)
    except (ConfigError, OSError):
        if agent_names is None:
            agent_names = tuple(sorted(
                {record.agent_name for record in store.list_agent_runs()}
                | {finding.agent_name for finding in store.list_findings()}
            ))
        if agent_names:
            store.mark_incomplete(agent_names)
        raise


def _as_outcome(result: AgentOutcome | tuple[Finding, ...]) -> AgentOutcome:
    return result if isinstance(result, AgentOutcome) else AgentOutcome(findings=result)


def _status(outcome: AgentOutcome) -> RunStatus:
    return RunStatus.DEGRADED if outcome.degraded else RunStatus.COMPLETED


def _project_findings(
    graph_store: GraphStore,
    agent_name: str,
    run_id: str,
    findings: tuple[Finding, ...],
) -> None:
    # Stable finding IDs would otherwise accumulate evidence from earlier runs.
    graph_store.replace_snapshot(
        SnapshotScope(f"findings:{agent_name}", run_id),
        FindingProjector().project(list(findings)),
    )


def _diagnostics_from_ingestion(summary: IngestionSummary) -> tuple[Diagnostic, ...]:
    """Expose typed extractor diagnostics without coupling runtime to extractors."""

    diagnostics: list[Diagnostic] = []
    for warning in summary.warnings:
        diagnostics.append(
            Diagnostic(
                code="runtime.ingestion.warning",
                severity=DiagnosticSeverity.WARNING,
                component="runtime",
                message=warning,
            )
        )
    return tuple(diagnostics)


def _sink_events(sink: DiagnosticSink) -> tuple[object, ...]:
    """Read collected events when the caller supplied an inspectable sink."""

    events = getattr(sink, "events", ())
    return tuple(events) if isinstance(events, list) else ()
