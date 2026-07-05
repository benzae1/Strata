"""Tests for the UI helper CLI/service loader."""

from __future__ import annotations

from pathlib import Path

from strata.config import DEFAULT_CONFIG_YAML
from strata.core.findings import EvidenceItem, Finding, Recommendation, Severity
from strata.core.references import GraphNodeReference
from strata.graph import LocalFindingStore
from strata.ui.serve import build_preloaded_service


def test_build_preloaded_service_loads_graph_and_findings(tmp_path: Path) -> None:
    config_path = tmp_path / "strata.yml"
    config_path.write_text(DEFAULT_CONFIG_YAML, encoding="utf-8")
    findings_path = tmp_path / "findings.json"
    finding = _sample_finding()
    LocalFindingStore(findings_path).save_findings((finding,))

    service = build_preloaded_service(
        config_path=config_path,
        findings_store_path=findings_path,
    )

    assert service.graph_store.get_node("service:billing") is not None
    assert service.findings_store.get_finding(finding.finding_id) is not None


def _sample_finding() -> Finding:
    file_node = GraphNodeReference(
        node_id="file:billing-service:billing/payment_rules.py",
        node_type="File",
    )
    return Finding.create(
        agent_name="debt",
        title="billing/payment_rules.py is high-risk technical debt",
        severity=Severity.HIGH,
        confidence=0.9,
        affected_nodes=(file_node,),
        summary="Test fixture finding for the UI helper.",
        evidence=(
            EvidenceItem(
                evidence_type="churn",
                label="Recent churn",
                value="8 commits in 30 days",
                source_node_id=file_node.node_id,
            ),
        ),
        recommendations=(
            Recommendation(
                summary="Split payment rules logic",
                action="Extract the retry path and add focused regression tests.",
                priority="high",
            ),
        ),
    )
