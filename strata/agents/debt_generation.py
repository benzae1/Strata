"""LLM generation helpers for cross-cutting debt findings."""

from __future__ import annotations

import json
from dataclasses import dataclass

from strata.agents.debt_context import _GraphDebtContext
from strata.agents.hybrid import (
    cap_confidence,
    enforce_grounding,
    llm_finding_id,
    provenance_evidence,
)
from strata.core.findings import EvidenceItem, Finding, Recommendation, Severity
from strata.core.references import GraphNodeReference
from strata.llm.client import JSONValue, LLMRequest


@dataclass(frozen=True, slots=True)
class _GeneratedEvidencePayload:
    evidence_type: str
    label: str
    value: str
    source_node_id: str
    explanation: str | None = None


@dataclass(frozen=True, slots=True)
class _GeneratedRecommendationPayload:
    summary: str
    action: str
    priority: str


@dataclass(frozen=True, slots=True)
class _GeneratedFindingPayload:
    title: str
    severity: Severity
    confidence: float
    affected_node_ids: tuple[str, ...]
    summary: str
    evidence: tuple[_GeneratedEvidencePayload, ...]
    recommendations: tuple[_GeneratedRecommendationPayload, ...]


@dataclass(frozen=True, slots=True)
class _GenerationSlice:
    file_findings: tuple[dict[str, object], ...]
    related_nodes: dict[str, dict[str, str]]
    allowed_node_ids: frozenset[str]


def _build_generation_slice(
    *,
    deterministic: tuple[Finding, ...],
    context: _GraphDebtContext,
    max_findings: int,
) -> _GenerationSlice:
    selected_findings = deterministic[: max(
        1, min(len(deterministic), max_findings))]
    allowed_node_ids: set[str] = set()
    file_findings: list[dict[str, object]] = []
    related_nodes: dict[str, dict[str, str]] = {}

    for finding in selected_findings:
        primary_node = finding.affected_nodes[0]
        allowed_node_ids.add(primary_node.node_id)
        file_findings.append(
            {
                "finding_id": finding.finding_id,
                "file_node_id": primary_node.node_id,
                "title": finding.title,
                "summary": finding.summary,
                "severity": finding.severity.value,
                "confidence": finding.confidence,
                "evidence": [
                    {
                        "type": item.evidence_type,
                        "label": item.label,
                        "value": item.value,
                        "source_node_id": item.source_node_id,
                    }
                    for item in finding.evidence
                    if item.evidence_type != "provenance"
                ],
            }
        )
        for neighbor_id in _collect_neighbor_node_ids(primary_node.node_id, context):
            allowed_node_ids.add(neighbor_id)

    for node_id in sorted(allowed_node_ids):
        node = context.get_node(node_id)
        if node is None:
            continue
        related_nodes[node_id] = {
            "node_type": node.node_type,
            "path": node.properties.get("path", ""),
            "name": node.properties.get("name", ""),
            "summary": node.properties.get("summary", ""),
        }

    return _GenerationSlice(
        file_findings=tuple(file_findings),
        related_nodes=related_nodes,
        allowed_node_ids=frozenset(allowed_node_ids),
    )


def _collect_neighbor_node_ids(node_id: str, context: _GraphDebtContext) -> set[str]:
    neighbor_ids = {node_id}
    incoming_edges = context.incoming(node_id)
    outgoing_edges = context.outgoing(node_id)

    for edge in incoming_edges:
        neighbor_ids.add(edge.source_id)
    for edge in outgoing_edges:
        neighbor_ids.add(edge.target_id)

    repository_ids = [
        edge.source_id
        for edge in incoming_edges
        if edge.edge_type == "CONTAINS"
        and (source := context.get_node(edge.source_id)) is not None
        and source.node_type == "Repository"
    ]
    for repository_id in repository_ids:
        for edge in context.outgoing(repository_id, edge_type="IMPLEMENTS"):
            neighbor_ids.add(edge.target_id)
            for service_edge in context.incoming(edge.target_id):
                neighbor_ids.add(service_edge.source_id)
            for service_edge in context.outgoing(edge.target_id):
                neighbor_ids.add(service_edge.target_id)

    commit_ids = [
        edge.source_id for edge in incoming_edges if edge.edge_type == "TOUCHED"]
    for commit_id in commit_ids:
        for edge in context.incoming(commit_id, edge_type="AUTHORED"):
            neighbor_ids.add(edge.source_id)
    return neighbor_ids


def _build_generation_request(
    *,
    graph_slice: _GenerationSlice,
    model_id: str,
    max_tokens: int,
    prompt_version: str,
    max_findings: int,
) -> LLMRequest:
    user_payload = {
        "file_findings": graph_slice.file_findings,
        "related_nodes": graph_slice.related_nodes,
        "allowed_node_ids": sorted(graph_slice.allowed_node_ids),
    }
    return LLMRequest(
        system_prompt=(
            "You identify cross-cutting technical debt themes across multiple files. "
            "Use only the supplied graph slice. Every affected node and evidence "
            "source_node_id must come from allowed_node_ids."
        ),
        user_content=json.dumps(user_payload, sort_keys=True),
        json_schema={
            "type": "object",
            "properties": {
                "findings": {
                    "type": "array",
                    "maxItems": max_findings,
                    "items": {
                        "type": "object",
                        "properties": {
                            "title": {"type": "string"},
                            "severity": {
                                "type": "string",
                                "enum": ["low", "medium", "high", "critical"],
                            },
                            "confidence": {"type": "number"},
                            "affected_node_ids": {
                                "type": "array",
                                "items": {"type": "string"},
                                "minItems": 1,
                            },
                            "summary": {"type": "string"},
                            "evidence": {
                                "type": "array",
                                "minItems": 1,
                                "items": {
                                    "type": "object",
                                    "properties": {
                                        "evidence_type": {"type": "string"},
                                        "label": {"type": "string"},
                                        "value": {"type": "string"},
                                        "source_node_id": {"type": "string"},
                                        "explanation": {"type": "string"},
                                    },
                                    "required": [
                                        "evidence_type",
                                        "label",
                                        "value",
                                        "source_node_id",
                                    ],
                                    "additionalProperties": False,
                                },
                            },
                            "recommendations": {
                                "type": "array",
                                "minItems": 1,
                                "items": {
                                    "type": "object",
                                    "properties": {
                                        "summary": {"type": "string"},
                                        "action": {"type": "string"},
                                        "priority": {"type": "string"},
                                    },
                                    "required": ["summary", "action", "priority"],
                                    "additionalProperties": False,
                                },
                            },
                        },
                        "required": [
                            "title",
                            "severity",
                            "confidence",
                            "affected_node_ids",
                            "summary",
                            "evidence",
                            "recommendations",
                        ],
                        "additionalProperties": False,
                    },
                }
            },
            "required": ["findings"],
            "additionalProperties": False,
        },
        model_id=model_id,
        max_tokens=max_tokens,
        prompt_version=prompt_version,
    )


def _validate_generated_findings_payload(
    payload: JSONValue | None,
    *,
    max_findings: int,
) -> tuple[_GeneratedFindingPayload, ...]:
    if not isinstance(payload, dict):
        raise ValueError(
            "Generated debt findings require a structured object response.")
    raw_findings = payload.get("findings")
    if not isinstance(raw_findings, list):
        raise ValueError(
            "Generated debt findings response must include a findings list.")
    if len(raw_findings) > max_findings:
        raise ValueError(
            "Generated debt findings response exceeded max_findings.")

    findings: list[_GeneratedFindingPayload] = []
    for raw_finding in raw_findings:
        if not isinstance(raw_finding, dict):
            raise ValueError("Each generated finding must be an object.")
        title = raw_finding.get("title")
        severity = raw_finding.get("severity")
        confidence = raw_finding.get("confidence")
        affected_node_ids = raw_finding.get("affected_node_ids")
        summary = raw_finding.get("summary")
        raw_evidence = raw_finding.get("evidence")
        raw_recommendations = raw_finding.get("recommendations")
        if not isinstance(title, str) or not title.strip():
            raise ValueError(
                "Generated finding titles must be non-empty strings.")
        if not isinstance(severity, str):
            raise ValueError("Generated finding severity must be a string.")
        if not isinstance(confidence, int | float) or isinstance(confidence, bool):
            raise ValueError("Generated finding confidence must be numeric.")
        if not isinstance(affected_node_ids, list) or not affected_node_ids:
            raise ValueError(
                "Generated finding affected_node_ids must be a non-empty list.")
        if not all(isinstance(node_id, str) and node_id.strip() for node_id in affected_node_ids):
            raise ValueError(
                "Generated finding affected_node_ids must be non-empty strings.")
        if not isinstance(summary, str) or not summary.strip():
            raise ValueError(
                "Generated finding summaries must be non-empty strings.")
        findings.append(
            _GeneratedFindingPayload(
                title=title,
                severity=Severity(severity),
                confidence=float(confidence),
                affected_node_ids=tuple(affected_node_ids),
                summary=summary,
                evidence=_validate_generated_evidence(raw_evidence),
                recommendations=_validate_generated_recommendations(
                    raw_recommendations),
            )
        )
    return tuple(findings)


def _validate_generated_evidence(raw_evidence: object) -> tuple[_GeneratedEvidencePayload, ...]:
    if not isinstance(raw_evidence, list) or not raw_evidence:
        raise ValueError("Generated findings must include non-empty evidence.")
    evidence_items: list[_GeneratedEvidencePayload] = []
    for raw_item in raw_evidence:
        if not isinstance(raw_item, dict):
            raise ValueError("Generated evidence items must be objects.")
        evidence_type = raw_item.get("evidence_type")
        label = raw_item.get("label")
        value = raw_item.get("value")
        source_node_id = raw_item.get("source_node_id")
        explanation = raw_item.get("explanation")
        if not isinstance(evidence_type, str) or not evidence_type.strip():
            raise ValueError(
                "Generated evidence_type must be a non-empty string.")
        if not isinstance(label, str) or not label.strip():
            raise ValueError(
                "Generated evidence label must be a non-empty string.")
        if not isinstance(value, str) or not value.strip():
            raise ValueError(
                "Generated evidence value must be a non-empty string.")
        if not isinstance(source_node_id, str) or not source_node_id.strip():
            raise ValueError(
                "Generated evidence source_node_id must be a non-empty string.")
        if explanation is not None and (
            not isinstance(explanation, str) or not explanation.strip()
        ):
            raise ValueError(
                "Generated evidence explanation must be a non-empty string when set.")
        evidence_items.append(
            _GeneratedEvidencePayload(
                evidence_type=evidence_type,
                label=label,
                value=value,
                source_node_id=source_node_id,
                explanation=explanation,
            )
        )
    return tuple(evidence_items)


def _validate_generated_recommendations(
    raw_recommendations: object,
) -> tuple[_GeneratedRecommendationPayload, ...]:
    if not isinstance(raw_recommendations, list) or not raw_recommendations:
        raise ValueError(
            "Generated findings must include at least one recommendation.")
    recommendations: list[_GeneratedRecommendationPayload] = []
    for raw_item in raw_recommendations:
        if not isinstance(raw_item, dict):
            raise ValueError("Generated recommendations must be objects.")
        summary = raw_item.get("summary")
        action = raw_item.get("action")
        priority = raw_item.get("priority")
        if not isinstance(summary, str) or not summary.strip():
            raise ValueError(
                "Generated recommendation summary must be non-empty.")
        if not isinstance(action, str) or not action.strip():
            raise ValueError(
                "Generated recommendation action must be non-empty.")
        if not isinstance(priority, str) or not priority.strip():
            raise ValueError(
                "Generated recommendation priority must be non-empty.")
        recommendations.append(
            _GeneratedRecommendationPayload(
                summary=summary,
                action=action,
                priority=priority,
            )
        )
    return tuple(recommendations)


def _build_generated_finding(
    payload: _GeneratedFindingPayload,
    *,
    allowed_node_ids: frozenset[str],
    model_id: str,
    prompt_version: str,
    confidence_cap: float,
    graph_context: _GraphDebtContext,
    occurrence: int,
) -> Finding | None:
    affected_nodes = tuple(
        _node_reference_from_graph(node_id, graph_context)
        for node_id in payload.affected_node_ids
    )
    if any(node is None for node in affected_nodes):
        return None
    concrete_nodes = tuple(node for node in affected_nodes if node is not None)
    evidence = tuple(
        EvidenceItem(
            evidence_type=item.evidence_type,
            label=item.label,
            value=item.value,
            source_node_id=item.source_node_id,
            explanation=item.explanation,
        )
        for item in payload.evidence
    ) + (
        provenance_evidence(
            "llm-generated",
            model=model_id,
            prompt_version=prompt_version,
        ),
    )
    recommendations = tuple(
        Recommendation(
            summary=item.summary,
            action=item.action,
            priority=item.priority,
        )
        for item in payload.recommendations
    )
    finding = Finding(
        finding_id=llm_finding_id(
            agent_name="debt",
            # Neither model output order nor unrelated graph changes may move triage
            # decisions to another finding, so only the affected nodes count.
            graph_slice_signature="|".join(
                (*sorted(payload.affected_node_ids), f"occurrence:{occurrence}")
            ),
            prompt_version=prompt_version,
        ),
        agent_name="debt",
        rule_id="llm-generated",
        title=payload.title,
        severity=payload.severity,
        confidence=cap_confidence(payload.confidence, confidence_cap),
        affected_nodes=concrete_nodes,
        summary=payload.summary,
        evidence=evidence,
        recommendations=recommendations,
    )
    if not enforce_grounding(finding, allowed_node_ids):
        return None
    return finding


def _node_reference_from_graph(
    node_id: str,
    context: _GraphDebtContext,
) -> GraphNodeReference | None:
    node = context.get_node(node_id)
    if node is None:
        return None
    return GraphNodeReference(
        node_id=node.node_id,
        node_type=node.node_type,
        labels=node.labels,
    )
