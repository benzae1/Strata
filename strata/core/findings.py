"""Finding, evidence, and recommendation models for Strata agents."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum

from strata.core._validation import (
    require_non_empty_collection,
    require_non_empty_text,
    require_probability,
)
from strata.core.ids import finding_id as make_finding_id
from strata.core.references import GraphNodeReference


class Severity(StrEnum):
    """Supported finding severities."""

    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    CRITICAL = "critical"


@dataclass(frozen=True, slots=True)
class EvidenceItem:
    """A structured piece of evidence behind a finding."""

    evidence_type: str
    label: str
    value: str
    source_node_id: str
    explanation: str | None = None

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "evidence_type",
            require_non_empty_text(self.evidence_type, field_name="evidence_type"),
        )
        object.__setattr__(self, "label", require_non_empty_text(self.label, field_name="label"))
        object.__setattr__(self, "value", require_non_empty_text(self.value, field_name="value"))
        object.__setattr__(
            self,
            "source_node_id",
            require_non_empty_text(self.source_node_id, field_name="source_node_id"),
        )
        if self.explanation is not None:
            object.__setattr__(
                self,
                "explanation",
                require_non_empty_text(self.explanation, field_name="explanation"),
            )


@dataclass(frozen=True, slots=True)
class Recommendation:
    """A structured remediation recommendation for a finding."""

    summary: str
    action: str
    priority: str

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "summary",
            require_non_empty_text(self.summary, field_name="summary"),
        )
        object.__setattr__(
            self,
            "action",
            require_non_empty_text(self.action, field_name="action"),
        )
        object.__setattr__(
            self,
            "priority",
            require_non_empty_text(self.priority, field_name="priority"),
        )


@dataclass(frozen=True, slots=True)
class FindingReference:
    """A stable reference to a finding."""

    finding_id: str

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "finding_id",
            require_non_empty_text(self.finding_id, field_name="finding_id"),
        )


@dataclass(frozen=True, slots=True)
class Finding:
    """A structured, explainable agent finding."""

    finding_id: str
    agent_name: str
    title: str
    severity: Severity
    confidence: float
    affected_nodes: tuple[GraphNodeReference, ...]
    summary: str
    evidence: tuple[EvidenceItem, ...]
    recommendation: Recommendation
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "finding_id",
            require_non_empty_text(self.finding_id, field_name="finding_id"),
        )
        object.__setattr__(
            self,
            "agent_name",
            require_non_empty_text(self.agent_name, field_name="agent_name"),
        )
        object.__setattr__(
            self,
            "title",
            require_non_empty_text(self.title, field_name="title"),
        )
        object.__setattr__(
            self,
            "summary",
            require_non_empty_text(self.summary, field_name="summary"),
        )
        object.__setattr__(
            self,
            "confidence",
            require_probability(self.confidence, field_name="confidence"),
        )
        object.__setattr__(
            self,
            "affected_nodes",
            require_non_empty_collection(self.affected_nodes, field_name="affected_nodes"),
        )
        object.__setattr__(
            self,
            "evidence",
            require_non_empty_collection(self.evidence, field_name="evidence"),
        )

    @classmethod
    def create(
        cls,
        *,
        agent_name: str,
        title: str,
        severity: Severity,
        confidence: float,
        affected_nodes: tuple[GraphNodeReference, ...],
        summary: str,
        evidence: tuple[EvidenceItem, ...],
        recommendation: Recommendation,
    ) -> Finding:
        """Create a finding with a deterministic ID derived from its stable inputs."""

        normalized_agent_name = require_non_empty_text(agent_name, field_name="agent_name")
        stable_parts = (
            normalized_agent_name,
            title,
            severity.value,
            summary,
            *(node.node_id for node in affected_nodes),
            *(item.evidence_type for item in evidence),
            *(item.value for item in evidence),
            recommendation.summary,
            recommendation.action,
            recommendation.priority,
        )
        return cls(
            finding_id=make_finding_id(normalized_agent_name, stable_parts),
            agent_name=normalized_agent_name,
            title=title,
            severity=severity,
            confidence=confidence,
            affected_nodes=affected_nodes,
            summary=summary,
            evidence=evidence,
            recommendation=recommendation,
        )
