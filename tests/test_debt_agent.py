"""Tests for the ownership-weighted technical debt agent."""

from __future__ import annotations

from pathlib import Path

from strata.agents import OwnershipWeightedDebtAgent
from strata.agents.debt import (
    _build_enrichment_request,
    _build_generation_request,
    _build_generation_slice,
    _GraphDebtContext,
)
from strata.config.models import (
    AgentLLMConfig,
    AgentsConfig,
    DebtAgentConfig,
    DebtThresholdsConfig,
    DebtWeightsConfig,
    ExtractorsConfig,
    LLMConfig,
    StrataConfig,
    SystemConfig,
    TeamConfig,
)
from strata.core.graph import GraphEdgeMutation, GraphMutationBatch, GraphNodeMutation
from strata.core.references import GraphEdgeReference, GraphNodeReference
from strata.graph import InMemoryGraphStore
from strata.llm.client import LLMResponse, LLMTokenUsage
from strata.llm.fake import FakeLLMClient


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


def test_debt_agent_with_llm_disabled_matches_deterministic_output() -> None:
    store = _build_fixture_store()
    baseline_agent = OwnershipWeightedDebtAgent()
    hybrid_agent = OwnershipWeightedDebtAgent(llm=FakeLLMClient())
    config = _sample_config(agent_llm_enabled=False)

    baseline = baseline_agent.analyze(graph_store=store, config=config)
    actual = hybrid_agent.run(graph_store=store, config=config)

    assert actual == baseline


def test_debt_agent_enriches_summary_and_actions_with_fake_llm() -> None:
    store = _build_fixture_store()
    config = _sample_config(agent_llm_enabled=True, top_llm_enabled=True)
    baseline_finding = OwnershipWeightedDebtAgent().analyze(graph_store=store, config=config)[0]
    request = _build_enrichment_request(
        baseline_finding,
        model_id="gpt-5-mini",
        max_tokens=1024,
        prompt_version="2025-07-debt-enrich-v1",
    )
    llm = FakeLLMClient()
    llm.add_response(
        request,
        LLMResponse(
            text="Structured rewrite",
            model_id="gpt-5-mini",
            token_usage=LLMTokenUsage(input_tokens=120, output_tokens=45, total_tokens=165),
            structured_payload={
                "summary": (
                    "billing/payment_rules.py is high-risk debt because recent churn, "
                    "split ownership, thin tests, and linked incidents keep change risk elevated."
                ),
                "recommendation_actions": [
                    "Add focused regression tests around the highest-risk payment"
                    " rules before refactoring.",
                    "Assign a primary owner and review the recent change history "
                    "with the main contributors.",
                    "Split the module along high-change decision paths so retries"
                    " and rule evaluation evolve independently.",
                    "Turn the linked incidents into regression coverage and "
                    "harden the most failure-prone branch.",
                ],
            },
        ),
    )

    finding = OwnershipWeightedDebtAgent(llm=llm).run(graph_store=store, config=config)[0]

    assert finding.finding_id == baseline_finding.finding_id
    assert finding.severity == baseline_finding.severity
    assert finding.confidence == baseline_finding.confidence
    assert finding.affected_nodes == baseline_finding.affected_nodes
    assert finding.summary.startswith(
        "billing/payment_rules.py is high-risk debt because recent churn"
    )
    assert finding.recommendations != baseline_finding.recommendations
    assert tuple(item.value for item in finding.evidence)[-1] == "llm-enriched"
    assert (
        finding.evidence[-1].source_data == "model=gpt-5-mini;prompt_version=2025-07-debt-enrich-v1"
    )


def test_debt_agent_llm_failure_falls_back_to_deterministic_prose() -> None:
    store = _build_fixture_store()
    config = _sample_config(agent_llm_enabled=True, top_llm_enabled=True)
    baseline = OwnershipWeightedDebtAgent().analyze(graph_store=store, config=config)

    findings = OwnershipWeightedDebtAgent(llm=FakeLLMClient()).run(graph_store=store, config=config)

    assert findings == baseline


def test_debt_agent_returns_deterministic_and_generated_findings_in_one_batch() -> None:
    store = _build_fixture_store()
    config = _sample_config(
        agent_llm_enabled=True,
        top_llm_enabled=True,
        confidence_cap=0.6,
        max_findings=2,
    )
    request = _generation_request_for(store=store, config=config)
    llm = FakeLLMClient()
    llm.add_response(
        request,
        LLMResponse(
            text="Generated cluster finding",
            model_id="gpt-5-mini",
            token_usage=LLMTokenUsage(input_tokens=140, output_tokens=60, total_tokens=200),
            structured_payload={
                "findings": [
                    {
                        "title": "Billing debt is concentrated in one fragile service path",
                        "severity": "high",
                        "confidence": 0.92,
                        "affected_node_ids": [
                            "file:billing-service:billing/payment_rules.py",
                            "service:billing",
                        ],
                        "summary": (
                            "The billing service concentrates recent churn, incident pressure, "
                            "and structurally complex payment logic in one change-prone path."
                        ),
                        "evidence": [
                            {
                                "evidence_type": "cluster",
                                "label": "Shared service path",
                                "value": (
                                    "Payment rules and incident-linked service share "
                                    "one critical path."
                                ),
                                "source_node_id": "service:billing",
                            }
                        ],
                        "recommendations": [
                            {
                                "summary": "Reduce service-path coupling",
                                "action": (
                                    "Split payment-rule orchestration from incident-"
                                    "prone branch handling and assign focused "
                                    "ownership."
                                ),
                                "priority": "high",
                            }
                        ],
                    }
                ]
            },
        ),
    )

    findings = OwnershipWeightedDebtAgent(llm=llm).run(graph_store=store, config=config)

    assert len(findings) >= 2
    deterministic = findings[:-1]
    generated = findings[-1]
    assert all(finding.agent_name == "debt" for finding in deterministic)
    assert generated.title == "Billing debt is concentrated in one fragile service path"
    assert generated.confidence == 0.6
    assert generated.evidence[-1].value == "llm-generated"
    assert findings[0].finding_id != generated.finding_id


def test_debt_agent_drops_generated_finding_with_ungrounded_node() -> None:
    store = _build_fixture_store()
    config = _sample_config(agent_llm_enabled=True, top_llm_enabled=True)
    request = _generation_request_for(store=store, config=config)
    llm = FakeLLMClient()
    llm.add_response(
        request,
        LLMResponse(
            text="Generated cluster finding",
            model_id="gpt-5-mini",
            token_usage=LLMTokenUsage(input_tokens=140, output_tokens=60, total_tokens=200),
            structured_payload={
                "findings": [
                    {
                        "title": "Ungrounded theme",
                        "severity": "medium",
                        "confidence": 0.5,
                        "affected_node_ids": ["file:billing-service:billing/payment_rules.py"],
                        "summary": "This cites an unsupported node in evidence.",
                        "evidence": [
                            {
                                "evidence_type": "cluster",
                                "label": "Unknown support",
                                "value": "References a node outside the supplied slice.",
                                "source_node_id": "service:unknown",
                            }
                        ],
                        "recommendations": [
                            {
                                "summary": "Ignore invalid theme",
                                "action": "This should be dropped by grounding enforcement.",
                                "priority": "low",
                            }
                        ],
                    }
                ]
            },
        ),
    )

    findings = OwnershipWeightedDebtAgent(llm=llm).run(graph_store=store, config=config)
    baseline = OwnershipWeightedDebtAgent().analyze(graph_store=store, config=config)

    assert findings == baseline


def test_generated_debt_finding_ids_are_stable_for_same_slice() -> None:
    store = _build_fixture_store()
    config = _sample_config(
        agent_llm_enabled=True,
        top_llm_enabled=True,
        max_findings=2,
    )
    request = _generation_request_for(store=store, config=config)
    response = LLMResponse(
        text="Generated cluster finding",
        model_id="gpt-5-mini",
        token_usage=LLMTokenUsage(input_tokens=140, output_tokens=60, total_tokens=200),
        structured_payload={
            "findings": [
                {
                    "title": "Stable generated theme",
                    "severity": "high",
                    "confidence": 0.55,
                    "affected_node_ids": [
                        "file:billing-service:billing/payment_rules.py",
                    ],
                    "summary": "A stable cluster theme for the same bounded slice.",
                    "evidence": [
                        {
                            "evidence_type": "cluster",
                            "label": "Repeated signal",
                            "value": "The same file remains the top risk hotspot.",
                            "source_node_id": "file:billing-service:billing/payment_rules.py",
                        }
                    ],
                    "recommendations": [
                        {
                            "summary": "Stabilize the hotspot",
                            "action": "Reduce coupling around the top-risk payment rules path.",
                            "priority": "high",
                        }
                    ],
                }
            ]
        },
    )
    left_llm = FakeLLMClient()
    right_llm = FakeLLMClient()
    left_llm.add_response(request, response)
    right_llm.add_response(request, response)

    left = OwnershipWeightedDebtAgent(llm=left_llm).run(graph_store=store, config=config)
    right = OwnershipWeightedDebtAgent(llm=right_llm).run(graph_store=store, config=config)

    assert left[-1].finding_id == right[-1].finding_id


def _sample_config(
    *,
    medium_risk: float = 0.5,
    high_risk: float = 0.55,
    agent_llm_enabled: bool = False,
    top_llm_enabled: bool = False,
    confidence_cap: float = 0.6,
    max_findings: int = 5,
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
                llm=AgentLLMConfig(
                    enabled=agent_llm_enabled,
                    model="gpt-5-mini" if agent_llm_enabled else None,
                    confidence_cap=confidence_cap,
                    max_findings=max_findings,
                ),
            )
        ),
        config_path=Path("strata.yml"),
        llm=LLMConfig(
            enabled=top_llm_enabled,
            provider="openai",
            model="gpt-5-mini" if top_llm_enabled else None,
            prompt_version="2025-07-debt-enrich-v1" if top_llm_enabled else None,
        ),
        extractors=ExtractorsConfig(),
    )


def _generation_request_for(*, store: InMemoryGraphStore, config: StrataConfig):
    deterministic = OwnershipWeightedDebtAgent().analyze(graph_store=store, config=config)
    graph_slice = _build_generation_slice(
        deterministic=deterministic,
        context=_GraphDebtContext.from_store(store),
        max_findings=config.agents.debt.llm.max_findings,
    )
    return _build_generation_request(
        graph_slice=graph_slice,
        model_id=config.agents.debt.llm.model or config.llm.model or "gpt-5-mini",
        max_tokens=config.llm.max_output_tokens,
        prompt_version=config.llm.prompt_version or "2025-07-debt-enrich-v1",
        max_findings=config.agents.debt.llm.max_findings,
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
