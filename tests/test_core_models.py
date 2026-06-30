"""Tests for core model validation and deterministic finding behavior."""

from __future__ import annotations

import importlib
import sys
from datetime import UTC, datetime

import pytest

from strata.core import CanonicalEvent
from strata.core.agents import AgentContext
from strata.core.extractors import ExtractorResult
from strata.core.findings import (
    EvidenceItem,
    Finding,
    FindingReference,
    Recommendation,
    Severity,
)
from strata.core.graph import GraphMutationBatch
from strata.core.references import GraphNodeReference


def test_finding_reference_requires_a_value() -> None:
    with pytest.raises(ValueError, match="finding_id must not be empty"):
        FindingReference(finding_id="   ")


def test_graph_node_reference_requires_node_id() -> None:
    with pytest.raises(ValueError, match="node_id must not be empty"):
        GraphNodeReference(node_id=" ", node_type="File")


def test_canonical_event_requires_non_empty_fields() -> None:
    with pytest.raises(ValueError, match="event_type must not be empty"):
        CanonicalEvent(event_type=" ", source_name="git", subject_id="repo:billing")


def test_graph_mutation_batch_requires_batch_name() -> None:
    with pytest.raises(ValueError, match="batch_name must not be empty"):
        GraphMutationBatch(batch_name=" ")


def test_extractor_result_requires_non_empty_extractor_name() -> None:
    with pytest.raises(ValueError, match="extractor_name must not be empty"):
        ExtractorResult(extractor_name=" ", source_name="repo")


def test_agent_context_requires_repository_id() -> None:
    with pytest.raises(ValueError, match="repository_id must not be empty"):
        AgentContext(agent_name="debt", repository_id=" ")


def test_finding_requires_evidence_and_affected_nodes() -> None:
    recommendations = (
        Recommendation(summary="Do work", action="Refactor module", priority="high"),
    )

    with pytest.raises(ValueError, match="affected_nodes must not be empty"):
        Finding(
            finding_id="finding:debt:abc123",
            agent_name="debt",
            title="Weak ownership",
            severity=Severity.HIGH,
            confidence=0.8,
            affected_nodes=(),
            summary="Ownership is weak.",
            evidence=(
                EvidenceItem(
                    evidence_type="ownership",
                    label="Contributors",
                    value="8 contributors",
                    source_node_id="file:billing:rules.py",
                ),
            ),
            recommendations=recommendations,
        )


def test_evidence_requires_a_source_reference() -> None:
    with pytest.raises(ValueError, match="source_node_id or source_data"):
        EvidenceItem(
            evidence_type="ownership",
            label="Contributors",
            value="8 contributors",
        )


def test_finding_create_is_stable_for_equivalent_inputs() -> None:
    node = GraphNodeReference(node_id="file:billing:src/rules.py", node_type="File")
    evidence = (
        EvidenceItem(
            evidence_type="ownership",
            label="Contributors",
            value="8 contributors in 90 days",
            source_node_id=node.node_id,
        ),
    )
    recommendation = Recommendation(
        summary="Clarify ownership",
        action="Assign a primary owner and add tests.",
        priority="high",
    )

    left = Finding.create(
        agent_name="Debt",
        title="Payment rules are risky",
        severity=Severity.HIGH,
        confidence=0.75,
        affected_nodes=(node,),
        summary="The file has high churn and unclear ownership.",
        evidence=evidence,
        recommendations=(recommendation,),
    )
    right = Finding.create(
        agent_name=" debt ",
        title="Payment rules are risky",
        severity=Severity.HIGH,
        confidence=0.75,
        affected_nodes=(node,),
        summary="The file has high churn and unclear ownership.",
        evidence=evidence,
        recommendations=(recommendation,),
    )

    assert left.finding_id == right.finding_id


def test_finding_create_populates_expected_fields() -> None:
    node = GraphNodeReference(node_id="file:billing:src/rules.py", node_type="File")
    evidence = (
        EvidenceItem(
            evidence_type="churn",
            label="Recent churn",
            value="14 commits in 30 days",
            source_node_id=node.node_id,
            explanation="Recent edits have been concentrated in this file.",
        ),
    )
    recommendation = Recommendation(
        summary="Reduce change pressure",
        action="Split the module and backfill nearby tests.",
        priority="high",
    )

    finding = Finding.create(
        agent_name="debt",
        title="Payment rules need attention",
        severity=Severity.HIGH,
        confidence=0.8,
        affected_nodes=(node,),
        summary="The module has high churn and low test confidence.",
        evidence=evidence,
        recommendations=(recommendation,),
    )

    assert finding.finding_id.startswith("finding:debt:")
    assert finding.created_at <= datetime.now(UTC)
    assert len(finding.recommendations) == 1


def test_core_imports_do_not_load_api_cli_or_graph_adapters() -> None:
    blocked_prefixes = ("strata.api", "strata.cli")

    for module_name in list(sys.modules):
        if module_name.startswith("strata.core") or module_name.startswith(blocked_prefixes):
            sys.modules.pop(module_name, None)

    importlib.import_module("strata.core")

    assert not any(name.startswith("strata.api") for name in sys.modules)
    assert not any(name.startswith("strata.cli") for name in sys.modules)
