from collections.abc import Callable, Sequence
from pathlib import Path
from uuid import uuid4

from strata.agents.runtime import run_named_agent, supported_agent_names
from strata.application.models import AgentRunResult, ExecutionSummary, RunStatus
from strata.config import load_config
from strata.core.findings import Finding
from strata.extractors import Extractor
from strata.graph.findings import LocalFindingStore
from strata.graph.ingestion import IngestionService, IngestionSummary
from strata.graph.projectors import FindingProjector
from strata.graph.store import GraphStore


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
    ) -> None:
        self._explicit_graph_store = graph_store
        self._graph_store = graph_store
        self._extractors = extractors
        self._findings_store_factory = findings_store_factory
        self._agent_names_provider = agent_names_provider
        self._agent_runner = agent_runner
        self._run_id_factory = run_id_factory

    @property
    def graph_store(self) -> GraphStore | None:
        return self._graph_store

    def ingest(self, config_path: Path) -> IngestionSummary:
        ingestion = IngestionService(
            extractors=self._extractors,
            graph_store=self._explicit_graph_store,
        )
        summary = ingestion.ingest(config_path)
        self._graph_store = ingestion.graph_store
        return summary

    def run_agent(
        self,
        agent_name: str,
        *,
        config_path: Path,
        findings_store_path: Path,
        use_llm: bool | None = None,
    ) -> AgentRunResult:
        config = load_config(config_path)

        if agent_name not in self._agent_names_provider():
            supported = ", ".join(self._agent_names_provider())
            raise ValueError(
                f"Unsupported agent: {agent_name}. Supported agents: {supported}."
            )

        agent_config = getattr(config.agents, agent_name)
        if not agent_config.enabled:
            return AgentRunResult(
                agent_name=agent_name,
                status=RunStatus.SKIPPED,
                reason="Agent is disabled in configuration.",
            )

        self.ingest(config_path)

        graph_store = self._graph_store
        if graph_store is None:
            raise RuntimeError("Graph store is unavailable after ingestion.")

        findings = self._agent_runner(
            agent_name,
            graph_store=graph_store,
            config=config,
            use_llm=use_llm,
        )

        graph_store.apply_mutations(FindingProjector().project(list(findings)))

        self._findings_store_factory(findings_store_path).save_agent_findings(
            agent_name,
            findings,
        )

        return AgentRunResult(
            agent_name=agent_name,
            status=RunStatus.COMPLETED,
            findings=findings,
        )

    def run_enabled_agents(
        self,
        *,
        config_path: Path,
        findings_store_path: Path,
        use_llm: bool | None = None,
    ) -> ExecutionSummary:
        config = load_config(config_path)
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
                findings = self._agent_runner(
                    agent_name,
                    graph_store=graph_store,
                    config=config,
                    use_llm=use_llm,
                )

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
            run_id=self._run_id_factory(),
            ingestion=ingestion,
            agent_results=tuple(results),
        )