from pathlib import Path
from typing import Protocol

from strata.application.models import AgentRunResult, ExecutionSummary
from strata.graph.ingestion import IngestionSummary


class Runtime(Protocol):
    def ingest(self, config_path: Path) -> IngestionSummary: ...

    def run_agent(
        self,
        agent_name: str,
        *,
        config_path: Path,
        findings_store_path: Path,
        use_llm: bool | None = None,
    ) -> AgentRunResult: ...

    def run_enabled_agents(
        self,
        *,
        config_path: Path,
        findings_store_path: Path,
        use_llm: bool | None = None,
    ) -> ExecutionSummary: ...