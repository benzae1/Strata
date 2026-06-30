"""Tests for the ownership-weighted technical debt agent."""

from __future__ import annotations

from pathlib import Path

from strata.agents import OwnershipWeightedDebtAgent
from strata.config.models import (
    AgentsConfig,
    DebtAgentConfig,
    DebtThresholdsConfig,
    DebtWeightsConfig,
    ExtractorsConfig,
    StrataConfig,
    SystemConfig,
    TeamConfig,
)
from strata.core.graph import GraphEdgeMutation, GraphMutationBatch, GraphNodeMutation
from strata.core.references import GraphEdgeReference, GraphNodeReference
from strata.graph import InMemoryGraphStore


def test_debt_agent_produces_ranked_high_risk_file_finding() -> None:
    store = _build_fixture_store()
    agent = OwnershipWeightedDebtAgent()

    findings = agent.run(graph_store=store, config=_sample_config())

    assert findings
    assert findings[0].severity.value in {
        "high",
        "critical",
    }
    assert findings[0].title.startswith("billing/payment_rules.py")
    assert "high churn" in findings[0].summary
    assert "ownership is weak" in findings[0].summary


def test_debt_agent_emits_no_finding_below_threshold() -> None:
    store = _build_fixture_store()
    config = _sample_config(
        medium_risk=0.95,
        high_risk=0.99,
    )

    findings = OwnershipWeightedDebtAgent().run(graph_store=store, config=config)

    assert findings == ()


def test_debt_agent_evidence_chain_contains_structured_signal_evidence() -> None:
    store = _build_fixture_store()

    finding = OwnershipWeightedDebtAgent().run(graph_store=store, config=_sample_config())[0]

    evidence_labels = {item.label for item in finding.evidence}
    assert {
        "Weighted debt score",
        "Structural complexity",
        "Recent churn",
        "Ownership concentration",
        "Nearby tests",
        "Incident correlation",
        "Service importance",
    } <= evidence_labels


def test_debt_agent_is_deterministic_for_same_graph_input() -> None:
    left_store = _build_fixture_store()
    right_store = _build_fixture_store()
    agent = OwnershipWeightedDebtAgent()

    left = agent.run(graph_store=left_store, config=_sample_config())
    right = agent.run(graph_store=right_store, config=_sample_config())

    assert left == right


def _sample_config(
    *,
    medium_risk: float = 0.5,
    high_risk: float = 0.55,
) -> StrataConfig:
    return StrataConfig(
        system=SystemConfig(name="demo-commerce"),
        repositories=(),
        services=(),
        teams=(TeamConfig(team_id="payments", name="Payments Team"),),
        capabilities=(),
        incidents=(),
        agents=AgentsConfig(
            debt=DebtAgentConfig(
                enabled=True,
                thresholds=DebtThresholdsConfig(
                    high_risk=high_risk,
                    medium_risk=medium_risk,
                ),
                weights=DebtWeightsConfig(),
            )
        ),
        config_path=Path("strata.yml"),
        extractors=ExtractorsConfig(),
    )


def _build_fixture_store() -> InMemoryGraphStore:
    store = InMemoryGraphStore()
    store.apply_mutations(
        GraphMutationBatch(
            batch_name="fixture",
            node_mutations=(
                _node_mutation(
                    "repo:billing-service",
                    "Repository",
                    name="billing-service",
                    path="/workspace/billing-service",
                ),
                _node_mutation(
                    "service:billing",
                    "Service",
                    name="Billing Service",
                ),
                _node_mutation(
                    "capability:payments",
                    "Capability",
                    name="Payments",
                ),
                _node_mutation(
                    "file:billing-service:billing/payment_rules.py",
                    "File",
                    repository_id="repo:billing-service",
                    path="billing/payment_rules.py",
                    line_count="420",
                    churn_commit_count="8",
                    churn_window_days="30",
                ),
                _node_mutation(
                    "file:billing-service:billing/helpers.py",
                    "File",
                    repository_id="repo:billing-service",
                    path="billing/helpers.py",
                    line_count="40",
                    churn_commit_count="1",
                    churn_window_days="30",
                ),
                _node_mutation(
                    "module:billing-service:billing/payment_rules",
                    "Module",
                    repository_id="repo:billing-service",
                    file_id="file:billing-service:billing/payment_rules.py",
                    module_path="billing.payment_rules",
                ),
                _node_mutation(
                    "function:billing-service:billing/payment_rules.py:load-rules",
                    "Function",
                ),
                _node_mutation(
                    "function:billing-service:billing/payment_rules.py:apply-rules",
                    "Function",
                ),
                _node_mutation(
                    "function:billing-service:billing/payment_rules.py:retry-failed",
                    "Function",
                ),
                _node_mutation(
                    "class:billing-service:billing/payment_rules.py:payment-rule-engine",
                    "Class",
                ),
                _node_mutation(
                    "commit:billing-service:a1",
                    "Commit",
                    repository_id="repo:billing-service",
                    sha="a1",
                    authored_at="2026-06-01T00:00:00+00:00",
                ),
                _node_mutation(
                    "commit:billing-service:a2",
                    "Commit",
                    repository_id="repo:billing-service",
                    sha="a2",
                    authored_at="2026-06-05T00:00:00+00:00",
                ),
                _node_mutation(
                    "commit:billing-service:a3",
                    "Commit",
                    repository_id="repo:billing-service",
                    sha="a3",
                    authored_at="2026-06-09T00:00:00+00:00",
                ),
                _node_mutation(
                    "commit:billing-service:b1",
                    "Commit",
                    repository_id="repo:billing-service",
                    sha="b1",
                    authored_at="2026-06-11T00:00:00+00:00",
                ),
                _node_mutation(
                    "commit:billing-service:b2",
                    "Commit",
                    repository_id="repo:billing-service",
                    sha="b2",
                    authored_at="2026-06-15T00:00:00+00:00",
                ),
                _node_mutation(
                    "commit:billing-service:b3",
                    "Commit",
                    repository_id="repo:billing-service",
                    sha="b3",
                    authored_at="2026-06-18T00:00:00+00:00",
                ),
                _node_mutation(
                    "engineer:alice@example.com",
                    "Engineer",
                    email="alice@example.com",
                ),
                _node_mutation(
                    "engineer:bob@example.com",
                    "Engineer",
                    email="bob@example.com",
                ),
                _node_mutation(
                    "incident:inc-1",
                    "Incident",
                    incident_id="INC-1",
                    severity="high",
                    status="resolved",
                    summary="Payment incident one",
                    tags="payments",
                    timestamp="2026-06-20T00:00:00Z",
                    title="Incident One",
                ),
                _node_mutation(
                    "incident:inc-2",
                    "Incident",
                    incident_id="INC-2",
                    severity="high",
                    status="resolved",
                    summary="Payment incident two",
                    tags="payments",
                    timestamp="2026-06-25T00:00:00Z",
                    title="Incident Two",
                ),
            ),
            edge_mutations=(
                _edge_mutation(
                    "IMPLEMENTS",
                    "repo:billing-service",
                    "Repository",
                    "service:billing",
                    "Service",
                ),
                _edge_mutation(
                    "IMPLEMENTS",
                    "service:billing",
                    "Service",
                    "capability:payments",
                    "Capability",
                ),
                _edge_mutation(
                    "CONTAINS",
                    "repo:billing-service",
                    "Repository",
                    "file:billing-service:billing/payment_rules.py",
                    "File",
                ),
                _edge_mutation(
                    "CONTAINS",
                    "repo:billing-service",
                    "Repository",
                    "file:billing-service:billing/helpers.py",
                    "File",
                ),
                _edge_mutation(
                    "CONTAINS",
                    "file:billing-service:billing/payment_rules.py",
                    "File",
                    "module:billing-service:billing/payment_rules",
                    "Module",
                ),
                _edge_mutation(
                    "CONTAINS",
                    "module:billing-service:billing/payment_rules",
                    "Module",
                    "function:billing-service:billing/payment_rules.py:load-rules",
                    "Function",
                ),
                _edge_mutation(
                    "CONTAINS",
                    "module:billing-service:billing/payment_rules",
                    "Module",
                    "function:billing-service:billing/payment_rules.py:apply-rules",
                    "Function",
                ),
                _edge_mutation(
                    "CONTAINS",
                    "module:billing-service:billing/payment_rules",
                    "Module",
                    "function:billing-service:billing/payment_rules.py:retry-failed",
                    "Function",
                ),
                _edge_mutation(
                    "CONTAINS",
                    "module:billing-service:billing/payment_rules",
                    "Module",
                    "class:billing-service:billing/payment_rules.py:payment-rule-engine",
                    "Class",
                ),
                _edge_mutation(
                    "IMPORTS",
                    "module:billing-service:billing/payment_rules",
                    "Module",
                    "module-ref:payments.gateway",
                    "ModuleReference",
                ),
                _edge_mutation(
                    "IMPORTS",
                    "module:billing-service:billing/payment_rules",
                    "Module",
                    "module-ref:payments.retry",
                    "ModuleReference",
                ),
                _edge_mutation(
                    "AUTHORED",
                    "engineer:alice@example.com",
                    "Engineer",
                    "commit:billing-service:a1",
                    "Commit",
                ),
                _edge_mutation(
                    "AUTHORED",
                    "engineer:alice@example.com",
                    "Engineer",
                    "commit:billing-service:a2",
                    "Commit",
                ),
                _edge_mutation(
                    "AUTHORED",
                    "engineer:alice@example.com",
                    "Engineer",
                    "commit:billing-service:a3",
                    "Commit",
                ),
                _edge_mutation(
                    "AUTHORED",
                    "engineer:bob@example.com",
                    "Engineer",
                    "commit:billing-service:b1",
                    "Commit",
                ),
                _edge_mutation(
                    "AUTHORED",
                    "engineer:bob@example.com",
                    "Engineer",
                    "commit:billing-service:b2",
                    "Commit",
                ),
                _edge_mutation(
                    "AUTHORED",
                    "engineer:bob@example.com",
                    "Engineer",
                    "commit:billing-service:b3",
                    "Commit",
                ),
                _edge_mutation(
                    "TOUCHED",
                    "commit:billing-service:a1",
                    "Commit",
                    "file:billing-service:billing/payment_rules.py",
                    "File",
                ),
                _edge_mutation(
                    "TOUCHED",
                    "commit:billing-service:a2",
                    "Commit",
                    "file:billing-service:billing/payment_rules.py",
                    "File",
                ),
                _edge_mutation(
                    "TOUCHED",
                    "commit:billing-service:a3",
                    "Commit",
                    "file:billing-service:billing/payment_rules.py",
                    "File",
                ),
                _edge_mutation(
                    "TOUCHED",
                    "commit:billing-service:b1",
                    "Commit",
                    "file:billing-service:billing/payment_rules.py",
                    "File",
                ),
                _edge_mutation(
                    "TOUCHED",
                    "commit:billing-service:b2",
                    "Commit",
                    "file:billing-service:billing/payment_rules.py",
                    "File",
                ),
                _edge_mutation(
                    "TOUCHED",
                    "commit:billing-service:b3",
                    "Commit",
                    "file:billing-service:billing/payment_rules.py",
                    "File",
                ),
                _edge_mutation(
                    "RELATED_TO_INCIDENT",
                    "incident:inc-1",
                    "Incident",
                    "file:billing-service:billing/payment_rules.py",
                    "File",
                ),
                _edge_mutation(
                    "RELATED_TO_INCIDENT",
                    "incident:inc-2",
                    "Incident",
                    "service:billing",
                    "Service",
                ),
            ),
        )
    )
    return store


def _node_mutation(node_id: str, node_type: str, **properties: str) -> GraphNodeMutation:
    return GraphNodeMutation(
        node=GraphNodeReference(node_id=node_id, node_type=node_type, labels=(node_type,)),
        properties=properties,
    )


def _edge_mutation(
    edge_type: str,
    source_id: str,
    source_type: str,
    target_id: str,
    target_type: str,
) -> GraphEdgeMutation:
    return GraphEdgeMutation(
        edge=GraphEdgeReference(
            edge_type=edge_type,
            source=GraphNodeReference(
                node_id=source_id,
                node_type=source_type,
                labels=(source_type,),
            ),
            target=GraphNodeReference(
                node_id=target_id,
                node_type=target_type,
                labels=(target_type,),
            ),
        )
    )
