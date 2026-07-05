"""Tests for deterministic security candidate generation."""

from __future__ import annotations

from pathlib import Path

from strata.agents.security import DeterministicSecurityCandidateAgent
from strata.config.models import (
    AgentsConfig,
    DebtAgentConfig,
    DebtThresholdsConfig,
    ExtractorsConfig,
    GitExtractorConfig,
    GraphStoreConfig,
    SecurityAgentConfig,
    SecurityThresholdsConfig,
    SecurityWeightsConfig,
    ServiceConfig,
    ServiceOwnershipConfig,
    StrataConfig,
    SystemConfig,
    TeamConfig,
)
from strata.core.graph import GraphEdgeMutation, GraphMutationBatch, GraphNodeMutation
from strata.core.references import GraphEdgeReference, GraphNodeReference
from strata.graph import InMemoryGraphStore


def test_security_candidates_are_deterministic_and_evidence_backed(tmp_path: Path) -> None:
    store = _build_security_fixture_store()
    config = _sample_config(tmp_path)
    agent = DeterministicSecurityCandidateAgent()

    left = agent.run(graph_store=store, config=config)
    right = agent.run(graph_store=store, config=config)

    assert left == right
    assert len(left) == 1

    finding = left[0]
    assert finding.agent_name == "security"
    assert finding.confidence <= 0.45
    assert finding.evidence
    assert {item.label for item in finding.evidence} >= {
        "Sensitive service dependency",
        "Sensitive-path churn",
        "Suspicious import pattern",
        "Security-flavored inheritance",
    }
    for affected_node in finding.affected_nodes:
        assert store.get_node(affected_node.node_id) is not None
    for evidence_item in finding.evidence:
        assert evidence_item.explanation is not None
        assert evidence_item.source_node_id is not None
        assert store.get_node(evidence_item.source_node_id) is not None


def test_security_candidate_threshold_filters_low_signal_files(tmp_path: Path) -> None:
    store = _build_security_fixture_store()
    config = _sample_config(
        tmp_path,
        candidate_threshold=0.90,
        high_priority_threshold=0.95,
    )

    findings = DeterministicSecurityCandidateAgent().run(graph_store=store, config=config)

    assert findings == ()


def _sample_config(
    tmp_path: Path,
    *,
    candidate_threshold: float = 0.45,
    high_priority_threshold: float = 0.75,
) -> StrataConfig:
    return StrataConfig(
        system=SystemConfig(name="demo-security"),
        repositories=(),
        services=(
            ServiceConfig(
                service_id="auth",
                name="Auth Service",
                owns=ServiceOwnershipConfig(team="identity"),
                depends_on=("vault-auth-secrets",),
            ),
        ),
        teams=(
            TeamConfig(
                team_id="identity",
                name="Identity Team",
                members=("analyst@example.com",),
            ),
        ),
        capabilities=(),
        incidents=(),
        agents=AgentsConfig(
            debt=DebtAgentConfig(
                enabled=True,
                thresholds=DebtThresholdsConfig(high_risk=0.75, medium_risk=0.5),
            ),
            security=SecurityAgentConfig(
                enabled=True,
                thresholds=SecurityThresholdsConfig(
                    high_priority=high_priority_threshold,
                    candidate=candidate_threshold,
                ),
                weights=SecurityWeightsConfig(),
            ),
        ),
        config_path=tmp_path / "strata.yml",
        extractors=ExtractorsConfig(git=GitExtractorConfig()),
        graph_store=GraphStoreConfig(),
    )


def _build_security_fixture_store() -> InMemoryGraphStore:
    store = InMemoryGraphStore()
    store.apply_mutations(
        GraphMutationBatch(
            batch_name="security-fixture",
            node_mutations=(
                _node_mutation("repo:auth-service", "Repository", name="auth-service"),
                _node_mutation("service:auth", "Service", name="Auth Service"),
                _node_mutation(
                    "resource:vault-auth-secrets",
                    "Resource",
                    dependency_id="resource:vault-auth-secrets",
                ),
                _node_mutation(
                    "file:auth-service:auth/permissions.py",
                    "File",
                    repository_id="repo:auth-service",
                    path="auth/permissions.py",
                    churn_commit_count="8",
                    churn_window_days="30",
                ),
                _node_mutation(
                    "file:auth-service:auth/formatter.py",
                    "File",
                    repository_id="repo:auth-service",
                    path="auth/formatter.py",
                    churn_commit_count="1",
                    churn_window_days="30",
                ),
                _node_mutation(
                    "module:auth-service:auth/permissions",
                    "Module",
                    repository_id="repo:auth-service",
                    file_id="file:auth-service:auth/permissions.py",
                    module_path="auth.permissions",
                ),
                _node_mutation(
                    "module:auth-service:auth/formatter",
                    "Module",
                    repository_id="repo:auth-service",
                    file_id="file:auth-service:auth/formatter.py",
                    module_path="auth.formatter",
                ),
                _node_mutation(
                    "function:auth-service:auth/permissions.py:check-permission",
                    "Function",
                    repository_id="repo:auth-service",
                    file_id="file:auth-service:auth/permissions.py",
                    module_id="module:auth-service:auth/permissions",
                    qualified_name="check.permission",
                ),
                _node_mutation(
                    "function:auth-service:auth/permissions.py:load-policy",
                    "Function",
                    repository_id="repo:auth-service",
                    file_id="file:auth-service:auth/permissions.py",
                    module_id="module:auth-service:auth/permissions",
                    qualified_name="load.policy",
                ),
                _node_mutation(
                    "class:auth-service:auth/permissions.py:permission-guard",
                    "Class",
                    repository_id="repo:auth-service",
                    file_id="file:auth-service:auth/permissions.py",
                    module_id="module:auth-service:auth/permissions",
                    qualified_name="PermissionGuard",
                ),
                _node_mutation(
                    "class:auth-service:auth/permissions.py:base-permission",
                    "Class",
                    repository_id="repo:auth-service",
                    file_id="file:auth-service:auth/permissions.py",
                    module_id="module:auth-service:auth/permissions",
                    qualified_name="BasePermission",
                ),
                _node_mutation(
                    "function:auth-service:auth/formatter.py:render",
                    "Function",
                    repository_id="repo:auth-service",
                    file_id="file:auth-service:auth/formatter.py",
                    module_id="module:auth-service:auth/formatter",
                    qualified_name="render",
                ),
            ),
            edge_mutations=(
                _edge_mutation(
                    "IMPLEMENTS",
                    "repo:auth-service",
                    "Repository",
                    "service:auth",
                    "Service",
                ),
                _edge_mutation(
                    "DEPENDS_ON",
                    "service:auth",
                    "Service",
                    "resource:vault-auth-secrets",
                    "Resource",
                ),
                _edge_mutation(
                    "CONTAINS",
                    "repo:auth-service",
                    "Repository",
                    "file:auth-service:auth/permissions.py",
                    "File",
                ),
                _edge_mutation(
                    "CONTAINS",
                    "repo:auth-service",
                    "Repository",
                    "file:auth-service:auth/formatter.py",
                    "File",
                ),
                _edge_mutation(
                    "CONTAINS",
                    "file:auth-service:auth/permissions.py",
                    "File",
                    "module:auth-service:auth/permissions",
                    "Module",
                ),
                _edge_mutation(
                    "CONTAINS",
                    "file:auth-service:auth/formatter.py",
                    "File",
                    "module:auth-service:auth/formatter",
                    "Module",
                ),
                _edge_mutation(
                    "CONTAINS",
                    "module:auth-service:auth/permissions",
                    "Module",
                    "function:auth-service:auth/permissions.py:check-permission",
                    "Function",
                ),
                _edge_mutation(
                    "CONTAINS",
                    "module:auth-service:auth/permissions",
                    "Module",
                    "function:auth-service:auth/permissions.py:load-policy",
                    "Function",
                ),
                _edge_mutation(
                    "CONTAINS",
                    "module:auth-service:auth/permissions",
                    "Module",
                    "class:auth-service:auth/permissions.py:permission-guard",
                    "Class",
                ),
                _edge_mutation(
                    "CONTAINS",
                    "module:auth-service:auth/permissions",
                    "Module",
                    "class:auth-service:auth/permissions.py:base-permission",
                    "Class",
                ),
                _edge_mutation(
                    "CONTAINS",
                    "module:auth-service:auth/formatter",
                    "Module",
                    "function:auth-service:auth/formatter.py:render",
                    "Function",
                ),
                _edge_mutation(
                    "CALLS",
                    "function:auth-service:auth/permissions.py:check-permission",
                    "Function",
                    "function:auth-service:auth/permissions.py:load-policy",
                    "Function",
                ),
                _edge_mutation(
                    "INHERITS",
                    "class:auth-service:auth/permissions.py:permission-guard",
                    "Class",
                    "class:auth-service:auth/permissions.py:base-permission",
                    "Class",
                ),
                _edge_mutation(
                    "IMPORTS",
                    "module:auth-service:auth/permissions",
                    "Module",
                    "module-ref:pickle",
                    "ModuleReference",
                ),
                _edge_mutation(
                    "IMPORTS",
                    "module:auth-service:auth/permissions",
                    "Module",
                    "module-ref:subprocess",
                    "ModuleReference",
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
