from dataclasses import dataclass
from enum import StrEnum
from typing import TypeAlias

from strata.core.findings import Finding
from strata.graph.ingestion import IngestionSummary

RunId: TypeAlias = str


class RunStatus(StrEnum):
    COMPLETED = "completed"
    SKIPPED = "skipped"
    FAILED = "failed"
    INCOMPLETE = "incomplete"
    # Findings are valid, but a requested LLM phase failed.
    DEGRADED = "degraded"


@dataclass(frozen=True, slots=True)
class AgentRunResult:
    agent_name: str
    status: RunStatus
    findings: tuple[Finding, ...] = ()
    diagnostics: tuple[object, ...] = ()
    reason: str | None = None

@dataclass(frozen=True, slots=True)
class ExecutionSummary:
    run_id: RunId
    ingestion: IngestionSummary
    agent_results: tuple[AgentRunResult, ...]
    diagnostics: tuple[object, ...] = ()
