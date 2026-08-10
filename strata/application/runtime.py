from collections.abc import Callable, Sequence
from pathlib import Path
from uuid import uuid4

from strata.agents.runtime import run_named_agent, supported_agent_names
from strata.application.models import AgentRunResult, ExecutionSummary, RunStatus
from strata.config import load_config
from strata.core.findings import Finding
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
        agent_runner: Callable[..., tuple[Finding, ...]] = run_named_agent,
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

    def ingest(self, config_path: Path, *, full: bool = False, explain_plan: bool = False) -> IngestionSummary:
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
        config = load_config(config_path)

        if agent_name not in self._agent_names_provider():
            supported = ", ".join(self._agent_names_provider())
            raise ValueError(
                f"Unsupported agent: {agent_name}. Supported agents: {supported}."
            )

        agent_config = getattr(config.agents, agent_name)
        if not agent_config.enabled and not force_disabled:
            return AgentRunResult(
                agent_name=agent_name,
                status=RunStatus.SKIPPED,
                reason="Agent is disabled in configuration.",
            )

        ingestion = self.ingest(config_path)

        graph_store = self._graph_store
        if graph_store is None:
            raise RuntimeError("Graph store is unavailable after ingestion.")

        run_id = self._run_id_factory()
        sink = self._diagnostic_sink or CollectingDiagnosticSink()
        with RunEventTimer(run_id=run_id, component=f"agent.{agent_name}", sink=sink) as timer:
            findings = self._agent_runner(
                agent_name,
                graph_store=graph_store,
                config=config,
                use_llm=use_llm,
            )
            timer.increment("findings", len(findings))

        graph_store.apply_mutations(FindingProjector().project(list(findings)))

        self._findings_store_factory(findings_store_path).save_agent_findings(
            agent_name,
            findings,
        )

        return AgentRunResult(
            agent_name=agent_name,
            status=RunStatus.COMPLETED,
            findings=findings,
            diagnostics=_diagnostics_from_ingestion(ingestion) + _sink_events(sink),
        )

    def run_enabled_agents(
        self,
        *,
        config_path: Path,
        findings_store_path: Path,
        use_llm: bool | None = None,
    ) -> ExecutionSummary:
        config = load_config(config_path)
        run_id = self._run_id_factory()
        sink = self._diagnostic_sink or CollectingDiagnosticSink()
        ingestion = self.ingest(config_path)

        graph_store = self._graph_store
        if graph_store is None:
            raise RuntimeError("Graph store is unavailable after ingestion.")

        store = self._findings_store_factory(findings_store_path)
        results: list[AgentRunResult] = []

        for agent_name in self._agent_names_provider():
            agent_config = getattr(config.agents, agent_name)

            if not agent_config.enabled:
                results.append(
                    AgentRunResult(
                        agent_name=agent_name,
                        status=RunStatus.SKIPPED,
                        reason="Agent is disabled in configuration.",
                    )
                )
                continue

            try:
                with RunEventTimer(
                    run_id=run_id,
                    component=f"agent.{agent_name}",
                    sink=sink,
                ) as timer:
                    findings = self._agent_runner(
                        agent_name,
                        graph_store=graph_store,
                        config=config,
                        use_llm=use_llm,
                    )
                    timer.increment("findings", len(findings))

                graph_store.apply_mutations(FindingProjector().project(list(findings)))
                store.save_agent_findings(agent_name, findings)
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
                    status=RunStatus.COMPLETED,
                    findings=findings,
                )
            )

        return ExecutionSummary(
            run_id=run_id,
            ingestion=ingestion,
            agent_results=tuple(results),
            diagnostics=_diagnostics_from_ingestion(ingestion) + _sink_events(sink),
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
