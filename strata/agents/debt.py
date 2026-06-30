"""Ownership-weighted technical debt agent implementation."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import PurePosixPath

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
    calculate_weighted_debt_score,
)
from strata.config.models import StrataConfig
from strata.core.findings import EvidenceItem, Finding, Recommendation, Severity
from strata.core.references import GraphNodeReference
from strata.graph.models import GraphEdge, GraphNode
from strata.graph.store import GraphStore


@dataclass(frozen=True, slots=True)
class DebtFindingRecord:
    """A ranked finding plus the computed debt score used for ordering."""

    finding: Finding
    risk_score: float
    system_importance_score: float


class OwnershipWeightedDebtAgent:
    """Query the graph, score file-level debt risk, and emit explainable findings."""

    name = "debt"

    def run(
        self,
        *,
        graph_store: GraphStore,
        config: StrataConfig,
    ) -> tuple[Finding, ...]:
        """Run the debt agent against the current graph contents."""

        records = self.run_ranked(graph_store=graph_store, config=config)
        return tuple(record.finding for record in records)

    def run_ranked(
        self,
        *,
        graph_store: GraphStore,
        config: StrataConfig,
    ) -> tuple[DebtFindingRecord, ...]:
        """Run the debt agent and return ranked findings with scores."""

        file_nodes = [
            node for node in graph_store.list_nodes(node_type="File") if not _is_test_file(node)
        ]
        context = _GraphDebtContext.from_store(graph_store)
        ranked_records: list[DebtFindingRecord] = []

        for file_node in sorted(file_nodes, key=lambda node: node.node_id):
            record = self._evaluate_file(
                file_node=file_node,
                context=context,
                config=config,
            )
            if record is not None:
                ranked_records.append(record)

        ranked_records.sort(
            key=lambda record: (
                -record.risk_score,
                -record.system_importance_score,
                record.finding.finding_id,
            )
        )
        return tuple(ranked_records)

    def _evaluate_file(
        self,
        *,
        file_node: GraphNode,
        context: _GraphDebtContext,
        config: StrataConfig,
    ) -> DebtFindingRecord | None:
        file_metrics = _collect_file_metrics(file_node, context)
        signals = _build_signal_set(file_metrics)
        weighted = calculate_weighted_debt_score(signals, weights=config.agents.debt.weights)
        if weighted.score < config.agents.debt.thresholds.medium_risk:
            return None

        severity = _severity_for_score(
            weighted.score,
            high_threshold=config.agents.debt.thresholds.high_risk,
            medium_threshold=config.agents.debt.thresholds.medium_risk,
        )
        confidence = _confidence_for_signals(signals)
        finding = _build_finding(
            file_node=file_node,
            file_metrics=file_metrics,
            signals=signals,
            weighted=weighted,
            severity=severity,
            confidence=confidence,
            created_at=_finding_created_at(file_metrics, context),
        )
        return DebtFindingRecord(
            finding=finding,
            risk_score=weighted.score,
            system_importance_score=signals.system_importance.score,
        )


@dataclass(frozen=True, slots=True)
class _FileDebtMetrics:
    file_node: GraphNode
    repository_id: str
    repository_path: str
    service_id: str | None
    service_name: str | None
    line_count: int | None
    function_count: int
    class_count: int
    import_count: int
    churn_commit_count: int | None
    churn_window_days: int | None
    contributor_count: int | None
    primary_owner_share: float | None
    direct_test_count: int
    nearby_test_count: int
    related_incident_ids: tuple[str, ...]
    recent_incident_count: int
    capability_count: int | None
    dependent_service_count: int | None
    is_critical_path: bool | None


@dataclass(frozen=True, slots=True)
class _GraphDebtContext:
    nodes_by_id: dict[str, GraphNode]
    edges_by_type: dict[str, tuple[GraphEdge, ...]]
    incoming_edges_by_target: dict[str, tuple[GraphEdge, ...]]
    outgoing_edges_by_source: dict[str, tuple[GraphEdge, ...]]

    @classmethod
    def from_store(cls, graph_store: GraphStore) -> _GraphDebtContext:
        nodes = {node.node_id: node for node in graph_store.list_nodes()}
        all_edges = tuple(graph_store.list_edges())
        edges_by_type: dict[str, list[GraphEdge]] = {}
        incoming: dict[str, list[GraphEdge]] = {}
        outgoing: dict[str, list[GraphEdge]] = {}

        for edge in all_edges:
            edges_by_type.setdefault(edge.edge_type, []).append(edge)
            incoming.setdefault(edge.target_id, []).append(edge)
            outgoing.setdefault(edge.source_id, []).append(edge)

        return cls(
            nodes_by_id=nodes,
            edges_by_type={
                edge_type: tuple(sorted(edges, key=_edge_sort_key))
                for edge_type, edges in edges_by_type.items()
            },
            incoming_edges_by_target={
                node_id: tuple(sorted(edges, key=_edge_sort_key))
                for node_id, edges in incoming.items()
            },
            outgoing_edges_by_source={
                node_id: tuple(sorted(edges, key=_edge_sort_key))
                for node_id, edges in outgoing.items()
            },
        )

    def get_node(self, node_id: str) -> GraphNode | None:
        return self.nodes_by_id.get(node_id)

    def incoming(self, node_id: str, *, edge_type: str | None = None) -> tuple[GraphEdge, ...]:
        edges = self.incoming_edges_by_target.get(node_id, ())
        if edge_type is None:
            return edges
        return tuple(edge for edge in edges if edge.edge_type == edge_type)

    def outgoing(self, node_id: str, *, edge_type: str | None = None) -> tuple[GraphEdge, ...]:
        edges = self.outgoing_edges_by_source.get(node_id, ())
        if edge_type is None:
            return edges
        return tuple(edge for edge in edges if edge.edge_type == edge_type)


def _collect_file_metrics(file_node: GraphNode, context: _GraphDebtContext) -> _FileDebtMetrics:
    repository_id = file_node.properties.get("repository_id", "")
    repository_path = file_node.properties.get("path", file_node.node_id)
    line_count = _optional_int(file_node.properties.get("line_count"))
    churn_commit_count = _optional_int(file_node.properties.get("churn_commit_count"))
    churn_window_days = _optional_int(file_node.properties.get("churn_window_days"))

    module_ids = tuple(
        edge.target_id for edge in context.outgoing(file_node.node_id, edge_type="CONTAINS")
        if (target := context.get_node(edge.target_id)) is not None and target.node_type == "Module"
    )
    function_count = 0
    class_count = 0
    import_count = 0
    for module_id in module_ids:
        for edge in context.outgoing(module_id):
            if edge.edge_type == "CONTAINS":
                target_node = context.get_node(edge.target_id)
                if target_node is None:
                    continue
                if target_node.node_type == "Function":
                    function_count += 1
                if target_node.node_type == "Class":
                    class_count += 1
            if edge.edge_type == "IMPORTS":
                import_count += 1

    touched_commits = tuple(
        edge.source_id for edge in context.incoming(file_node.node_id, edge_type="TOUCHED")
    )
    author_counter: Counter[str] = Counter()
    for commit_id in touched_commits:
        for authored_edge in context.incoming(commit_id, edge_type="AUTHORED"):
            author_counter[authored_edge.source_id] += 1
    contributor_count = len(author_counter) if author_counter else None
    primary_owner_share = None
    if author_counter:
        primary_owner_share = max(author_counter.values()) / sum(author_counter.values())

    repository_test_files = [
        node
        for node in context.nodes_by_id.values()
        if node.node_type == "File"
        and node.properties.get("repository_id") == repository_id
        and _is_test_file(node)
    ]
    direct_test_count, nearby_test_count = _count_related_tests(file_node, repository_test_files)

    service_id = _resolve_repository_service_id(repository_id, context)
    service_name = None
    if service_id is not None:
        service_node = context.get_node(service_id)
        if service_node is not None:
            service_name = service_node.properties.get("name")

    related_incident_ids = _collect_related_incidents(
        file_node=file_node,
        repository_id=repository_id,
        service_id=service_id,
        context=context,
    )
    recent_incident_count = _count_recent_incidents(related_incident_ids, context)
    capability_count = _count_service_capabilities(service_id, context)
    dependent_service_count = _count_service_dependents(service_id, context)
    is_critical_path = None
    if capability_count is not None or recent_incident_count > 0:
        is_critical_path = bool((capability_count or 0) > 0 or recent_incident_count > 0)

    return _FileDebtMetrics(
        file_node=file_node,
        repository_id=repository_id,
        repository_path=repository_path,
        service_id=service_id,
        service_name=service_name,
        line_count=line_count,
        function_count=function_count,
        class_count=class_count,
        import_count=import_count,
        churn_commit_count=churn_commit_count,
        churn_window_days=churn_window_days,
        contributor_count=contributor_count,
        primary_owner_share=primary_owner_share,
        direct_test_count=direct_test_count,
        nearby_test_count=nearby_test_count,
        related_incident_ids=related_incident_ids,
        recent_incident_count=recent_incident_count,
        capability_count=capability_count,
        dependent_service_count=dependent_service_count,
        is_critical_path=is_critical_path,
    )


def _build_signal_set(file_metrics: _FileDebtMetrics) -> DebtSignalSet:
    complexity_input = ComplexitySignalInput(
        cyclomatic_complexity=float(file_metrics.function_count + file_metrics.class_count * 2),
        cognitive_complexity=float(
            file_metrics.function_count * 2
            + file_metrics.class_count * 3
            + file_metrics.import_count
        ),
        line_count=file_metrics.line_count,
    )
    churn_input = ChurnSignalInput(
        commit_count=file_metrics.churn_commit_count,
        window_days=file_metrics.churn_window_days,
    )
    ownership_input = OwnershipSignalInput(
        contributor_count=file_metrics.contributor_count,
        primary_owner_share=file_metrics.primary_owner_share,
    )
    test_gap_input = TestGapSignalInput(
        direct_test_count=file_metrics.direct_test_count,
        nearby_test_count=file_metrics.nearby_test_count,
        coverage_ratio=None,
    )
    incident_input = IncidentSignalInput(
        incident_count=len(file_metrics.related_incident_ids),
        recent_incident_count=file_metrics.recent_incident_count,
    )
    system_importance_input = SystemImportanceSignalInput(
        dependent_service_count=file_metrics.dependent_service_count,
        capability_count=file_metrics.capability_count,
        is_critical_path=file_metrics.is_critical_path,
    )
    return DebtSignalSet(
        complexity=calculate_complexity_score(complexity_input),
        churn=calculate_churn_score(churn_input),
        ownership_risk=calculate_ownership_risk_score(ownership_input),
        test_gap=calculate_test_gap_score(test_gap_input),
        incident=calculate_incident_correlation_score(incident_input),
        system_importance=calculate_system_importance_score(system_importance_input),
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
    reasons = _finding_reasons(file_metrics, signals)
    summary = f"{path_label} is {severity.value}-risk debt because " + ", ".join(reasons) + "."
    recommendations = _build_recommendations(file_metrics, signals)
    evidence = _build_evidence(file_metrics, signals, weighted)
    return Finding.create(
        agent_name="debt",
        title=f"{path_label} is {severity.value}-risk technical debt",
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
                "Combined from complexity, churn, ownership risk, test gap, "
                "and incident correlation."
            ),
        ),
        EvidenceItem(
            evidence_type="complexity",
            label="Structural complexity",
            value=(
                f"{file_metrics.function_count} functions, {file_metrics.class_count} classes, "
                f"{file_metrics.import_count} imports, {file_metrics.line_count or 0} lines"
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
                f"primary owner share {((file_metrics.primary_owner_share or 0.0) * 100):.0f}%"
            ),
            source_node_id=file_node_id,
        ),
        EvidenceItem(
            evidence_type="test-gap",
            label="Nearby tests",
            value=(
                f"{file_metrics.direct_test_count} direct tests, "
                f"{file_metrics.nearby_test_count} nearby tests"
            ),
            source_node_id=file_node_id,
        ),
        EvidenceItem(
            evidence_type="incident",
            label="Incident correlation",
            value=(
                f"{len(file_metrics.related_incident_ids)} related incidents, "
                f"{file_metrics.recent_incident_count} recent incidents"
            ),
            source_node_id=file_node_id,
        ),
        EvidenceItem(
            evidence_type="system-importance",
            label="Service importance",
            value=(
                f"{file_metrics.capability_count or 0} mapped capabilities, "
                f"critical path={str(bool(file_metrics.is_critical_path)).lower()}"
            ),
            source_node_id=file_node_id,
            explanation=(
                "System importance is used for prioritization even though the current "
                "weighted debt formula excludes it."
            ),
        ),
    ]
    return tuple(evidence)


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
                    f"Add focused tests around {file_metrics.repository_path} before the next "
                    "round of refactoring."
                ),
                priority="high",
            )
        )
    if signals.ownership_risk.score >= 0.35:
        recommendations.append(
            Recommendation(
                summary="Assign clear ownership",
                action=(
                    "Nominate a primary owner for the file and review recent changes with the "
                    "most frequent contributors."
                ),
                priority="high",
            )
        )
    if signals.complexity.score >= 0.5 or signals.churn.score >= 0.5:
        recommendations.append(
            Recommendation(
                summary="Reduce change surface",
                action=(
                    f"Split {file_metrics.repository_path} into smaller units and isolate the "
                    "highest-change decision paths."
                ),
                priority="medium",
            )
        )
    if signals.incident.score >= 0.5:
        recommendations.append(
            Recommendation(
                summary="Stabilize incident-prone logic",
                action=(
                    "Review the linked incidents, capture the failure mode in regression tests, "
                    "and harden the highest-risk branch."
                ),
                priority="high",
            )
        )
    if not recommendations:
        recommendations.append(
            Recommendation(
                summary="Monitor current debt trend",
                action="Keep the file under observation and reassess after the next ingestion run.",
                priority="low",
            )
        )
    return tuple(recommendations)


def _finding_reasons(file_metrics: _FileDebtMetrics, signals: DebtSignalSet) -> tuple[str, ...]:
    reasons: list[str] = []
    if signals.churn.score >= 0.5:
        reasons.append("it has high churn")
    if signals.ownership_risk.score >= 0.35:
        reasons.append("ownership is weak")
    if signals.test_gap.score >= 0.5:
        if file_metrics.nearby_test_count == 0:
            reasons.append("it has no nearby tests")
        else:
            reasons.append("test coverage is thin")
    if signals.incident.score >= 0.5:
        reasons.append(
            f"it is linked to {file_metrics.recent_incident_count} recent incidents"
        )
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
    if score >= max(0.9, high_threshold + 0.1):
        return Severity.CRITICAL
    if score >= high_threshold:
        return Severity.HIGH
    if score >= medium_threshold:
        return Severity.MEDIUM
    return Severity.LOW


def _confidence_for_signals(signals: DebtSignalSet) -> float:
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
    return min(1.0, 0.35 + 0.1 * available_count)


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
        candidate_timestamps.append(datetime.fromisoformat(timestamp_value.replace("Z", "+00:00")))

    for touched_edge in context.incoming(file_metrics.file_node.node_id, edge_type="TOUCHED"):
        commit_node = context.get_node(touched_edge.source_id)
        if commit_node is None:
            continue
        authored_at = commit_node.properties.get("authored_at")
        if authored_at is None:
            continue
        candidate_timestamps.append(datetime.fromisoformat(authored_at.replace("Z", "+00:00")))

    if candidate_timestamps:
        return max(candidate_timestamps)
    return datetime.fromtimestamp(0, UTC)


def _is_test_file(file_node: GraphNode) -> bool:
    path = file_node.properties.get("path", "").lower()
    name = PurePosixPath(path).name
    return (
        "/tests/" in f"/{path}/"
        or name.startswith("test_")
        or name.endswith("_test.py")
        or name.endswith("_spec.py")
    )


def _resolve_repository_service_id(
    repository_id: str,
    context: _GraphDebtContext,
) -> str | None:
    for edge in context.outgoing(repository_id, edge_type="IMPLEMENTS"):
        target_node = context.get_node(edge.target_id)
        if target_node is not None and target_node.node_type == "Service":
            return target_node.node_id
    return None


def _count_related_tests(
    file_node: GraphNode,
    repository_test_files: list[GraphNode],
) -> tuple[int, int]:
    file_path = PurePosixPath(file_node.properties.get("path", ""))
    file_stem = file_path.stem.replace("_", "")
    direct = 0
    nearby = 0
    for test_node in repository_test_files:
        test_path = PurePosixPath(test_node.properties.get("path", ""))
        test_stem = test_path.stem.replace("_", "")
        shared_parent = test_path.parent == file_path.parent
        mentions_file = file_stem and file_stem in test_stem
        if shared_parent or mentions_file:
            nearby += 1
        if mentions_file:
            direct += 1
    return direct, nearby


def _collect_related_incidents(
    *,
    file_node: GraphNode,
    repository_id: str,
    service_id: str | None,
    context: _GraphDebtContext,
) -> tuple[str, ...]:
    incident_ids: set[str] = set()
    for edge in context.incoming(file_node.node_id, edge_type="RELATED_TO_INCIDENT"):
        incident_ids.add(edge.source_id)
    for edge in context.incoming(repository_id, edge_type="RELATED_TO_INCIDENT"):
        incident_ids.add(edge.source_id)
    if service_id is not None:
        for edge in context.incoming(service_id, edge_type="RELATED_TO_INCIDENT"):
            incident_ids.add(edge.source_id)
    return tuple(sorted(incident_ids))


def _count_recent_incidents(
    incident_ids: tuple[str, ...],
    context: _GraphDebtContext,
) -> int:
    incident_timestamps: list[datetime] = []
    for incident_id in incident_ids:
        incident_node = context.get_node(incident_id)
        if incident_node is None:
            continue
        timestamp_value = incident_node.properties.get("timestamp")
        if timestamp_value is None:
            continue
        incident_timestamps.append(datetime.fromisoformat(timestamp_value.replace("Z", "+00:00")))
    if not incident_timestamps:
        return 0
    newest = max(incident_timestamps)
    cutoff = newest - timedelta(days=90)
    return sum(1 for value in incident_timestamps if value >= cutoff)


def _count_service_capabilities(service_id: str | None, context: _GraphDebtContext) -> int | None:
    if service_id is None:
        return None
    capability_edges = [
        edge
        for edge in context.outgoing(service_id, edge_type="IMPLEMENTS")
        if (target := context.get_node(edge.target_id)) is not None
        and target.node_type == "Capability"
    ]
    return len(capability_edges)


def _count_service_dependents(service_id: str | None, context: _GraphDebtContext) -> int | None:
    if service_id is None:
        return None
    dependent_repositories = [
        edge.source_id
        for edge in context.incoming(service_id, edge_type="IMPLEMENTS")
        if (source := context.get_node(edge.source_id)) is not None
        and source.node_type == "Repository"
    ]
    return len(dependent_repositories)


def _optional_int(value: str | None) -> int | None:
    if value is None or value == "":
        return None
    return int(value)


def _edge_sort_key(edge: GraphEdge) -> tuple[str, str, str, tuple[str, ...]]:
    return (edge.edge_type, edge.source_id, edge.target_id, edge.key_parts)
