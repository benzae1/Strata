"""Findings built from security signals located in source code."""

from __future__ import annotations

from collections import defaultdict

from strata.agents.security.candidates import (
    _finding_created_at,
    _node_reference,
    _repository_for_file,
    _sensitive_dependency_signal,
    _service_for_repository,
)
from strata.agents.security.context import _GraphSecurityContext
from strata.core.findings import EvidenceItem, Finding, FindingLocation, Recommendation, Severity
from strata.core.languages import is_test_path
from strata.graph.models import GraphNode

# A syntactic match shows the pattern exists, not that it is reachable or exploitable.
_PATTERN_CONFIDENCE = 0.6
_TEST_CONFIDENCE = 0.3

_ADVICE = {
    "python.aws-access-key": "Revoke the key and load credentials from a secret store.",
    "python.dynamic-code": "Replace dynamic evaluation with explicit parsing or dispatch.",
    "python.hardcoded-secret": "Rotate the value and load it from a secret store.",
    "python.insecure-tempfile": "Use tempfile.mkstemp or NamedTemporaryFile.",
    "python.shell-command": "Pass an argument list without a shell.",
    "python.sql-string-building": "Use bound query parameters.",
    "python.tls-verification-disabled": "Enable certificate verification.",
    "python.unsafe-deserialization": "Use a data-only format such as JSON.",
    "python.unsafe-yaml": "Use yaml.safe_load.",
    "python.weak-hash": "Use SHA-256, or pass usedforsecurity=False for non-security use.",
}


def build_code_findings(context: _GraphSecurityContext) -> tuple[Finding, ...]:
    """Return one finding per file, rule, and enclosing symbol."""

    groups: dict[tuple[str, str, str, str], list[GraphNode]] = defaultdict(list)
    for node in context.nodes_by_id.values():
        if node.node_type == "SecuritySignal":
            properties = node.properties
            key = (
                properties["file_id"],
                properties["tool"],
                properties["rule_id"],
                properties["symbol"],
            )
            groups[key].append(node)

    findings: list[Finding] = []
    for (file_id, tool, rule_id, symbol), signals in sorted(groups.items()):
        file_node = context.get_node(file_id)
        if file_node is None:
            continue
        findings.append(_build_finding(file_node, tool, rule_id, symbol, signals, context))
    findings.sort(key=lambda item: (-item.severity.rank, -item.confidence, item.finding_id))
    return tuple(findings)


def _build_finding(
    file_node: GraphNode,
    tool: str,
    rule_id: str,
    symbol: str,
    signals: list[GraphNode],
    context: _GraphSecurityContext,
) -> Finding:
    path = file_node.properties.get("path", file_node.node_id)
    in_test = is_test_path(path)
    severity = max(
        (Severity(signal.properties["severity"]) for signal in signals),
        key=lambda item: item.rank,
    )
    signals = sorted(signals, key=lambda item: (int(item.properties["line"]), item.node_id))
    first = signals[0].properties
    location = _location_label(path, first["line"])
    evidence = [
        EvidenceItem(
            evidence_type="code-pattern",
            label=f"{tool} {rule_id}",
            value=_location_label(path, signal.properties["line"]),
            source_node_id=signal.node_id,
            explanation=signal.properties["message"],
        )
        for signal in signals
    ]
    repository = _repository_for_file(file_node, context)
    service = _service_for_repository(repository, context) if repository is not None else None
    if service is not None:
        evidence.extend(_sensitive_dependency_signal(service, context)[1])
    evidence.append(
        EvidenceItem(
            evidence_type="verification-status",
            label="Verification status",
            value="unverified",
            source_node_id=file_node.node_id,
            explanation="A pattern match; reachability and input trust were not analyzed.",
        )
    )
    where = f" in {symbol}" if symbol else ""
    return Finding.create(
        agent_name="security",
        rule_id=f"{tool}/{rule_id}",
        identity_parts=(symbol,),
        title=f"{rule_id}{where}: {path}",
        severity=Severity.LOW if in_test else severity,
        confidence=_TEST_CONFIDENCE if in_test else _PATTERN_CONFIDENCE,
        affected_nodes=(_node_reference(file_node),),
        summary=f"{first['message']} First match at {location}.",
        evidence=tuple(evidence),
        recommendations=(
            Recommendation(
                summary="Review the flagged code",
                action=_ADVICE.get(rule_id, f"Follow the {tool} guidance for {rule_id}."),
                priority="high" if severity.rank >= Severity.HIGH.rank else "medium",
            ),
        ),
        created_at=_finding_created_at(file_node, context),
        locations=tuple(
            FindingLocation(path, line or None)
            for line in sorted({int(signal.properties["line"]) for signal in signals})
        ),
    )


def _location_label(path: str, line: str) -> str:
    return f"{path}:{line}" if line != "0" else path
