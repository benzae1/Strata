"""Tests for deterministic security candidate generation and LLM verification."""

from __future__ import annotations

from pathlib import Path

from strata.agents.security import DeterministicSecurityCandidateAgent
from strata.agents.security.agent import _build_verification_request
from strata.config.models import (
    AgentsConfig,
    DebtAgentConfig,
    DebtThresholdsConfig,
    ExtractorsConfig,
    GitExtractorConfig,
    GraphStoreConfig,
    LLMConfig,
    RepositoryConfig,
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
from strata.llm.client import LLMResponse, LLMTokenUsage
from strata.llm.fake import FakeLLMClient
from strata.llm.source import SourceLocator


def test_security_candidates_are_deterministic_and_evidence_backed(tmp_path: Path) -> None:
    repo_path = _write_security_fixture_repo(tmp_path)
    store = _build_security_fixture_store()
    config = _sample_config(tmp_path, repo_path=repo_path)
    agent = DeterministicSecurityCandidateAgent()

    left = agent.run(graph_store=store, config=config)
    right = agent.run(graph_store=store, config=config)

    assert left == right
    assert len(left) == 3

    finding = left[0]
    assert finding.agent_name == "security"
    assert finding.confidence <= 0.45
    assert finding.evidence
    assert {item.label for item in finding.evidence} >= {
        "Sensitive service dependency",
        "Sensitive-path churn",
        "Suspicious import pattern",
        "Security-flavored inheritance",
        "Verification status",
    }
    assert left[0].finding_id != left[1].finding_id
    for affected_node in finding.affected_nodes:
        assert store.get_node(affected_node.node_id) is not None
    for evidence_item in finding.evidence:
        assert evidence_item.explanation is not None
        assert evidence_item.source_node_id is not None
        assert store.get_node(evidence_item.source_node_id) is not None


def test_security_candidate_threshold_filters_low_signal_files(tmp_path: Path) -> None:
    repo_path = _write_security_fixture_repo(tmp_path)
    store = _build_security_fixture_store()
    config = _sample_config(
        tmp_path,
        repo_path=repo_path,
        candidate_threshold=0.90,
        high_priority_threshold=0.95,
    )

    findings = DeterministicSecurityCandidateAgent().run(graph_store=store, config=config)

    assert findings == ()


def test_security_verification_confirms_uncertain_and_dismisses_candidates(tmp_path: Path) -> None:
    repo_path = _write_security_fixture_repo(tmp_path)
    store = _build_security_fixture_store()
    config = _sample_config(
        tmp_path,
        repo_path=repo_path,
        llm_enabled=True,
        llm_max_findings=3,
        llm_confidence_cap=0.80,
    )
    locator = SourceLocator(config)
    baseline_agent = DeterministicSecurityCandidateAgent()
    deterministic = baseline_agent.analyze(graph_store=store, config=config)
    confirmed, uncertain, dismissed = deterministic

    llm = FakeLLMClient()
    llm.add_response(
        _build_verification_request(
            confirmed,
            source_slices=_collect_request_slices(confirmed, store, locator),
            model_id="gpt-5-mini",
            max_tokens=config.llm.max_output_tokens,
            prompt_version=config.llm.prompt_version or "2026-07-security-v1",
        ),
        LLMResponse(
            text="confirmed",
            model_id="gpt-5-mini",
            token_usage=LLMTokenUsage(input_tokens=120, output_tokens=30, total_tokens=150),
            structured_payload={
                "verdict": "confirmed",
                "severity": "high",
                "confidence": 0.91,
                "fix": {
                    "summary": "Replace unsafe deserialization.",
                    "action": (
                        "Remove pickle loading and parse the policy with a safe "
                        "format such as JSON."
                    ),
                    "priority": "high",
                },
                "reasoning": [
                    {
                        "node_id": "file:auth-service:auth/permissions.py",
                        "start_line": 1,
                        "end_line": 8,
                        "summary": (
                            "The file imports pickle and applies permission logic in "
                            "reachable code."
                        ),
                    }
                ],
            },
        ),
    )
    llm.add_response(
        _build_verification_request(
            uncertain,
            source_slices=_collect_request_slices(uncertain, store, locator),
            model_id="gpt-5-mini",
            max_tokens=config.llm.max_output_tokens,
            prompt_version=config.llm.prompt_version or "2026-07-security-v1",
        ),
        LLMResponse(
            text="uncertain",
            model_id="gpt-5-mini",
            token_usage=LLMTokenUsage(input_tokens=110, output_tokens=28, total_tokens=138),
            structured_payload={
                "verdict": "uncertain",
                "confidence": 0.33,
                "reasoning": [
                    {
                        "node_id": "file:auth-service:auth/token_cache.py",
                        "start_line": 1,
                        "end_line": 4,
                        "summary": (
                            "The token cache uses subprocess imports, but the slice "
                            "does not prove exploitability."
                        ),
                    }
                ],
            },
        ),
    )
    llm.add_response(
        _build_verification_request(
            dismissed,
            source_slices=_collect_request_slices(dismissed, store, locator),
            model_id="gpt-5-mini",
            max_tokens=config.llm.max_output_tokens,
            prompt_version=config.llm.prompt_version or "2026-07-security-v1",
        ),
        LLMResponse(
            text="dismissed",
            model_id="gpt-5-mini",
            token_usage=LLMTokenUsage(input_tokens=100, output_tokens=20, total_tokens=120),
            structured_payload={
                "verdict": "dismissed",
                "dismissal_reason": (
                    "The formatter file only formats output and the provided slice "
                    "shows no sensitive behavior."
                ),
                "reasoning": [
                    {
                        "node_id": "file:auth-service:auth/formatter.py",
                        "start_line": 1,
                        "end_line": 2,
                        "summary": (
                            "The file contains only string formatting with no risky "
                            "import or call path."
                        ),
                    }
                ],
            },
        ),
    )

    findings = DeterministicSecurityCandidateAgent(llm=llm, source_locator=locator).run(
        graph_store=store,
        config=config,
    )

    assert len(findings) == 2
    confirmed_finding = next(
        finding for finding in findings if finding.finding_id == confirmed.finding_id
    )
    uncertain_finding = next(
        finding for finding in findings if finding.finding_id == uncertain.finding_id
    )

    assert confirmed_finding.severity.value == "high"
    assert confirmed_finding.confidence == 0.80
    assert any(item.value == "llm-verified" for item in confirmed_finding.evidence)
    assert any(item.value == "confirmed" for item in confirmed_finding.evidence)
    assert any(
        recommendation.action.startswith("Remove pickle loading")
        for recommendation in confirmed_finding.recommendations
    )
    assert any(
        item.evidence_type == "verification-reasoning" for item in confirmed_finding.evidence
    )

    assert uncertain_finding.severity.value == "low"
    assert uncertain_finding.confidence == 0.33
    assert any(item.value == "uncertain" for item in uncertain_finding.evidence)

    agent = DeterministicSecurityCandidateAgent(llm=llm, source_locator=locator)
    rerun = agent.run(graph_store=store, config=config)
    assert rerun == findings
    assert len(agent.last_dismissals) == 1
    assert agent.last_dismissals[0].finding_id == dismissed.finding_id
    assert "only formats output" in agent.last_dismissals[0].reason


def test_security_verification_respects_per_run_cap(tmp_path: Path) -> None:
    repo_path = _write_security_fixture_repo(tmp_path)
    store = _build_security_fixture_store()
    config = _sample_config(
        tmp_path,
        repo_path=repo_path,
        llm_enabled=True,
        llm_max_findings=1,
    )
    locator = SourceLocator(config)
    deterministic = DeterministicSecurityCandidateAgent().analyze(graph_store=store, config=config)
    first = deterministic[0]

    llm = FakeLLMClient()
    llm.add_response(
        _build_verification_request(
            first,
            source_slices=_collect_request_slices(first, store, locator),
            model_id="gpt-5-mini",
            max_tokens=config.llm.max_output_tokens,
            prompt_version=config.llm.prompt_version or "2026-07-security-v1",
        ),
        LLMResponse(
            text="confirmed",
            model_id="gpt-5-mini",
            token_usage=LLMTokenUsage(input_tokens=120, output_tokens=30, total_tokens=150),
            structured_payload={
                "verdict": "confirmed",
                "severity": "medium",
                "confidence": 0.70,
                "fix": {
                    "summary": "Use a safer parser.",
                    "action": "Replace pickle with JSON parsing in the permission flow.",
                    "priority": "high",
                },
                "reasoning": [
                    {
                        "node_id": "file:auth-service:auth/permissions.py",
                        "start_line": 1,
                        "end_line": 8,
                        "summary": "The permission flow imports pickle in a reachable file.",
                    }
                ],
            },
        ),
    )

    findings = DeterministicSecurityCandidateAgent(llm=llm, source_locator=locator).run(
        graph_store=store,
        config=config,
    )

    assert findings[0].finding_id == first.finding_id
    assert any(item.value == "confirmed" for item in findings[0].evidence)
    assert any(item.value == "unverified" for item in findings[1].evidence)
    assert any(item.value == "unverified" for item in findings[2].evidence)


def test_security_verification_grounding_fallback_keeps_raw_candidate(tmp_path: Path) -> None:
    repo_path = _write_security_fixture_repo(tmp_path)
    store = _build_security_fixture_store()
    config = _sample_config(
        tmp_path,
        repo_path=repo_path,
        llm_enabled=True,
        llm_max_findings=1,
    )
    locator = SourceLocator(config)
    candidate = DeterministicSecurityCandidateAgent().analyze(graph_store=store, config=config)[0]

    llm = FakeLLMClient()
    llm.add_response(
        _build_verification_request(
            candidate,
            source_slices=_collect_request_slices(candidate, store, locator),
            model_id="gpt-5-mini",
            max_tokens=config.llm.max_output_tokens,
            prompt_version=config.llm.prompt_version or "2026-07-security-v1",
        ),
        LLMResponse(
            text="confirmed",
            model_id="gpt-5-mini",
            token_usage=LLMTokenUsage(input_tokens=120, output_tokens=30, total_tokens=150),
            structured_payload={
                "verdict": "confirmed",
                "severity": "high",
                "confidence": 0.85,
                "fix": {
                    "summary": "Do not trust the import.",
                    "action": "Remove pickle and validate the input path first.",
                    "priority": "high",
                },
                "reasoning": [
                    {
                        "node_id": "file:auth-service:auth/not-real.py",
                        "start_line": 1,
                        "end_line": 2,
                        "summary": "This cites a node that was not part of the grounded slice.",
                    }
                ],
            },
        ),
    )

    findings = DeterministicSecurityCandidateAgent(llm=llm, source_locator=locator).run(
        graph_store=store,
        config=config,
    )

    assert findings[0] == candidate
    assert any(item.value == "unverified" for item in findings[0].evidence)


def _sample_config(
    tmp_path: Path,
    *,
    repo_path: Path,
    candidate_threshold: float = 0.45,
    high_priority_threshold: float = 0.75,
    llm_enabled: bool = False,
    llm_max_findings: int = 5,
    llm_confidence_cap: float = 0.6,
) -> StrataConfig:
    return StrataConfig(
        system=SystemConfig(name="demo-security"),
        repositories=(
            RepositoryConfig(
                name="auth-service",
                path=repo_path,
                service="auth",
            ),
        ),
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
                llm=_security_llm_config(
                    enabled=llm_enabled,
                    confidence_cap=llm_confidence_cap,
                    max_findings=llm_max_findings,
                ),
            ),
        ),
        config_path=tmp_path / "strata.yml",
        llm=LLMConfig(
            enabled=llm_enabled,
            provider="openai",
            model="gpt-5-mini",
            max_output_tokens=512,
            prompt_version="2026-07-security-v1",
        ),
        extractors=ExtractorsConfig(git=GitExtractorConfig()),
        graph_store=GraphStoreConfig(),
    )


def _security_llm_config(*, enabled: bool, confidence_cap: float, max_findings: int):
    from strata.config.models import AgentLLMConfig

    return AgentLLMConfig(
        enabled=enabled,
        confidence_cap=confidence_cap,
        max_findings=max_findings,
    )


def _write_security_fixture_repo(tmp_path: Path) -> Path:
    repo_path = tmp_path / "auth-service"
    auth_dir = repo_path / "auth"
    auth_dir.mkdir(parents=True)
    (auth_dir / "permissions.py").write_text(
        "\n".join(
            [
                "import pickle",
                "import subprocess",
                "",
                "class BasePermission:",
                "    pass",
                "",
                "class PermissionGuard(BasePermission):",
                "    pass",
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    (auth_dir / "token_cache.py").write_text(
        "\n".join(
            [
                "import subprocess",
                "",
                "def cache_token(token: str) -> str:",
                "    return token.strip()",
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    (auth_dir / "formatter.py").write_text(
        "\n".join(
            [
                "def render(message: str) -> str:",
                "    return message.upper()",
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    return repo_path


def _collect_request_slices(
    finding,
    store: InMemoryGraphStore,
    locator: SourceLocator,
):
    ordered_node_ids: list[str] = []
    seen: set[str] = set()
    for node in finding.affected_nodes:
        if node.node_id not in seen:
            seen.add(node.node_id)
            ordered_node_ids.append(node.node_id)
    for item in finding.evidence:
        if item.source_node_id is None or item.source_node_id in seen:
            continue
        seen.add(item.source_node_id)
        ordered_node_ids.append(item.source_node_id)

    slices = []
    for node_id in ordered_node_ids:
        node = store.get_node(node_id)
        if node is None:
            continue
        source_slice = locator.locate(node, store)
        if source_slice is not None:
            slices.append((node_id, source_slice))
    return tuple(slices[:6])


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
                    "file:auth-service:auth/token_cache.py",
                    "File",
                    repository_id="repo:auth-service",
                    path="auth/token_cache.py",
                    churn_commit_count="4",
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
                    "module:auth-service:auth/token_cache",
                    "Module",
                    repository_id="repo:auth-service",
                    file_id="file:auth-service:auth/token_cache.py",
                    module_path="auth.token_cache",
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
                    "function:auth-service:auth/token_cache.py:cache-token",
                    "Function",
                    repository_id="repo:auth-service",
                    file_id="file:auth-service:auth/token_cache.py",
                    module_id="module:auth-service:auth/token_cache",
                    qualified_name="cache.token",
                ),
                _node_mutation(
                    "function:auth-service:auth/formatter.py:render",
                    "Function",
                    repository_id="repo:auth-service",
                    file_id="file:auth-service:auth/formatter.py",
                    module_id="module:auth-service:auth/formatter",
                    qualified_name="render",
                ),
                _node_mutation(
                    "class:auth-service:auth/permissions.py:permissionguard",
                    "Class",
                    repository_id="repo:auth-service",
                    file_id="file:auth-service:auth/permissions.py",
                    module_id="module:auth-service:auth/permissions",
                    qualified_name="PermissionGuard",
                ),
                _node_mutation(
                    "class:auth-service:auth/permissions.py:basepermission",
                    "Class",
                    repository_id="repo:auth-service",
                    file_id="file:auth-service:auth/permissions.py",
                    module_id="module:auth-service:auth/permissions",
                    qualified_name="BasePermission",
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
                    "file:auth-service:auth/token_cache.py",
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
                    "file:auth-service:auth/token_cache.py",
                    "File",
                    "module:auth-service:auth/token_cache",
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
                    "module:auth-service:auth/token_cache",
                    "Module",
                    "function:auth-service:auth/token_cache.py:cache-token",
                    "Function",
                ),
                _edge_mutation(
                    "CONTAINS",
                    "module:auth-service:auth/formatter",
                    "Module",
                    "function:auth-service:auth/formatter.py:render",
                    "Function",
                ),
                _edge_mutation(
                    "CONTAINS",
                    "module:auth-service:auth/permissions",
                    "Module",
                    "class:auth-service:auth/permissions.py:permissionguard",
                    "Class",
                ),
                _edge_mutation(
                    "CONTAINS",
                    "module:auth-service:auth/permissions",
                    "Module",
                    "class:auth-service:auth/permissions.py:basepermission",
                    "Class",
                ),
                _edge_mutation(
                    "CALLS",
                    "function:auth-service:auth/permissions.py:check-permission",
                    "Function",
                    "function:auth-service:auth/permissions.py:load-policy",
                    "Function",
                ),
                _edge_mutation(
                    "CALLS",
                    "function:auth-service:auth/token_cache.py:cache-token",
                    "Function",
                    "function:auth-service:auth/permissions.py:load-policy",
                    "Function",
                ),
                _edge_mutation(
                    "CALLS",
                    "function:auth-service:auth/formatter.py:render",
                    "Function",
                    "function:auth-service:auth/permissions.py:load-policy",
                    "Function",
                ),
                _edge_mutation(
                    "INHERITS",
                    "class:auth-service:auth/permissions.py:permissionguard",
                    "Class",
                    "class:auth-service:auth/permissions.py:basepermission",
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
                    "module:auth-service:auth/token_cache",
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
