"""Tests for finding graph projection and local finding persistence."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

from strata.core.findings import EvidenceItem, Finding, Recommendation, Severity
from strata.core.references import GraphNodeReference
from strata.graph import FindingProjector, InMemoryGraphStore, LocalFindingStore


def _sample_finding() -> Finding:
    file_node = GraphNodeReference(node_id="file:billing-service:src/app.py", node_type="File")
    return Finding.create(
        agent_name="debt",
        title="Billing file has debt",
        severity=Severity.HIGH,
        confidence=0.82,
        affected_nodes=(file_node,),
        summary="The billing file is risky due to churn and incidents.",
        evidence=(
            EvidenceItem(
                evidence_type="churn",
                label="Recent churn",
                value="12 commits in 30 days",
                source_node_id=file_node.node_id,
                explanation="Change frequency stayed elevated throughout the month.",
            ),
        ),
        recommendations=(
            Recommendation(
                summary="Reduce file scope",
                action="Split worker orchestration from request handling.",
                priority="high",
            ),
        ),
    )


def test_finding_graph_projection_persists_finding_evidence_and_recommendations() -> None:
    finding = _sample_finding()
    store = InMemoryGraphStore()

    batch = FindingProjector().project([finding])
    store.apply_mutations(batch)

    assert store.get_node(finding.finding_id) is not None
    assert store.list_nodes(node_type="Evidence")
    assert store.list_nodes(node_type="Recommendation")
    assert any(
        edge.edge_type == "AFFECTS"
        and edge.source_id == finding.finding_id
        and edge.target_id == "file:billing-service:src/app.py"
        for edge in store.list_edges(edge_type="AFFECTS")
    )
    assert any(
        edge.edge_type == "SUPPORTED_BY" and edge.source_id == finding.finding_id
        for edge in store.list_edges(edge_type="SUPPORTED_BY")
    )


def test_local_finding_store_round_trips_structured_findings(tmp_path: Path) -> None:
    store = LocalFindingStore(tmp_path / "findings.json")
    finding = _sample_finding()
    frozen_finding = Finding(
        finding_id=finding.finding_id,
        agent_name=finding.agent_name,
        title=finding.title,
        severity=finding.severity,
        confidence=finding.confidence,
        affected_nodes=finding.affected_nodes,
        summary=finding.summary,
        evidence=finding.evidence,
        recommendations=finding.recommendations,
        created_at=datetime(2026, 6, 30, tzinfo=UTC),
    )

    store.save_findings((frozen_finding,))

    loaded = store.get_finding(frozen_finding.finding_id)

    assert loaded == frozen_finding
