"""Deterministic scoring and finding construction for debt analysis."""

from __future__ import annotations

from datetime import UTC, datetime

from strata.agents.debt_context import _GraphDebtContext
from strata.agents.debt_metrics import _FileDebtMetrics, parse_timestamp
from strata.agents.debt_signals import (
    ChurnSignalInput,
    ComplexitySignalInput,
    DebtSignalSet,
    IncidentSignalInput,
    OwnershipSignalInput,
    SystemImportanceSignalInput,
    TestGapSignalInput,
    WeightedDebtScore,
    calculate_churn_score,
    calculate_complexity_score,
    calculate_incident_correlation_score,
    calculate_ownership_risk_score,
    calculate_system_importance_score,
    calculate_test_gap_score,
)
from strata.core.findings import (
    EvidenceItem,
    Finding,
    FindingLocation,
    Recommendation,
    Severity,
)
from strata.core.references import GraphNodeReference
from strata.graph.models import GraphNode


def _build_signal_set(
    file_metrics: _FileDebtMetrics,
) -> DebtSignalSet:
    complexity_input = ComplexitySignalInput(
        cyclomatic_complexity=file_metrics.max_cyclomatic,
        cognitive_complexity=file_metrics.max_cognitive,
        line_count=file_metrics.line_count,
    )

    churn_input = ChurnSignalInput(
        commit_count=file_metrics.churn_commit_count,
        window_days=file_metrics.churn_window_days,
    )

    ownership_input = OwnershipSignalInput(
        contributor_count=file_metrics.contributor_count,
        primary_owner_share=file_metrics.primary_owner_share,
        commit_count=file_metrics.window_commit_count,
        owner_commit_share=file_metrics.owner_commit_share,
    )

    test_gap_input = (
        TestGapSignalInput(coverage_ratio=file_metrics.coverage_ratio)
        if file_metrics.coverage_ratio is not None
        else TestGapSignalInput(
            direct_test_count=file_metrics.direct_test_count,
            nearby_test_count=file_metrics.nearby_test_count,
        )
    )

    incident_input = IncidentSignalInput(
        incident_count=(
            len(file_metrics.related_incident_ids) if file_metrics.incidents_known else None
        ),
        recent_incident_count=(
            file_metrics.recent_incident_count if file_metrics.incidents_known else None
        ),
    )

    system_importance_input = SystemImportanceSignalInput(
        dependent_service_count=(file_metrics.dependent_service_count),
        capability_count=file_metrics.capability_count,
        is_critical_path=file_metrics.is_critical_path,
    )

    return DebtSignalSet(
        complexity=calculate_complexity_score(complexity_input),
        churn=calculate_churn_score(churn_input),
        ownership_risk=calculate_ownership_risk_score(ownership_input),
        test_gap=calculate_test_gap_score(test_gap_input),
        incident=calculate_incident_correlation_score(incident_input),
        system_importance=(calculate_system_importance_score(system_importance_input)),
    )


def _build_finding(
    *,
    file_node: GraphNode,
    file_metrics: _FileDebtMetrics,
    signals: DebtSignalSet,
    weighted: WeightedDebtScore,
    severity: Severity,
    confidence: float,
    created_at: datetime,
) -> Finding:
    path_label = file_metrics.repository_path
    reasons = _finding_reasons(
        file_metrics,
        signals,
    )

    summary = f"{path_label} is {severity.value}-risk debt because " + ", ".join(reasons) + "."

    recommendations = _build_recommendations(
        file_metrics,
        signals,
    )

    evidence = _build_evidence(
        file_metrics,
        signals,
        weighted,
    )

    return Finding.create(
        agent_name="debt",
        rule_id="file-debt",
        title=(f"{path_label} is {severity.value}-risk technical debt"),
        severity=severity,
        confidence=confidence,
        affected_nodes=(
            GraphNodeReference(
                node_id=file_node.node_id,
                node_type=file_node.node_type,
                labels=file_node.labels,
            ),
        ),
        summary=summary,
        evidence=evidence,
        recommendations=recommendations,
        created_at=created_at,
        locations=(FindingLocation(path_label),) if "path" in file_node.properties else (),
    )


def _build_evidence(
    file_metrics: _FileDebtMetrics,
    signals: DebtSignalSet,
    weighted: WeightedDebtScore,
) -> tuple[EvidenceItem, ...]:
    file_node_id = file_metrics.file_node.node_id

    evidence: list[EvidenceItem] = [
        EvidenceItem(
            evidence_type="scoring",
            label="Weighted debt score",
            value=f"{weighted.score:.2f}",
            source_node_id=file_node_id,
            explanation=(
                "Combined from complexity, churn, ownership risk, "
                "test gap, and incident correlation."
            ),
        ),
        EvidenceItem(
            evidence_type="complexity",
            label="Structural complexity",
            value=(
                f"max cyclomatic {_or_unknown(file_metrics.max_cyclomatic)}, "
                f"max cognitive {_or_unknown(file_metrics.max_cognitive)}, "
                f"{file_metrics.function_count} functions, "
                f"{file_metrics.class_count} classes, "
                f"{file_metrics.import_count} imports, "
                f"{file_metrics.line_count or 0} lines"
            ),
            source_node_id=file_node_id,
        ),
        EvidenceItem(
            evidence_type="churn",
            label="Recent churn",
            value=(
                f"{file_metrics.churn_commit_count or 0} commits in "
                f"{file_metrics.churn_window_days or 0} days"
            ),
            source_node_id=file_node_id,
        ),
        EvidenceItem(
            evidence_type="ownership",
            label="Ownership concentration",
            value=(
                f"{file_metrics.contributor_count or 0} contributors, "
                "primary owner share "
                f"{((file_metrics.primary_owner_share or 0.0) * 100):.0f}%, "
                f"owning team share {_percent_or_unknown(file_metrics.owner_commit_share)}"
            ),
            source_node_id=file_node_id,
        ),
        EvidenceItem(
            evidence_type="test-gap",
            label="Nearby tests",
            value=(
                f"{file_metrics.direct_test_count} direct tests, "
                f"{file_metrics.nearby_test_count} nearby tests, "
                f"measured statement coverage {_percent_or_unknown(file_metrics.coverage_ratio)}"
            ),
            source_node_id=file_node_id,
        ),
        EvidenceItem(
            evidence_type="incident",
            label="Incident correlation",
            value=(
                f"{len(file_metrics.related_incident_ids)} "
                "related incidents, "
                f"{file_metrics.recent_incident_count} "
                "recent incidents"
            ),
            source_node_id=file_node_id,
        ),
        EvidenceItem(
            evidence_type="system-importance",
            label="Service importance",
            value=(
                f"{file_metrics.capability_count or 0} "
                "mapped capabilities, "
                "critical path="
                f"{str(bool(file_metrics.is_critical_path)).lower()}"
            ),
            source_node_id=file_node_id,
            explanation=(
                "System importance is used for prioritization "
                "even though the current weighted debt formula "
                "excludes it."
            ),
        ),
    ]

    return tuple(evidence)


def _ownership_action(file_metrics: _FileDebtMetrics) -> str:
    if file_metrics.contributor_count == 1:
        return "Pair a second engineer on this file; one person made every recent change."
    if (file_metrics.owner_commit_share or 0.0) < 0.5 and (
        file_metrics.owner_commit_share is not None
    ):
        return "Review the declared owner; most recent changes come from outside that team."
    return (
        "Nominate a primary owner for the file and review recent changes with the most "
        "frequent contributors."
    )


def _or_unknown(value: int | None) -> str:
    return "unknown" if value is None else str(value)


def _percent_or_unknown(value: float | None) -> str:
    return "unknown" if value is None else f"{value * 100:.0f}%"


def _build_recommendations(
    file_metrics: _FileDebtMetrics,
    signals: DebtSignalSet,
) -> tuple[Recommendation, ...]:
    recommendations: list[Recommendation] = []

    if signals.test_gap.score >= 0.5:
        recommendations.append(
            Recommendation(
                summary="Backfill nearby tests",
                action=(
                    "Add focused tests around "
                    f"{file_metrics.repository_path} before the "
                    "next round of refactoring."
                ),
                priority="high",
            )
        )

    if signals.ownership_risk.score >= 0.35:
        recommendations.append(
            Recommendation(
                summary="Assign clear ownership",
                action=_ownership_action(file_metrics),
                priority="high",
            )
        )

    if signals.complexity.score >= 0.5 or signals.churn.score >= 0.5:
        recommendations.append(
            Recommendation(
                summary="Reduce change surface",
                action=(
                    f"Split {file_metrics.repository_path} into "
                    "smaller units and isolate the highest-change "
                    "decision paths."
                ),
                priority="medium",
            )
        )

    if signals.incident.score >= 0.5:
        recommendations.append(
            Recommendation(
                summary="Stabilize incident-prone logic",
                action=(
                    "Review the linked incidents, capture the "
                    "failure mode in regression tests, and harden "
                    "the highest-risk branch."
                ),
                priority="high",
            )
        )

    if not recommendations:
        recommendations.append(
            Recommendation(
                summary="Monitor current debt trend",
                action=(
                    "Keep the file under observation and reassess after the next ingestion run."
                ),
                priority="low",
            )
        )

    return tuple(recommendations)


def _finding_reasons(
    file_metrics: _FileDebtMetrics,
    signals: DebtSignalSet,
) -> tuple[str, ...]:
    reasons: list[str] = []

    if signals.churn.score >= 0.5:
        reasons.append("it has high churn")

    if signals.ownership_risk.score >= 0.35:
        reasons.append("ownership is weak")

    if signals.test_gap.score >= 0.5:
        if file_metrics.coverage_ratio is not None:
            reasons.append("measured statement coverage is low")
        elif file_metrics.nearby_test_count == 0:
            reasons.append("it has no nearby tests")
        else:
            reasons.append("test coverage is thin")

    if signals.incident.score >= 0.5:
        reasons.append(f"it is linked to {file_metrics.recent_incident_count} recent incidents")

    if signals.complexity.score >= 0.5:
        reasons.append("the module is structurally complex")

    if signals.system_importance.score >= 0.5:
        reasons.append("it supports an important service path")

    if not reasons:
        reasons.append("multiple debt signals remain elevated")

    return tuple(reasons)


def _severity_for_score(
    score: float,
    *,
    high_threshold: float,
    medium_threshold: float,
) -> Severity:
    if score >= max(
        0.9,
        high_threshold + 0.1,
    ):
        return Severity.CRITICAL

    if score >= high_threshold:
        return Severity.HIGH

    if score >= medium_threshold:
        return Severity.MEDIUM

    return Severity.LOW


def _confidence_for_signals(
    signals: DebtSignalSet,
) -> float:
    available_count = sum(
        1
        for signal in (
            signals.complexity,
            signals.churn,
            signals.ownership_risk,
            signals.test_gap,
            signals.incident,
            signals.system_importance,
        )
        if not signal.is_missing
    )

    return min(
        1.0,
        0.35 + 0.1 * available_count,
    )


def _finding_created_at(
    file_metrics: _FileDebtMetrics,
    context: _GraphDebtContext,
) -> datetime:
    candidate_timestamps: list[datetime] = []

    for incident_id in file_metrics.related_incident_ids:
        incident_node = context.get_node(incident_id)

        if incident_node is None:
            continue

        timestamp_value = incident_node.properties.get("timestamp")

        if timestamp_value is None:
            continue

        candidate_timestamps.append(parse_timestamp(timestamp_value))

    for touched_edge in context.incoming(
        file_metrics.file_node.node_id,
        edge_type="TOUCHED",
    ):
        commit_node = context.get_node(touched_edge.source_id)

        if commit_node is None:
            continue

        authored_at = commit_node.properties.get("authored_at")

        if authored_at is None:
            continue

        candidate_timestamps.append(parse_timestamp(authored_at))

    if candidate_timestamps:
        return max(candidate_timestamps)

    return datetime.fromtimestamp(
        0,
        UTC,
    )
