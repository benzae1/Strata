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
    assert store.list_agent_runs() == ()


def test_local_finding_store_merges_one_agent_without_overwriting_others(
    tmp_path: Path,
) -> None:
    store = LocalFindingStore(tmp_path / "findings.json")
    debt_finding = _sample_finding()
    security_finding = Finding.create(
        agent_name="security",
        title="Security review candidate",
        severity=Severity.LOW,
        confidence=0.4,
        affected_nodes=debt_finding.affected_nodes,
        summary="A security candidate exists for manual review.",
        evidence=(
            EvidenceItem(
                evidence_type="verification-status",
                label="Verification status",
                value="unverified",
                source_node_id=debt_finding.affected_nodes[0].node_id,
            ),
        ),
        recommendations=(
            Recommendation(
                summary="Inspect the risky path",
                action="Review the surrounding permission checks.",
                priority="medium",
            ),
        ),
    )
    updated_debt_finding = Finding(
        finding_id=debt_finding.finding_id,
        agent_name=debt_finding.agent_name,
        title=debt_finding.title,
        severity=debt_finding.severity,
        confidence=debt_finding.confidence,
        affected_nodes=debt_finding.affected_nodes,
        summary="The debt finding was refreshed.",
        evidence=debt_finding.evidence,
        recommendations=debt_finding.recommendations,
        created_at=debt_finding.created_at,
    )

    store.save_findings((debt_finding, security_finding))
    store.save_agent_findings("debt", (updated_debt_finding,))

    loaded = store.list_findings()

    assert {finding.agent_name for finding in loaded} == {"debt", "security"}
    assert store.get_finding(debt_finding.finding_id) == updated_debt_finding
    assert store.get_finding(security_finding.finding_id) == security_finding


def test_local_finding_store_clears_one_agent_when_new_result_set_is_empty(
    tmp_path: Path,
) -> None:
    store = LocalFindingStore(tmp_path / "findings.json")
    debt_finding = _sample_finding()
    security_finding = Finding.create(
        agent_name="security",
        title="Security review candidate",
        severity=Severity.LOW,
        confidence=0.4,
        affected_nodes=debt_finding.affected_nodes,
        summary="A security candidate exists for manual review.",
        evidence=(
            EvidenceItem(
                evidence_type="verification-status",
                label="Verification status",
                value="unverified",
                source_node_id=debt_finding.affected_nodes[0].node_id,
            ),
        ),
        recommendations=(
            Recommendation(
                summary="Inspect the risky path",
                action="Review the surrounding permission checks.",
                priority="medium",
            ),
        ),
    )

    store.save_findings((debt_finding, security_finding))
    store.save_agent_findings("security", ())

    loaded = store.list_findings()

    assert loaded == (debt_finding,)
    agent_runs = {record.agent_name: record.findings_count for record in store.list_agent_runs()}
    assert agent_runs == {"security": 0}


def test_local_finding_store_records_agent_run_counts(tmp_path: Path) -> None:
    store = LocalFindingStore(tmp_path / "findings.json")
    debt_finding = _sample_finding()

    store.save_agent_findings("debt", (debt_finding,))

    agent_runs = store.list_agent_runs()

    assert len(agent_runs) == 1
    assert agent_runs[0].agent_name == "debt"
    assert agent_runs[0].findings_count == 1
