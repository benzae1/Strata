"""Deterministic security candidate collection and scoring."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime

from strata.agents.security.context import _GraphSecurityContext
from strata.agents.security.signals import (
    SecuritySignalSet,
    SignalScore,
    calculate_weighted_security_score,
)
from strata.config.models import StrataConfig
from strata.core.findings import EvidenceItem, Finding, FindingLocation, Recommendation, Severity
from strata.core.languages import name_tokens
from strata.core.references import GraphNodeReference
from strata.graph.models import GraphNode

_AUTH_KEYWORDS = (
    "auth",
    "authn",
    "authz",
    "authentication",
    "authorization",
    "oauth",
    "oauth2",
    "sso",
)
_SENSITIVE_RESOURCE_KEYWORDS = (
    *_AUTH_KEYWORDS,
    "credential",
    "database",
    "db",
    "kms",
    "key",
    "mysql",
    "password",
    "permission",
    "postgres",
    "postgresql",
    "redis",
    "secret",
    "token",
    "vault",
)
_SENSITIVE_PATH_KEYWORDS = (
    *_AUTH_KEYWORDS,
    "crypto",
    "credential",
    "permission",
    "secret",
    "token",
)
_UNSAFE_IMPORT_KEYWORDS = (
    "dill",
    "marshal",
    "pickle",
    "subprocess",
    "telnetlib",
)
_SECURITY_INHERITANCE_KEYWORDS = (
    *_AUTH_KEYWORDS,
    "credential",
    "permission",
    "policy",
    "principal",
    "role",
    "token",
)


@dataclass(frozen=True, slots=True)
class _SecurityCandidateRecord:
    finding: Finding
    score: float


def _evaluate_file_candidate(
    *,
    file_node: GraphNode,
    context: _GraphSecurityContext,
    config: StrataConfig,
) -> _SecurityCandidateRecord | None:
    repository = _repository_for_file(file_node, context)
    if repository is None:
        return None
    service = _service_for_repository(repository, context)
    if service is None:
        return None

    dependency_signal, dependency_evidence = _sensitive_dependency_signal(
        service, context)
    call_signal, call_evidence = _call_path_signal(
        file_node, service, dependency_signal, context)
    churn_signal, churn_evidence = _risky_change_signal(file_node)
    import_signal, import_evidence = _unsafe_import_signal(file_node, context)
    inheritance_signal, inheritance_evidence = _risky_inheritance_signal(
        file_node, context)

    # Declared dependency names describe the service, not this file. Without anything
    # in the file itself they would flag every file of the service alike.
    if not (churn_evidence or import_evidence or inheritance_evidence):
        return None

    signals = SecuritySignalSet(
        sensitive_dependency=dependency_signal,
        call_path=call_signal,
        risky_change_surface=churn_signal,
        unsafe_import=import_signal,
        risky_inheritance=inheritance_signal,
    )
    weighted = calculate_weighted_security_score(
        signals,
        weights=config.agents.security.weights,
    )
    if weighted.score < config.agents.security.thresholds.candidate:
        return None

    affected_nodes = [repository, service, file_node]
    evidence = list(
        dependency_evidence
        + call_evidence
        + churn_evidence
        + import_evidence
        + inheritance_evidence
    )
    evidence.append(
        EvidenceItem(
            evidence_type="security-score",
            label="Transparent candidate score",
            value=f"{weighted.score:.2f}",
            source_node_id=file_node.node_id,
            explanation=(
                "Weighted from sensitive dependency, call-path reachability, risky churn, "
                "unsafe imports, and risky inheritance signals."
            ),
        )
    )
    evidence.append(
        EvidenceItem(
            evidence_type="verification-status",
            label="Verification status",
            value="unverified",
            source_node_id=file_node.node_id,
            explanation="This is a deterministic security candidate and has not been LLM-verified.",
        )
    )
    severity = (
        Severity.MEDIUM
        if weighted.score >= config.agents.security.thresholds.high_priority
        else Severity.LOW
    )
    confidence = min(0.20 + (weighted.score * 0.25), 0.45)
    finding = Finding.create(
        agent_name="security",
        rule_id="review-candidate",
        title=f"Security review candidate: {file_node.properties.get('path', file_node.node_id)}",
        severity=severity,
        confidence=confidence,
        affected_nodes=tuple(_node_reference(node) for node in affected_nodes),
        summary=(
            "This file sits near sensitive service boundaries or suspicious code patterns "
            "and is worth manual security review."
        ),
        evidence=tuple(evidence),
        recommendations=(
            Recommendation(
                summary="Review the candidate for security-sensitive behavior.",
                action=(
                    "Inspect the flagged file's imports, inheritance, and call paths against "
                    "the referenced sensitive service dependencies."
                ),
                priority="medium",
            ),
        ),
        created_at=_finding_created_at(file_node, context),
        locations=(FindingLocation(file_node.properties["path"]),)
        if "path" in file_node.properties else (),
    )
    return _SecurityCandidateRecord(finding=finding, score=weighted.score)


def _sensitive_dependency_signal(
    service_node: GraphNode,
    context: _GraphSecurityContext,
) -> tuple[SignalScore, tuple[EvidenceItem, ...]]:
    matched_resources: list[tuple[GraphNode, tuple[str, ...]]] = []
    for edge in context.outgoing(service_node.node_id, "DEPENDS_ON"):
        resource = context.get_node(edge.target_id)
        if resource is None:
            continue
        matches = _keyword_matches(
            resource.properties.get("dependency_id", resource.node_id),
            _SENSITIVE_RESOURCE_KEYWORDS,
        )
        if matches:
            matched_resources.append((resource, matches))

    if not matched_resources:
        return (
            SignalScore(score=0.0),
            (),
        )

    score = min(sum(len(matches)
                for _, matches in matched_resources) / 3.0, 1.0)
    evidence = tuple(
        EvidenceItem(
            evidence_type="sensitive-dependency",
            label="Sensitive service dependency",
            value=resource.properties.get("dependency_id", resource.node_id),
            source_node_id=resource.node_id,
            explanation=(
                "The owning service depends on a resource whose name matched "
                f"{', '.join(matches)}."
            ),
        )
        for resource, matches in matched_resources
    )
    return SignalScore(score=score), evidence


def _call_path_signal(
    file_node: GraphNode,
    service_node: GraphNode,
    dependency_signal: SignalScore,
    context: _GraphSecurityContext,
) -> tuple[SignalScore, tuple[EvidenceItem, ...]]:
    if dependency_signal.score <= 0.0:
        return SignalScore(score=0.0), ()

    function_nodes = _contained_nodes(file_node.node_id, "Function", context)
    if not function_nodes:
        return SignalScore(score=0.0, is_missing=True, missing_fields=("functions",)), ()

    matched_functions: list[GraphNode] = []
    total_edges = 0
    for function_node in function_nodes:
        outgoing_calls = context.outgoing(function_node.node_id, "CALLS")
        incoming_calls = context.incoming(function_node.node_id, "CALLS")
        call_count = len(outgoing_calls) + len(incoming_calls)
        if call_count == 0:
            continue
        matched_functions.append(function_node)
        total_edges += call_count

    if not matched_functions:
        return SignalScore(score=0.0), ()

    score = min(total_edges / max(len(function_nodes), 1) / 2.0, 1.0)
    evidence = tuple(
        EvidenceItem(
            evidence_type="call-path",
            label="Function on sensitive service call path",
            value=function_node.properties.get(
                "qualified_name", function_node.node_id),
            source_node_id=function_node.node_id,
            explanation=(
                f"The file belongs to {service_node.properties.get('name', service_node.node_id)} "
                "and contains functions participating in resolved CALLS edges."
            ),
        )
        for function_node in matched_functions
    )
    return SignalScore(score=score), evidence


def _risky_change_signal(file_node: GraphNode) -> tuple[SignalScore, tuple[EvidenceItem, ...]]:
    path = file_node.properties.get("path", "")
    path_matches = _keyword_matches(path, _SENSITIVE_PATH_KEYWORDS)
    if not path_matches:
        return SignalScore(score=0.0), ()

    churn_count = _int_property(file_node, "churn_commit_count")
    churn_window = _int_property(file_node, "churn_window_days")
    churn_component = 0.0
    missing_fields: list[str] = []
    if churn_count is None:
        missing_fields.append("churn_commit_count")
    if churn_window is None:
        missing_fields.append("churn_window_days")
    if churn_count is not None and churn_window is not None and churn_window > 0:
        churn_component = min(
            (churn_count * (30.0 / churn_window)) / 10.0, 1.0)

    keyword_component = min(len(path_matches) / 2.0, 1.0)
    score = min((keyword_component * 0.6) + (churn_component * 0.4), 1.0)
    evidence = (
        EvidenceItem(
            evidence_type="risky-change-surface",
            label="Sensitive-path churn",
            value=path,
            source_node_id=file_node.node_id,
            explanation=(
                f"Path matched {', '.join(path_matches)}"
                + (
                    f" and changed {churn_count} times in {churn_window} days."
                    if churn_count is not None and churn_window is not None
                    else "."
                )
            ),
        ),
    )
    return (
        SignalScore(
            score=score,
            is_missing=bool(missing_fields),
            missing_fields=tuple(missing_fields),
        ),
        evidence,
    )


def _unsafe_import_signal(
    file_node: GraphNode,
    context: _GraphSecurityContext,
) -> tuple[SignalScore, tuple[EvidenceItem, ...]]:
    matched_modules: list[tuple[GraphNode, str, tuple[str, ...]]] = []
    for module_node in _contained_nodes(file_node.node_id, "Module", context):
        if module_node.properties.get("language") in {"JavaScript", "TypeScript"}:
            continue
        for edge in context.outgoing(module_node.node_id, "IMPORTS"):
            imported_module = edge.target_id.removeprefix("module-ref:")
            matches = _keyword_matches(
                imported_module, _UNSAFE_IMPORT_KEYWORDS)
            if matches:
                matched_modules.append((module_node, imported_module, matches))

    if not matched_modules:
        return SignalScore(score=0.0), ()

    score = min(sum(len(matches)
                for _, _, matches in matched_modules) / 2.0, 1.0)
    evidence = tuple(
        EvidenceItem(
            evidence_type="unsafe-import",
            label="Suspicious import pattern",
            value=imported_module,
            source_node_id=module_node.node_id,
            explanation=(
                "The module imports a package name that often appears in security-sensitive "
                f"code paths: {', '.join(matches)}."
            ),
        )
        for module_node, imported_module, matches in matched_modules
    )
    return SignalScore(score=score), evidence


def _risky_inheritance_signal(
    file_node: GraphNode,
    context: _GraphSecurityContext,
) -> tuple[SignalScore, tuple[EvidenceItem, ...]]:
    class_nodes = _contained_nodes(file_node.node_id, "Class", context)
    matched_classes: list[tuple[GraphNode, GraphNode, tuple[str, ...]]] = []
    for class_node in class_nodes:
        for edge in context.outgoing(class_node.node_id, "INHERITS"):
            base_class = context.get_node(edge.target_id)
            if base_class is None:
                continue
            matches = _keyword_matches(
                " ".join(
                    (
                        class_node.properties.get("qualified_name", ""),
                        base_class.properties.get("qualified_name", ""),
                    )
                ),
                _SECURITY_INHERITANCE_KEYWORDS,
            )
            if matches:
                matched_classes.append((class_node, base_class, matches))

    if not matched_classes:
        return SignalScore(score=0.0), ()

    score = min(sum(len(matches)
                for _, _, matches in matched_classes) / 2.0, 1.0)
    evidence = tuple(
        EvidenceItem(
            evidence_type="risky-inheritance",
            label="Security-flavored inheritance",
            value=(
                f"{class_node.properties.get('qualified_name', class_node.node_id)} -> "
                f"{base_class.properties.get('qualified_name', base_class.node_id)}"
            ),
            source_node_id=class_node.node_id,
            explanation=(
                "The file defines inheritance around security-oriented class names matching "
                f"{', '.join(matches)}."
            ),
        )
        for class_node, base_class, matches in matched_classes
    )
    return SignalScore(score=score), evidence


def _repository_for_file(
    file_node: GraphNode,
    context: _GraphSecurityContext,
) -> GraphNode | None:
    for edge in context.incoming(file_node.node_id, "CONTAINS"):
        if edge.source_id.startswith("repo:"):
            return context.get_node(edge.source_id)
    return None


def _service_for_repository(
    repository_node: GraphNode,
    context: _GraphSecurityContext,
) -> GraphNode | None:
    for edge in context.outgoing(repository_node.node_id, "IMPLEMENTS"):
        service_node = context.get_node(edge.target_id)
        if service_node is not None and service_node.node_type == "Service":
            return service_node
    return None


def _contained_nodes(
    file_node_id: str,
    node_type: str,
    context: _GraphSecurityContext,
) -> tuple[GraphNode, ...]:
    contained: list[GraphNode] = []
    for module_edge in context.outgoing(file_node_id, "CONTAINS"):
        module_node = context.get_node(module_edge.target_id)
        if module_node is None or module_node.node_type != "Module":
            continue
        if node_type == "Module":
            contained.append(module_node)
            continue
        for child_edge in context.outgoing(module_node.node_id, "CONTAINS"):
            child_node = context.get_node(child_edge.target_id)
            if child_node is not None and child_node.node_type == node_type:
                contained.append(child_node)
    return tuple(sorted(contained, key=lambda node: node.node_id))


def _keyword_matches(value: str, keywords: tuple[str, ...]) -> tuple[str, ...]:
    # Whole words only: "monkey" is not a key and "author" is not auth.
    tokens = set(name_tokens(value))
    return tuple(
        keyword for keyword in keywords if keyword in tokens or f"{keyword}s" in tokens
    )


def _node_reference(node: GraphNode) -> GraphNodeReference:
    return GraphNodeReference(
        node_id=node.node_id,
        node_type=node.node_type,
        labels=node.labels,
    )


def _int_property(node: GraphNode, key: str) -> int | None:
    raw_value = node.properties.get(key)
    if raw_value is None:
        return None
    try:
        return int(raw_value)
    except ValueError:
        return None


def _finding_created_at(file_node: GraphNode, context: _GraphSecurityContext) -> datetime:
    """Return the latest known change to the file, or the epoch without history."""

    timestamps = [
        datetime.fromisoformat(commit.properties["authored_at"].replace("Z", "+00:00"))
        for edge in context.incoming(file_node.node_id, "TOUCHED")
        if (commit := context.get_node(edge.source_id)) is not None
        and "authored_at" in commit.properties
    ]
    return max(timestamps, default=datetime.fromtimestamp(0, UTC))
