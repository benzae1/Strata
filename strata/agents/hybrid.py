"""Shared infrastructure for deterministic agents with optional LLM phases."""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Final

from strata.config.models import AgentLLMConfig, StrataConfig
from strata.core._validation import require_non_empty_text, require_probability
from strata.core.findings import EvidenceItem, Finding
from strata.core.ids import finding_id as make_finding_id
from strata.diagnostics.models import Diagnostic, DiagnosticSeverity
from strata.graph.store import GraphStore
from strata.llm.client import LLMClient

_PROVENANCE_KINDS: Final[frozenset[str]] = frozenset(
    {"deterministic", "llm-enriched", "llm-generated", "llm-verified"}
)


def provenance_evidence(kind: str, *, model: str, prompt_version: str) -> EvidenceItem:
    """Build a provenance evidence item for deterministic or LLM-assisted output."""

    normalized_kind = require_non_empty_text(kind, field_name="kind")
    if normalized_kind not in _PROVENANCE_KINDS:
        supported = ", ".join(sorted(_PROVENANCE_KINDS))
        raise ValueError(f"kind must be one of {supported}, got '{normalized_kind}'.")
    normalized_model = require_non_empty_text(model, field_name="model")
    normalized_prompt_version = require_non_empty_text(
        prompt_version,
        field_name="prompt_version",
    )
    return EvidenceItem(
        evidence_type="provenance",
        label="Finding provenance",
        value=normalized_kind,
        source_data=f"model={normalized_model};prompt_version={normalized_prompt_version}",
        explanation="Records whether the finding was deterministic or LLM-assisted.",
    )


def enforce_grounding(finding: Finding, allowed_node_ids: set[str] | frozenset[str]) -> bool:
    """Return whether a finding only cites nodes from the supplied grounded set."""

    for node in finding.affected_nodes:
        if node.node_id not in allowed_node_ids:
            return False
    for evidence_item in finding.evidence:
        if evidence_item.source_node_id is None:
            continue
        if evidence_item.source_node_id not in allowed_node_ids:
            return False
    return True


def cap_confidence(value: float, ceiling: float) -> float:
    """Clamp a probability-like value to an upper confidence ceiling."""

    normalized_value = require_probability(value, field_name="value")
    normalized_ceiling = require_probability(ceiling, field_name="ceiling")
    return min(normalized_value, normalized_ceiling)


def llm_finding_id(
    *,
    agent_name: str,
    graph_slice_signature: str,
    prompt_version: str,
) -> str:
    """Derive a stable finding ID from agent inputs instead of model output text."""

    normalized_signature = require_non_empty_text(
        graph_slice_signature,
        field_name="graph_slice_signature",
    )
    normalized_prompt_version = require_non_empty_text(
        prompt_version,
        field_name="prompt_version",
    )
    return make_finding_id(
        agent_name,
        (normalized_signature, normalized_prompt_version),
    )


class HybridAgent(ABC):
    """Base class for deterministic agents with optional LLM enrich/generate phases."""

    name: str

    def __init__(self, *, llm: LLMClient | None = None) -> None:
        self.llm = llm
        self._diagnostics: list[Diagnostic] = []

    @property
    def diagnostics(self) -> tuple[Diagnostic, ...]:
        """Return problems and audit notes from the most recent run."""

        return tuple(self._diagnostics)

    def report_llm_failure(self, phase: str, error: Exception) -> None:
        """Record that an LLM phase fell back to deterministic output."""

        self._diagnostics.append(
            Diagnostic(
                code="agent.llm_failed",
                severity=DiagnosticSeverity.ERROR,
                component=f"agent.{self.name}",
                message=f"LLM {phase} failed: {type(error).__name__}: {error}",
                remediation="Check the LLM configuration, or run with --no-llm.",
            )
        )

    @abstractmethod
    def analyze(
        self,
        *,
        graph_store: GraphStore,
        config: StrataConfig,
    ) -> tuple[Finding, ...]:
        """Run the deterministic analysis phase."""

    def enrich(
        self,
        findings: tuple[Finding, ...],
        *,
        llm: LLMClient,
        config: StrataConfig,
    ) -> tuple[Finding, ...]:
        """Optionally enrich deterministic findings."""

        return findings

    def generate(
        self,
        *,
        graph_store: GraphStore,
        deterministic: tuple[Finding, ...],
        llm: LLMClient,
        config: StrataConfig,
    ) -> tuple[Finding, ...]:
        """Optionally generate additional findings from bounded context."""

        return ()

    def run(
        self,
        *,
        graph_store: GraphStore,
        config: StrataConfig,
    ) -> tuple[Finding, ...]:
        """Run deterministic analysis, then optional LLM enrich/generate phases."""

        self._diagnostics.clear()
        deterministic = self.analyze(graph_store=graph_store, config=config)
        if self.llm is None or not self._agent_llm_config(config).enabled:
            return deterministic

        enriched = self.enrich(deterministic, llm=self.llm, config=config)
        generated = self.generate(
            graph_store=graph_store,
            deterministic=enriched,
            llm=self.llm,
            config=config,
        )
        return enriched + generated

    def _agent_llm_config(self, config: StrataConfig) -> AgentLLMConfig:
        agent_config = getattr(config.agents, self.name, None)
        if agent_config is None:
            return AgentLLMConfig(enabled=False)
        return getattr(agent_config, "llm", AgentLLMConfig(enabled=False))
