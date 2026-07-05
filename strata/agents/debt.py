"""Ownership-weighted technical debt agent implementation."""

from __future__ import annotations

import json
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
from strata.agents.hybrid import (
    HybridAgent,
    cap_confidence,
    enforce_grounding,
    llm_finding_id,
    provenance_evidence,
)
from strata.config.models import StrataConfig
from strata.core.findings import EvidenceItem, Finding, Recommendation, Severity
from strata.core.references import GraphNodeReference
from strata.graph.models import GraphEdge, GraphNode
from strata.graph.store import GraphStore
from strata.llm.client import JSONValue, LLMClient, LLMRequest


@dataclass(frozen=True, slots=True)
class DebtFindingRecord:
    """A ranked finding plus the computed debt score used for ordering."""

    finding: Finding
    risk_score: float
    system_importance_score: float


@dataclass(frozen=True, slots=True)
class _EnrichmentPayload:
    summary: str
    recommendation_actions: tuple[str, ...]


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


class OwnershipWeightedDebtAgent(HybridAgent):
    """Query the graph, score file-level debt risk, and emit explainable findings."""

    name = "debt"

    def analyze(
        self,
        *,
        graph_store: GraphStore,
        config: StrataConfig,
    ) -> tuple[Finding, ...]:
        """Run the deterministic debt analysis phase."""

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

    def enrich(
        self,
        findings: tuple[Finding, ...],
        *,
        llm: LLMClient,
        config: StrataConfig,
    ) -> tuple[Finding, ...]:
        """Rewrite debt prose using structured LLM output while preserving stable IDs."""

        llm_config = config.llm
        if not llm_config.enabled or llm_config.model is None or llm_config.prompt_version is None:
            return findings

        model_id = config.agents.debt.llm.model or llm_config.model
        try:
            enriched_findings = tuple(
                _enrich_finding(
                    finding,
                    llm=llm,
                    model_id=model_id,
                    max_tokens=llm_config.max_output_tokens,
                    prompt_version=llm_config.prompt_version,
                )
                for finding in findings
            )
        except Exception:
            return findings
        return enriched_findings

    def generate(
        self,
        *,
        graph_store: GraphStore,
        deterministic: tuple[Finding, ...],
        llm: LLMClient,
        config: StrataConfig,
    ) -> tuple[Finding, ...]:
        """Generate cross-cutting debt findings from a bounded graph slice."""

        llm_config = config.llm
        if not llm_config.enabled or llm_config.model is None or llm_config.prompt_version is None:
            return ()

        agent_llm = config.agents.debt.llm
        if not deterministic:
            return ()

        graph_context = _GraphDebtContext.from_store(graph_store)
        graph_slice = _build_generation_slice(
            deterministic=deterministic,
            context=graph_context,
            max_findings=agent_llm.max_findings,
        )
        if not graph_slice["file_findings"]:
            return ()

        model_id = agent_llm.model or llm_config.model
        try:
            response = llm.complete(
                _build_generation_request(
                    graph_slice=graph_slice,
                    model_id=model_id,
                    max_tokens=llm_config.max_output_tokens,
                    prompt_version=llm_config.prompt_version,
                    max_findings=agent_llm.max_findings,
                )
            )
            generated_payloads = _validate_generated_findings_payload(
                response.structured_payload,
                max_findings=agent_llm.max_findings,
            )
        except Exception:
            return ()

        allowed_node_ids = graph_slice["allowed_node_ids"]
        generated_findings: list[Finding] = []
        for finding_index, generated_payload in enumerate(generated_payloads):
            finding = _build_generated_finding(
                generated_payload,
                allowed_node_ids=allowed_node_ids,
                model_id=response.model_id,
                prompt_version=llm_config.prompt_version,
                confidence_cap=agent_llm.confidence_cap,
                graph_context=graph_context,
                graph_slice_signature=graph_slice["signature"],
                finding_index=finding_index,
            )
            if finding is not None:
                generated_findings.append(finding)
        return tuple(generated_findings)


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


def _enrich_finding(
    finding: Finding,
    *,
    llm: LLMClient,
    model_id: str,
    max_tokens: int,
    prompt_version: str,
) -> Finding:
    request = _build_enrichment_request(
        finding,
        model_id=model_id,
        max_tokens=max_tokens,
        prompt_version=prompt_version,
    )
    response = llm.complete(request)
    payload = _validate_enrichment_payload(
        response.structured_payload,
        recommendation_count=len(finding.recommendations),
    )

    rewritten_recommendations = tuple(
        Recommendation(
            summary=recommendation.summary,
            action=action,
            priority=recommendation.priority,
        )
        for recommendation, action in zip(
            finding.recommendations,
            payload.recommendation_actions,
            strict=True,
        )
    )
    return Finding(
        finding_id=finding.finding_id,
        agent_name=finding.agent_name,
        title=finding.title,
        severity=finding.severity,
        confidence=finding.confidence,
        affected_nodes=finding.affected_nodes,
        summary=payload.summary,
        evidence=finding.evidence
        + (
            provenance_evidence(
                "llm-enriched",
                model=response.model_id,
                prompt_version=prompt_version,
            ),
        ),
        recommendations=rewritten_recommendations,
        created_at=finding.created_at,
    )


def _build_enrichment_request(
    finding: Finding,
    *,
    model_id: str,
    max_tokens: int,
    prompt_version: str,
) -> LLMRequest:
    recommendation_count = len(finding.recommendations)
    payload = {
        "title": finding.title,
        "severity": finding.severity.value,
        "current_summary": finding.summary,
        "evidence": [
            {
                "type": item.evidence_type,
                "label": item.label,
                "value": item.value,
                "explanation": item.explanation,
            }
            for item in finding.evidence
        ],
        "recommendations": [
            {
                "summary": recommendation.summary,
                "action": recommendation.action,
                "priority": recommendation.priority,
            }
            for recommendation in finding.recommendations
        ],
    }
    return LLMRequest(
        system_prompt=(
            "You rewrite debt findings into clearer, more specific prose. "
            "Use only the supplied evidence. Do not change severity, scores, "
            "confidence, affected nodes, or recommendation intent."
        ),
        user_content=json.dumps(payload, sort_keys=True),
        json_schema={
            "type": "object",
            "properties": {
                "summary": {"type": "string"},
                "recommendation_actions": {
                    "type": "array",
                    "items": {"type": "string"},
                    "minItems": recommendation_count,
                    "maxItems": recommendation_count,
                },
            },
            "required": ["summary", "recommendation_actions"],
            "additionalProperties": False,
        },
        model_id=model_id,
        max_tokens=max_tokens,
        prompt_version=prompt_version,
    )


def _validate_enrichment_payload(
    payload: JSONValue | None,
    *,
    recommendation_count: int,
) -> _EnrichmentPayload:
    if not isinstance(payload, dict):
        raise ValueError("Debt enrichment requires a structured object response.")

    summary = payload.get("summary")
    actions = payload.get("recommendation_actions")
    if not isinstance(summary, str) or not summary.strip():
        raise ValueError("Debt enrichment response must include a non-empty summary.")
    if not isinstance(actions, list) or len(actions) != recommendation_count:
        raise ValueError("Debt enrichment response must rewrite every recommendation action.")
    if not all(isinstance(action, str) and action.strip() for action in actions):
        raise ValueError("Debt enrichment recommendation actions must be non-empty strings.")
    return _EnrichmentPayload(
        summary=summary,
        recommendation_actions=tuple(actions),
    )


def _build_generation_slice(
    *,
    deterministic: tuple[Finding, ...],
    context: _GraphDebtContext,
    max_findings: int,
) -> dict[str, object]:
    selected_findings = deterministic[: max(1, min(len(deterministic), max_findings))]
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

    signature = "|".join(sorted(allowed_node_ids))
    return {
        "file_findings": tuple(file_findings),
        "related_nodes": related_nodes,
        "allowed_node_ids": frozenset(allowed_node_ids),
        "signature": signature,
    }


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

    commit_ids = [edge.source_id for edge in incoming_edges if edge.edge_type == "TOUCHED"]
    for commit_id in commit_ids:
        for edge in context.incoming(commit_id, edge_type="AUTHORED"):
            neighbor_ids.add(edge.source_id)
    return neighbor_ids


def _build_generation_request(
    *,
    graph_slice: dict[str, object],
    model_id: str,
    max_tokens: int,
    prompt_version: str,
    max_findings: int,
) -> LLMRequest:
    user_payload = {
        "file_findings": graph_slice["file_findings"],
        "related_nodes": graph_slice["related_nodes"],
        "allowed_node_ids": sorted(graph_slice["allowed_node_ids"]),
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
        raise ValueError("Generated debt findings require a structured object response.")
    raw_findings = payload.get("findings")
    if not isinstance(raw_findings, list):
        raise ValueError("Generated debt findings response must include a findings list.")
    if len(raw_findings) > max_findings:
        raise ValueError("Generated debt findings response exceeded max_findings.")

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
            raise ValueError("Generated finding titles must be non-empty strings.")
        if not isinstance(severity, str):
            raise ValueError("Generated finding severity must be a string.")
        if not isinstance(confidence, int | float) or isinstance(confidence, bool):
            raise ValueError("Generated finding confidence must be numeric.")
        if not isinstance(affected_node_ids, list) or not affected_node_ids:
            raise ValueError("Generated finding affected_node_ids must be a non-empty list.")
        if not all(isinstance(node_id, str) and node_id.strip() for node_id in affected_node_ids):
            raise ValueError("Generated finding affected_node_ids must be non-empty strings.")
        if not isinstance(summary, str) or not summary.strip():
            raise ValueError("Generated finding summaries must be non-empty strings.")
        findings.append(
            _GeneratedFindingPayload(
                title=title,
                severity=Severity(severity),
                confidence=float(confidence),
                affected_node_ids=tuple(affected_node_ids),
                summary=summary,
                evidence=_validate_generated_evidence(raw_evidence),
                recommendations=_validate_generated_recommendations(raw_recommendations),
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
            raise ValueError("Generated evidence_type must be a non-empty string.")
        if not isinstance(label, str) or not label.strip():
            raise ValueError("Generated evidence label must be a non-empty string.")
        if not isinstance(value, str) or not value.strip():
            raise ValueError("Generated evidence value must be a non-empty string.")
        if not isinstance(source_node_id, str) or not source_node_id.strip():
            raise ValueError("Generated evidence source_node_id must be a non-empty string.")
        if explanation is not None and (not isinstance(explanation, str) or not explanation.strip()):
            raise ValueError("Generated evidence explanation must be a non-empty string when set.")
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
        raise ValueError("Generated findings must include at least one recommendation.")
    recommendations: list[_GeneratedRecommendationPayload] = []
    for raw_item in raw_recommendations:
        if not isinstance(raw_item, dict):
            raise ValueError("Generated recommendations must be objects.")
        summary = raw_item.get("summary")
        action = raw_item.get("action")
        priority = raw_item.get("priority")
        if not isinstance(summary, str) or not summary.strip():
            raise ValueError("Generated recommendation summary must be non-empty.")
        if not isinstance(action, str) or not action.strip():
            raise ValueError("Generated recommendation action must be non-empty.")
        if not isinstance(priority, str) or not priority.strip():
            raise ValueError("Generated recommendation priority must be non-empty.")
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
    graph_slice_signature: str,
    finding_index: int,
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
            graph_slice_signature=f"{graph_slice_signature}|generated-slot:{finding_index}",
            prompt_version=prompt_version,
        ),
        agent_name="debt",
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
