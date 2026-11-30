"""Ownership-weighted technical debt agent implementation."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass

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
from strata.core.languages import is_source_path
from strata.graph.models import GraphNode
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
            node
            for node in graph_store.list_nodes(node_type="File")
            if is_source_path(node.properties.get("path", "")) and not _is_test_file(node)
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
        except Exception as exc:
            self.report_llm_failure("enrichment", exc)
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
        if not graph_slice.file_findings:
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
        except Exception as exc:
            self.report_llm_failure("generation", exc)
            return ()

        occurrences: Counter[tuple[str, ...]] = Counter()
        generated_findings: list[Finding] = []
        for generated_payload in generated_payloads:
            node_key = tuple(sorted(generated_payload.affected_node_ids))
            finding = _build_generated_finding(
                generated_payload,
                allowed_node_ids=graph_slice.allowed_node_ids,
                model_id=response.model_id,
                prompt_version=llm_config.prompt_version,
                confidence_cap=agent_llm.confidence_cap,
                graph_context=graph_context,
                occurrence=occurrences[node_key],
            )
            if finding is not None:
                occurrences[node_key] += 1
                generated_findings.append(finding)
        return tuple(generated_findings)
