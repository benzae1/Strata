"""Tests for shared hybrid-agent helpers and lifecycle orchestration."""

from __future__ import annotations

from pathlib import Path

import pytest

from strata.agents.hybrid import (
    HybridAgent,
    cap_confidence,
    enforce_grounding,
    llm_finding_id,
    provenance_evidence,
)
from strata.config.models import (
    AgentLLMConfig,
    AgentsConfig,
    DebtAgentConfig,
    DebtThresholdsConfig,
    DebtWeightsConfig,
    ExtractorsConfig,
    GraphStoreConfig,
    LLMConfig,
    StrataConfig,
    SystemConfig,
)
from strata.core.findings import EvidenceItem, Finding, Recommendation, Severity
from strata.core.references import GraphNodeReference
from strata.graph import InMemoryGraphStore
from strata.graph.store import GraphStore
from strata.llm.client import LLMClient
from strata.llm.fake import FakeLLMClient


def test_provenance_evidence_satisfies_evidence_contract() -> None:
    evidence = provenance_evidence(
        "llm-generated",
        model="gpt-5-mini",
        prompt_version="2025-07-test",
    )

    assert evidence.evidence_type == "provenance"
    assert evidence.value == "llm-generated"
    assert evidence.source_data == "model=gpt-5-mini;prompt_version=2025-07-test"


def test_provenance_evidence_rejects_unknown_kind() -> None:
    with pytest.raises(ValueError, match="kind must be one of"):
        provenance_evidence("unguarded", model="gpt-5-mini", prompt_version="v1")


def test_enforce_grounding_rejects_unknown_evidence_source_node() -> None:
    finding = _sample_finding(
        evidence=(
            EvidenceItem(
                evidence_type="reasoning",
                label="Cross-node claim",
                value="Touches another node",
                source_node_id="file:repo:src/unknown.py",
            ),
        )
    )

    assert not enforce_grounding(finding, {"file:repo:src/app.py"})


def test_enforce_grounding_accepts_findings_within_allowed_set() -> None:
    finding = _sample_finding()

    assert enforce_grounding(finding, {"file:repo:src/app.py"})


def test_cap_confidence_clamps_to_ceiling() -> None:
    assert cap_confidence(0.82, 0.6) == pytest.approx(0.6)
    assert cap_confidence(0.45, 0.6) == pytest.approx(0.45)


def test_llm_finding_id_is_stable_for_identical_inputs() -> None:
    left = llm_finding_id(
        agent_name="security",
        graph_slice_signature="repo:billing|file:payment_rules.py",
        prompt_version="2025-07-security-v1",
    )
    right = llm_finding_id(
        agent_name=" security ",
        graph_slice_signature="repo:billing|file:payment_rules.py",
        prompt_version="2025-07-security-v1",
    )

    assert left == right
    assert left.startswith("finding:security:")


def test_hybrid_agent_with_llm_disabled_returns_analyze_output_unchanged() -> None:
    deterministic = (_sample_finding(summary="deterministic only"),)
    agent = _SpyHybridAgent(
        findings=deterministic,
        llm=FakeLLMClient(),
    )

    result = agent.run(
        graph_store=InMemoryGraphStore(), config=_sample_config(agent_llm_enabled=False)
    )

    assert result == deterministic
    assert agent.enrich_calls == 0
    assert agent.generate_calls == 0


def test_hybrid_agent_with_llm_enabled_runs_enrich_then_generate() -> None:
    deterministic = (_sample_finding(summary="deterministic"),)
    enriched = (_sample_finding(summary="enriched"),)
    generated = (_sample_finding(summary="generated", node_id="file:repo:src/generated.py"),)
    agent = _SpyHybridAgent(
        findings=deterministic,
        enriched=enriched,
        generated=generated,
        llm=FakeLLMClient(),
    )

    result = agent.run(
        graph_store=InMemoryGraphStore(), config=_sample_config(agent_llm_enabled=True)
    )

    assert result == enriched + generated
    assert agent.enrich_calls == 1
    assert agent.generate_calls == 1


class _SpyHybridAgent(HybridAgent):
    name = "debt"

    def __init__(
        self,
        *,
        findings: tuple[Finding, ...],
        enriched: tuple[Finding, ...] | None = None,
        generated: tuple[Finding, ...] = (),
        llm: FakeLLMClient | None = None,
    ) -> None:
        super().__init__(llm=llm)
        self._findings = findings
        self._enriched = findings if enriched is None else enriched
        self._generated = generated
        self.enrich_calls = 0
        self.generate_calls = 0

    def analyze(
        self,
        *,
        graph_store: GraphStore,
        config: StrataConfig,
    ) -> tuple[Finding, ...]:
        return self._findings

    def enrich(
        self,
        findings: tuple[Finding, ...],
        *,
        llm: LLMClient,
        config: StrataConfig,
    ) -> tuple[Finding, ...]:
        self.enrich_calls += 1
        return self._enriched

    def generate(
        self,
        *,
        graph_store: GraphStore,
        deterministic: tuple[Finding, ...],
        llm: LLMClient,
        config: StrataConfig,
    ) -> tuple[Finding, ...]:
        self.generate_calls += 1
        return self._generated


def _sample_finding(
    *,
    summary: str = "Synthetic finding",
    node_id: str = "file:repo:src/app.py",
    evidence: tuple[EvidenceItem, ...] | None = None,
) -> Finding:
    node = GraphNodeReference(node_id=node_id, node_type="File")
    return Finding.create(
        agent_name="debt",
        title=f"{node_id} needs attention",
        severity=Severity.MEDIUM,
        confidence=0.5,
        affected_nodes=(node,),
        summary=summary,
        evidence=evidence
        or (
            EvidenceItem(
                evidence_type="signal",
                label="Observed signal",
                value="Synthetic test evidence",
                source_node_id=node.node_id,
            ),
        ),
        recommendations=(
            Recommendation(
                summary="Review the finding",
                action="Inspect the evidence and confirm the next step.",
                priority="medium",
            ),
        ),
    )


def _sample_config(*, agent_llm_enabled: bool) -> StrataConfig:
    return StrataConfig(
        system=SystemConfig(name="demo-commerce"),
        repositories=(),
        services=(),
        teams=(),
        capabilities=(),
        incidents=(),
        agents=AgentsConfig(
            debt=DebtAgentConfig(
                enabled=True,
                thresholds=DebtThresholdsConfig(high_risk=0.75, medium_risk=0.5),
                weights=DebtWeightsConfig(),
                llm=AgentLLMConfig(enabled=agent_llm_enabled),
            )
        ),
        config_path=Path("strata.yml"),
        llm=LLMConfig(),
        extractors=ExtractorsConfig(),
        graph_store=GraphStoreConfig(),
    )
