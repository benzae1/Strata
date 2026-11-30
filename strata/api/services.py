"""Service layer for Strata's FastAPI routes."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from strata.application.contracts import Runtime
from strata.application.models import AgentRunResult, RunStatus
from strata.application.runtime import StrataRuntime
from strata.core.findings import Finding
from strata.graph import (
    AgentRunRecord,
    IngestionSummary,
    InMemoryGraphStore,
)
from strata.graph.models import (
    EdgeQuery,
    GraphEdge,
    GraphNode,
    GraphPage,
    GraphStats,
    NodeQuery,
    PropertyPredicate,
)
from strata.persistence.local_store import LocalFindingStore


class MissingNodeError(Exception):
    """Raised when a requested graph node does not exist."""


class MissingFindingError(Exception):
    """Raised when a requested finding does not exist."""


@dataclass(slots=True)
class ApiService:
    """Encapsulate API-facing operations over graph and finding data."""

    graph_store: InMemoryGraphStore
    findings_store: LocalFindingStore
    runtime_factory: Callable[..., Runtime] = StrataRuntime

    def health(self) -> dict[str, str]:
        """Return a simple health status."""

        return {"status": "ok"}

    def graph_stats(self) -> GraphStats:
        """Return the current graph statistics."""

        return self.graph_store.graph_stats()

    def list_findings(self) -> tuple[Finding, ...]:
        """Return all persisted findings."""

        return self.findings_store.list_findings()

    def list_agent_runs(self) -> tuple[AgentRunRecord, ...]:
        """Return the latest per-agent run summaries from the findings store."""

        return self.findings_store.list_agent_runs()

    def get_finding(self, finding_id: str) -> Finding:
        """Return a single finding or raise when missing."""

        finding = self.findings_store.get_finding(finding_id)
        if finding is None:
            raise MissingFindingError(f"Finding not found: {finding_id}")
        return finding

    def get_node(self, node_id: str) -> GraphNode:
        """Return a single graph node or raise when missing."""

        node = self.graph_store.get_node(node_id)
        if node is None:
            raise MissingNodeError(f"Node not found: {node_id}")
        return node

    def get_neighbors(self, node_id: str) -> tuple[GraphNode, ...]:
        """Return outward neighbors for a node or raise when the node is missing."""

        self.get_node(node_id)
        return tuple(self.graph_store.get_neighbors(node_id))

    def query_nodes(
        self,
        *,
        node_type: str | None,
        property_key: str | None,
        property_value: str | None,
        limit: int,
        cursor: str | None,
    ) -> GraphPage:
        predicates = _predicates(property_key, property_value)
        return self.graph_store.query_nodes(
            NodeQuery(node_type=node_type, properties=predicates, limit=limit, cursor=cursor)
        )

    def query_edges(
        self,
        *,
        edge_type: str | None,
        source_id: str | None,
        target_id: str | None,
        property_key: str | None,
        property_value: str | None,
        limit: int,
        cursor: str | None,
    ) -> GraphPage:
        predicates = _predicates(property_key, property_value)
        return self.graph_store.query_edges(
            EdgeQuery(
                edge_type=edge_type,
                source_id=source_id,
                target_id=target_id,
                properties=predicates,
                limit=limit,
                cursor=cursor,
            )
        )

    def ingest(
        self, config_path: Path, *, full: bool = False, explain_plan: bool = False
    ) -> IngestionSummary:
        """Run ingestion and replace the current in-memory graph snapshot."""

        new_store = InMemoryGraphStore()
        runtime = self.runtime_factory(graph_store=new_store)
        summary = runtime.ingest(config_path, full=full, explain_plan=explain_plan)
        self.graph_store = new_store
        return summary

    def run_debt_agent(
        self,
        *,
        config_path: Path,
        findings_store_path: Path,
        use_llm: bool | None = None,
    ) -> AgentRunResult | tuple[Finding, ...]:
        """Run the debt agent against a freshly ingested graph."""

        return self._run_agent(
            agent_name="debt",
            config_path=config_path,
            findings_store_path=findings_store_path,
            use_llm=use_llm,
        )

    def run_security_agent(
        self,
        *,
        config_path: Path,
        findings_store_path: Path,
        use_llm: bool | None = None,
    ) -> AgentRunResult | tuple[Finding, ...]:
        """Run the security agent against a freshly ingested graph."""

        return self._run_agent(
            agent_name="security",
            config_path=config_path,
            findings_store_path=findings_store_path,
            use_llm=use_llm,
        )

    def _run_agent(
        self,
        *,
        agent_name: str,
        config_path: Path,
        findings_store_path: Path,
        use_llm: bool | None = None,
    ) -> AgentRunResult:
        """Run a named registered agent against a freshly ingested graph."""

        new_store = InMemoryGraphStore()
        runtime = self.runtime_factory(graph_store=new_store)
        result = runtime.run_agent(
            agent_name,
            config_path=config_path,
            findings_store_path=findings_store_path,
            use_llm=use_llm,
        )

        if result.status in (RunStatus.COMPLETED, RunStatus.DEGRADED):
            self.graph_store = new_store
            self.findings_store = LocalFindingStore(findings_store_path)
        return result


def build_api_service() -> ApiService:
    """Create the default API service instance."""

    return ApiService(
        graph_store=InMemoryGraphStore(),
        findings_store=LocalFindingStore(Path(".strata") / "findings.json"),
    )


def _predicates(key: str | None, value: str | None) -> tuple[PropertyPredicate, ...]:
    if (key is None) != (value is None):
        raise ValueError("property_key and property_value must be provided together.")
    return () if key is None else (PropertyPredicate(key, value or ""),)


def serialize_stats(stats: GraphStats) -> dict[str, object]:
    """Convert graph stats into a plain serialized structure."""

    return {
        "node_count": stats.node_count,
        "edge_count": stats.edge_count,
        "node_counts_by_type": stats.node_counts_by_type,
        "edge_counts_by_type": stats.edge_counts_by_type,
    }


def serialize_node(node: GraphNode) -> dict[str, object]:
    """Convert a graph node into a plain serialized structure."""

    return {
        "node_id": node.node_id,
        "node_type": node.node_type,
        "labels": list(node.labels),
        "properties": node.properties,
    }


def serialize_edge(edge: GraphEdge) -> dict[str, object]:
    """Convert a graph edge into a plain serialized structure."""

    return {
        "edge_type": edge.edge_type,
        "source_id": edge.source_id,
        "target_id": edge.target_id,
        "key_parts": list(edge.key_parts),
        "properties": edge.properties,
    }


def serialize_finding(finding: Finding) -> dict[str, object]:
    """Convert a finding into a plain serialized structure."""

    return {
        "finding_id": finding.finding_id,
        "agent_name": finding.agent_name,
        "title": finding.title,
        "severity": finding.severity.value,
        "confidence": finding.confidence,
        "provenance": finding_provenance(finding),
        "verification_status": finding_verification_status(finding),
        "affected_node_ids": [node.node_id for node in finding.affected_nodes],
        "summary": finding.summary,
        "evidence": [
            {
                "evidence_type": item.evidence_type,
                "label": item.label,
                "value": item.value,
                "source_node_id": item.source_node_id,
                "source_data": item.source_data,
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
        "created_at": finding.created_at,
    }


def finding_provenance(finding: Finding) -> str:
    """Return the surfaced provenance kind for a finding."""

    provenance_items = [
        item.value for item in finding.evidence if item.evidence_type == "provenance"
    ]
    return provenance_items[-1] if provenance_items else "deterministic"


def finding_verification_status(finding: Finding) -> str | None:
    """Return the explicit verification status, when present."""

    verification_items = [
        item.value for item in finding.evidence if item.evidence_type == "verification-status"
    ]
    if not verification_items:
        return None
    return verification_items[-1]
