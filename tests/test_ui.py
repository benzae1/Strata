"""Tests for the server-rendered Strata UI."""

from __future__ import annotations

from datetime import UTC, datetime
from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient

from strata.api.app import create_app
from strata.api.services import ApiService, MissingFindingError
from strata.core.findings import EvidenceItem, Finding, Recommendation, Severity
from strata.core.references import GraphNodeReference
from strata.graph.models import GraphStats
from strata.graph import AgentRunRecord


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

_NODE_REF = GraphNodeReference(
    node_id="file:billing-service:billing/payment_rules.py",
    node_type="File",
    labels=("File",),
)

_EVIDENCE = EvidenceItem(
    evidence_type="churn",
    label="High churn",
    value="42 commits in 90 days",
    source_node_id="file:billing-service:billing/payment_rules.py",
)
_PROVENANCE = EvidenceItem(
    evidence_type="provenance",
    label="Finding provenance",
    value="llm-verified",
    source_data="model=gpt-5-mini;prompt_version=2026-07-security-v1",
)
_REASONING = EvidenceItem(
    evidence_type="verification-reasoning",
    label="Verification reasoning",
    value="lines 10-14",
    source_node_id="file:billing-service:billing/payment_rules.py",
    explanation="The supplied slice shows the risky path is reachable.",
)
_STATUS = EvidenceItem(
    evidence_type="verification-status",
    label="Verification status",
    value="confirmed",
    source_node_id="file:billing-service:billing/payment_rules.py",
)

_RECOMMENDATION = Recommendation(
    summary="Reduce complexity",
    action="Break up payment_rules.py into smaller modules",
    priority="high",
)


def _make_finding(
    *,
    title: str = "High-risk debt: payment_rules.py",
    severity: Severity = Severity.HIGH,
    confidence: float = 0.85,
    include_llm_details: bool = False,
) -> Finding:
    evidence = (_EVIDENCE,)
    recommendations = (_RECOMMENDATION,)
    if include_llm_details:
        evidence = evidence + (_REASONING, _STATUS, _PROVENANCE)
        recommendations = recommendations + (
            Recommendation(
                summary="Use a safer parser",
                action="Replace pickle handling with JSON parsing.",
                priority="high",
            ),
        )
    return Finding.create(
        agent_name="debt",
        title=title,
        severity=severity,
        confidence=confidence,
        affected_nodes=(_NODE_REF,),
        summary="payment_rules.py shows high churn and weak ownership.",
        evidence=evidence,
        recommendations=recommendations,
        created_at=datetime(2026, 1, 15, 10, 30, tzinfo=UTC),
    )


def _mock_service(
    *,
    findings: tuple[Finding, ...] = (),
    agent_runs: tuple[AgentRunRecord, ...] = (),
    stats: GraphStats | None = None,
) -> MagicMock:
    mock = MagicMock(spec=ApiService)
    mock.list_findings.return_value = findings
    mock.list_agent_runs.return_value = agent_runs
    mock.graph_stats.return_value = stats or GraphStats(
        node_count=12,
        edge_count=8,
        node_counts_by_type={"File": 5, "Team": 1, "Service": 1},
        edge_counts_by_type={"OWNS": 3, "CONTAINS": 5},
    )
    return mock


def _client(service: ApiService) -> TestClient:
    return TestClient(create_app(service=service))


# ---------------------------------------------------------------------------
# Findings list tests
# ---------------------------------------------------------------------------


def test_findings_list_renders_findings() -> None:
    finding = _make_finding()
    client = _client(_mock_service(findings=(finding,)))

    resp = client.get("/ui/")

    assert resp.status_code == 200
    assert "High-risk debt: payment_rules.py" in resp.text
    assert "high" in resp.text
    assert "debt" in resp.text


def test_findings_list_shows_confidence_percentage() -> None:
    finding = _make_finding(confidence=0.85)
    client = _client(_mock_service(findings=(finding,)))

    resp = client.get("/ui/")

    assert "85%" in resp.text


def test_findings_list_links_to_detail() -> None:
    finding = _make_finding()
    client = _client(_mock_service(findings=(finding,)))

    resp = client.get("/ui/")

    assert f"/ui/findings/{finding.finding_id}" in resp.text


def test_findings_list_shows_provenance_badge() -> None:
    finding = _make_finding(include_llm_details=True)
    client = _client(_mock_service(findings=(finding,)))

    resp = client.get("/ui/")

    assert "llm-verified" in resp.text


def test_findings_list_empty_state() -> None:
    client = _client(_mock_service(findings=()))

    resp = client.get("/ui/")

    assert resp.status_code == 200
    assert "No findings" in resp.text


def test_findings_list_shows_zero_finding_agent_run() -> None:
    client = _client(
        _mock_service(
            findings=(),
            agent_runs=(
                AgentRunRecord(
                    agent_name="security",
                    findings_count=0,
                    updated_at=datetime(2026, 1, 15, 11, 0, tzinfo=UTC),
                ),
            ),
        )
    )

    resp = client.get("/ui/")

    assert resp.status_code == 200
    assert "Agent Runs" in resp.text
    assert "security" in resp.text
    assert "0 findings" in resp.text


def test_findings_list_sorts_by_severity() -> None:
    low = _make_finding(title="Low risk", severity=Severity.LOW, confidence=0.9)
    critical = _make_finding(title="Critical risk", severity=Severity.CRITICAL, confidence=0.9)
    high = _make_finding(title="High risk", severity=Severity.HIGH, confidence=0.9)
    client = _client(_mock_service(findings=(low, critical, high)))

    resp = client.get("/ui/")

    pos_critical = resp.text.index("Critical risk")
    pos_high = resp.text.index("High risk")
    pos_low = resp.text.index("Low risk")
    assert pos_critical < pos_high < pos_low


# ---------------------------------------------------------------------------
# Finding detail tests
# ---------------------------------------------------------------------------


def test_finding_detail_renders_title_and_severity() -> None:
    finding = _make_finding()
    mock = _mock_service(findings=(finding,))
    mock.get_finding.return_value = finding
    client = _client(mock)

    resp = client.get(f"/ui/findings/{finding.finding_id}")

    assert resp.status_code == 200
    assert "High-risk debt: payment_rules.py" in resp.text
    assert "high" in resp.text


def test_finding_detail_shows_summary() -> None:
    finding = _make_finding()
    mock = _mock_service(findings=(finding,))
    mock.get_finding.return_value = finding
    client = _client(mock)

    resp = client.get(f"/ui/findings/{finding.finding_id}")

    assert "payment_rules.py shows high churn" in resp.text


def test_finding_detail_shows_evidence_chain() -> None:
    finding = _make_finding()
    mock = _mock_service(findings=(finding,))
    mock.get_finding.return_value = finding
    client = _client(mock)

    resp = client.get(f"/ui/findings/{finding.finding_id}")

    assert "High churn" in resp.text
    assert "42 commits in 90 days" in resp.text
    assert "churn" in resp.text


def test_finding_detail_shows_affected_nodes() -> None:
    finding = _make_finding()
    mock = _mock_service(findings=(finding,))
    mock.get_finding.return_value = finding
    client = _client(mock)

    resp = client.get(f"/ui/findings/{finding.finding_id}")

    assert "file:billing-service:billing/payment_rules.py" in resp.text
    assert "File" in resp.text


def test_finding_detail_shows_recommendations() -> None:
    finding = _make_finding()
    mock = _mock_service(findings=(finding,))
    mock.get_finding.return_value = finding
    client = _client(mock)

    resp = client.get(f"/ui/findings/{finding.finding_id}")

    assert "Reduce complexity" in resp.text
    assert "Break up payment_rules.py" in resp.text


def test_finding_detail_shows_provenance_reasoning_and_fix() -> None:
    finding = _make_finding(include_llm_details=True)
    mock = _mock_service(findings=(finding,))
    mock.get_finding.return_value = finding
    client = _client(mock)

    resp = client.get(f"/ui/findings/{finding.finding_id}")

    assert "llm-verified" in resp.text
    assert "Verified finding" in resp.text
    assert "LLM Reasoning" in resp.text
    assert "The supplied slice shows the risky path is reachable." in resp.text
    assert "Replace pickle handling with JSON parsing." in resp.text


def test_finding_detail_not_found_returns_404() -> None:
    mock = _mock_service()
    mock.get_finding.side_effect = MissingFindingError("not found")
    client = _client(mock)

    resp = client.get("/ui/findings/finding:debt:nonexistent")

    assert resp.status_code == 404
    assert "Not found" in resp.text


# ---------------------------------------------------------------------------
# Graph stats tests
# ---------------------------------------------------------------------------


def test_graph_stats_shows_counts() -> None:
    client = _client(_mock_service())

    resp = client.get("/ui/graph")

    assert resp.status_code == 200
    assert "12" in resp.text   # node_count
    assert "8" in resp.text    # edge_count


def test_graph_stats_shows_type_breakdown() -> None:
    client = _client(_mock_service())

    resp = client.get("/ui/graph")

    assert "File" in resp.text
    assert "Team" in resp.text
    assert "OWNS" in resp.text
    assert "CONTAINS" in resp.text


def test_graph_stats_empty_graph() -> None:
    mock = _mock_service(stats=GraphStats(node_count=0, edge_count=0))
    client = _client(mock)

    resp = client.get("/ui/graph")

    assert resp.status_code == 200
    assert "No nodes" in resp.text
    assert "No edges" in resp.text


# ---------------------------------------------------------------------------
# API error state tests
# ---------------------------------------------------------------------------


def test_findings_list_api_error_propagates() -> None:
    mock = MagicMock(spec=ApiService)
    mock.list_findings.side_effect = RuntimeError("store unavailable")
    client = _client(mock)

    with pytest.raises(RuntimeError, match="store unavailable"):
        client.get("/ui/")


def test_graph_stats_api_error_propagates() -> None:
    mock = MagicMock(spec=ApiService)
    mock.graph_stats.side_effect = RuntimeError("db error")
    client = _client(mock)

    with pytest.raises(RuntimeError, match="db error"):
        client.get("/ui/graph")
