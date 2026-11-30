"""Finding, evidence, and recommendation models for Strata agents."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import PurePosixPath
from typing import Any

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

    @property
    def rank(self) -> int:
        """Return the ordering position, from least to most severe."""

        return list(Severity).index(self)


@dataclass(frozen=True, slots=True)
class EvidenceItem:
    """A structured piece of evidence behind a finding."""

    evidence_type: str
    label: str
    value: str
    source_node_id: str | None = None
    source_data: str | None = None
    explanation: str | None = None

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "evidence_type",
            require_non_empty_text(self.evidence_type, field_name="evidence_type"),
        )
        object.__setattr__(self, "label", require_non_empty_text(self.label, field_name="label"))
        object.__setattr__(self, "value", require_non_empty_text(self.value, field_name="value"))
        if self.source_node_id is not None:
            object.__setattr__(
                self,
                "source_node_id",
                require_non_empty_text(self.source_node_id, field_name="source_node_id"),
            )
        if self.source_data is not None:
            object.__setattr__(
                self,
                "source_data",
                require_non_empty_text(self.source_data, field_name="source_data"),
            )
        if self.explanation is not None:
            object.__setattr__(
                self,
                "explanation",
                require_non_empty_text(self.explanation, field_name="explanation"),
            )
        if self.source_node_id is None and self.source_data is None:
            raise ValueError("Evidence items must include source_node_id or source_data.")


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
class FindingLocation:
    """A repository-relative source path and optional line."""

    path: str
    line: int | None = None

    def __post_init__(self) -> None:
        path = PurePosixPath(self.path)
        if path.is_absolute() or not path.parts or ".." in path.parts:
            raise ValueError("Finding location must be a repository-relative file path.")
        if self.line is not None and (type(self.line) is not int or self.line < 1):
            raise ValueError("Finding location line must be a positive integer.")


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
    recommendations: tuple[Recommendation, ...]
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    rule_id: str = ""
    locations: tuple[FindingLocation, ...] = ()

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
        object.__setattr__(
            self,
            "recommendations",
            require_non_empty_collection(self.recommendations, field_name="recommendations"),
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
        recommendations: tuple[Recommendation, ...],
        created_at: datetime | None = None,
        rule_id: str | None = None,
        identity_parts: tuple[str, ...] = (),
        locations: tuple[FindingLocation, ...] = (),
    ) -> Finding:
        """Create a finding whose ID survives changes to its measured values.

        The ID covers the agent, rule, affected nodes, and ``identity_parts`` (for
        example the enclosing symbol). Severity, prose, and evidence are excluded so
        triage decisions stay attached as measurements move. Without a ``rule_id`` the
        title identifies the rule, so titles must then not contain measured values.
        """

        normalized_agent_name = require_non_empty_text(agent_name, field_name="agent_name")
        stable_parts = (
            normalized_agent_name,
            rule_id or title,
            *sorted(node.node_id for node in affected_nodes),
            *(part or "-" for part in identity_parts),
        )
        return cls(
            finding_id=make_finding_id(normalized_agent_name, stable_parts),
            rule_id=rule_id or "",
            agent_name=normalized_agent_name,
            title=title,
            severity=severity,
            confidence=confidence,
            affected_nodes=affected_nodes,
            summary=summary,
            evidence=evidence,
            recommendations=recommendations,
            created_at=created_at or datetime.now(UTC),
            locations=locations,
        )

    def to_dict(self) -> dict[str, Any]:
        """Serialize the finding into a JSON-friendly dictionary."""

        return {
            "finding_id": self.finding_id,
            "agent_name": self.agent_name,
            "rule_id": self.rule_id,
            "title": self.title,
            "severity": self.severity.value,
            "confidence": self.confidence,
            "affected_nodes": [
                {
                    "node_id": node.node_id,
                    "node_type": node.node_type,
                    "labels": list(node.labels),
                }
                for node in self.affected_nodes
            ],
            "summary": self.summary,
            "evidence": [
                {
                    "evidence_type": item.evidence_type,
                    "label": item.label,
                    "value": item.value,
                    "source_node_id": item.source_node_id,
                    "source_data": item.source_data,
                    "explanation": item.explanation,
                }
                for item in self.evidence
            ],
            "recommendations": [
                {
                    "summary": recommendation.summary,
                    "action": recommendation.action,
                    "priority": recommendation.priority,
                }
                for recommendation in self.recommendations
            ],
            "created_at": self.created_at.isoformat(),
            "locations": [{"path": item.path, "line": item.line} for item in self.locations],
        }

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> Finding:
        """Rehydrate a finding from serialized data."""

        return cls(
            finding_id=str(payload["finding_id"]),
            agent_name=str(payload["agent_name"]),
            title=str(payload["title"]),
            severity=Severity(str(payload["severity"])),
            confidence=float(payload["confidence"]),
            affected_nodes=tuple(
                GraphNodeReference(
                    node_id=str(node_payload["node_id"]),
                    node_type=str(node_payload["node_type"]),
                    labels=tuple(str(label) for label in node_payload.get("labels", ())),
                )
                for node_payload in payload["affected_nodes"]
            ),
            summary=str(payload["summary"]),
            evidence=tuple(
                EvidenceItem(
                    evidence_type=str(item["evidence_type"]),
                    label=str(item["label"]),
                    value=str(item["value"]),
                    source_node_id=(
                        None
                        if item.get("source_node_id") is None
                        else str(item["source_node_id"])
                    ),
                    source_data=(
                        None if item.get("source_data") is None else str(item["source_data"])
                    ),
                    explanation=(
                        None if item.get("explanation") is None else str(item["explanation"])
                    ),
                )
                for item in payload["evidence"]
            ),
            recommendations=tuple(
                Recommendation(
                    summary=str(recommendation["summary"]),
                    action=str(recommendation["action"]),
                    priority=str(recommendation["priority"]),
                )
                for recommendation in payload["recommendations"]
            ),
            created_at=datetime.fromisoformat(str(payload["created_at"])),
            rule_id=str(payload.get("rule_id", "")),
            locations=tuple(
                FindingLocation(item["path"], item.get("line"))
                for item in payload.get("locations", ())
            ),
        )
