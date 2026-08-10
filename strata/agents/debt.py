"""Ownership-weighted technical debt agent implementation."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import PurePosixPath

from strata.agents.debt_context import _GraphDebtContext
from strata.agents.debt_enrichment import (
    _build_enrichment_request as _build_enrichment_request,
)
from strata.agents.debt_enrichment import (
    _enrich_finding,
)
from strata.agents.debt_enrichment import (
    _EnrichmentPayload as _EnrichmentPayload,
)
from strata.agents.debt_enrichment import (
    _validate_enrichment_payload as _validate_enrichment_payload,
)
from strata.agents.debt_findings import (
    _build_finding,
    _build_signal_set,
    _confidence_for_signals,
    _finding_created_at,
    _severity_for_score,
)
from strata.agents.debt_generation import (
    _build_generated_finding as _build_generated_finding,
)
from strata.agents.debt_generation import (
    _build_generation_request as _build_generation_request,
)
from strata.agents.debt_generation import (
    _build_generation_slice as _build_generation_slice,
)
from strata.agents.debt_generation import (
    _collect_neighbor_node_ids as _collect_neighbor_node_ids,
)
from strata.agents.debt_generation import (
    _GeneratedEvidencePayload as _GeneratedEvidencePayload,
)
from strata.agents.debt_generation import (
    _GeneratedFindingPayload as _GeneratedFindingPayload,
)
from strata.agents.debt_generation import (
    _GeneratedRecommendationPayload as _GeneratedRecommendationPayload,
)
from strata.agents.debt_generation import (
    _node_reference_from_graph as _node_reference_from_graph,
)
from strata.agents.debt_generation import (
    _validate_generated_evidence as _validate_generated_evidence,
)
from strata.agents.debt_generation import (
    _validate_generated_findings_payload as _validate_generated_findings_payload,
)
from strata.agents.debt_generation import (
    _validate_generated_recommendations as _validate_generated_recommendations,
)
from strata.agents.debt_metrics import (
    _collect_file_metrics,
    _is_test_file,
)
from strata.agents.debt_signals import (
    calculate_weighted_debt_score,
)
from strata.agents.hybrid import (
    HybridAgent,
)
from strata.config.models import StrataConfig
from strata.core.findings import Finding
from strata.graph.models import GraphEdge, GraphNode
from strata.graph.store import GraphStore
from strata.llm.client import LLMClient


@dataclass(frozen=True, slots=True)
class DebtFindingRecord:
    """A ranked finding plus the computed debt score used for ordering."""

    finding: Finding
    risk_score: float
    system_importance_score: float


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
        weighted = calculate_weighted_debt_score(
            signals, weights=config.agents.debt.weights)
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


def _edge_sort_key(
    edge: GraphEdge,
) -> tuple[str, str, str, tuple[str, ...]]:
    return (
        edge.edge_type,
        edge.source_id,
        edge.target_id,
        edge.key_parts,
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
        incident_timestamps.append(datetime.fromisoformat(
            timestamp_value.replace("Z", "+00:00")))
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
