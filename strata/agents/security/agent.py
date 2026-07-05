"""Deterministic security candidate generation and LLM verification."""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import UTC, datetime

from strata.agents.hybrid import HybridAgent, cap_confidence, enforce_grounding, provenance_evidence
from strata.agents.security.signals import (
    SecuritySignalSet,
    SignalScore,
    calculate_weighted_security_score,
)
from strata.config.models import StrataConfig
from strata.core.findings import EvidenceItem, Finding, Recommendation, Severity
from strata.core.references import GraphNodeReference
from strata.graph.models import GraphEdge, GraphNode
from strata.graph.store import GraphStore
from strata.llm.client import JSONValue, LLMClient, LLMRequest, LLMResponse
from strata.llm.source import SourceLocator, SourceSlice

_SENSITIVE_RESOURCE_KEYWORDS = (
    "auth",
    "credential",
    "database",
    "db",
    "kms",
    "key",
    "mysql",
    "oauth",
    "password",
    "permission",
    "postgres",
    "redis",
    "secret",
    "sso",
    "token",
    "vault",
)
_SENSITIVE_PATH_KEYWORDS = (
    "auth",
    "crypto",
    "credential",
    "permission",
    "secret",
    "token",
)
_UNSAFE_IMPORT_KEYWORDS = (
    "marshal",
    "pickle",
    "subprocess",
    "telnetlib",
)
_SECURITY_INHERITANCE_KEYWORDS = (
    "auth",
    "credential",
    "permission",
    "policy",
    "principal",
    "role",
    "token",
)
_VERIFIED_CONFIDENCE_FLOOR = 0.55
_VERIFIED_CONFIDENCE_DEFAULT = 0.72
_UNCERTAIN_CONFIDENCE_FLOOR = 0.20
_UNCERTAIN_CONFIDENCE_CEILING = 0.35
_MAX_SOURCE_SLICES = 6


class DeterministicSecurityCandidateAgent(HybridAgent):
    """Surface low-confidence candidates, then optionally verify them with an LLM."""

    name = "security"

    def __init__(
        self,
        *,
        llm: LLMClient | None = None,
        source_locator: SourceLocator | None = None,
    ) -> None:
        super().__init__(llm=llm)
        self._source_locator = source_locator
        self._last_dismissals: tuple[SecurityCandidateDismissal, ...] = ()

    @property
    def last_dismissals(self) -> tuple[SecurityCandidateDismissal, ...]:
        """Return the dismissals recorded during the most recent verified run."""

        return self._last_dismissals

    def analyze(
        self,
        *,
        graph_store: GraphStore,
        config: StrataConfig,
    ) -> tuple[Finding, ...]:
        if not config.agents.security.enabled:
            return ()

        context = _GraphSecurityContext.from_store(graph_store)
        candidates: list[_SecurityCandidateRecord] = []
        file_nodes = sorted(graph_store.list_nodes(node_type="File"), key=lambda node: node.node_id)

        for file_node in file_nodes:
            record = _evaluate_file_candidate(file_node=file_node, context=context, config=config)
            if record is not None:
                candidates.append(record)

        candidates.sort(
            key=lambda record: (
                -record.score,
                record.finding.finding_id,
            )
        )
        return tuple(record.finding for record in candidates)

    def run(
        self,
        *,
        graph_store: GraphStore,
        config: StrataConfig,
    ) -> tuple[Finding, ...]:
        deterministic = self.analyze(graph_store=graph_store, config=config)
        self._last_dismissals = ()
        if self.llm is None or not self._agent_llm_config(config).enabled:
            return deterministic
        return self.generate(
            graph_store=graph_store,
            deterministic=deterministic,
            llm=self.llm,
            config=config,
        )

    def generate(
        self,
        *,
        graph_store: GraphStore,
        deterministic: tuple[Finding, ...],
        llm: LLMClient,
        config: StrataConfig,
    ) -> tuple[Finding, ...]:
        llm_config = config.llm
        if not llm_config.enabled or llm_config.model is None or llm_config.prompt_version is None:
            return deterministic

        agent_llm = config.agents.security.llm
        if not deterministic:
            return ()

        locator = self._source_locator or SourceLocator(config)
        model_id = agent_llm.model or llm_config.model
        verification_cap = min(agent_llm.max_findings, len(deterministic))
        retained: list[Finding] = []
        dismissals: list[SecurityCandidateDismissal] = []

        for index, candidate in enumerate(deterministic):
            if index >= verification_cap:
                retained.append(candidate)
                continue

            try:
                verified = _verify_candidate(
                    candidate,
                    graph_store=graph_store,
                    locator=locator,
                    llm=llm,
                    model_id=model_id,
                    max_tokens=llm_config.max_output_tokens,
                    prompt_version=llm_config.prompt_version,
                    confidence_cap=agent_llm.confidence_cap,
                )
            except Exception:
                retained.append(candidate)
                continue

            if verified.dismissal is not None:
                dismissals.append(verified.dismissal)
                continue
            if verified.retained is not None:
                retained.append(verified.retained)
                continue
            retained.append(candidate)

        self._last_dismissals = tuple(dismissals)
        return tuple(retained)


@dataclass(frozen=True, slots=True)
class SecurityCandidateDismissal:
    """Audit record for a candidate suppressed during LLM verification."""

    finding_id: str
    reason: str
    source_node_ids: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class _SecurityCandidateRecord:
    finding: Finding
    score: float


@dataclass(frozen=True, slots=True)
class _VerificationReasoning:
    node_id: str
    start_line: int
    end_line: int
    summary: str


@dataclass(frozen=True, slots=True)
class _VerificationPayload:
    verdict: str
    severity: Severity | None
    confidence: float | None
    dismissal_reason: str | None
    fix: Recommendation | None
    reasoning: tuple[_VerificationReasoning, ...]


@dataclass(frozen=True, slots=True)
class _VerificationResult:
    retained: Finding | None = None
    dismissal: SecurityCandidateDismissal | None = None


@dataclass(frozen=True, slots=True)
class _GraphSecurityContext:
    nodes_by_id: dict[str, GraphNode]
    edges_by_type: dict[str, tuple[GraphEdge, ...]]
    incoming_edges_by_target: dict[str, tuple[GraphEdge, ...]]
    outgoing_edges_by_source: dict[str, tuple[GraphEdge, ...]]

    @classmethod
    def from_store(cls, graph_store: GraphStore) -> _GraphSecurityContext:
        nodes = {node.node_id: node for node in graph_store.list_nodes()}
        all_edges = tuple(graph_store.list_edges())
        edges_by_type: dict[str, list[GraphEdge]] = {}
        incoming: dict[str, list[GraphEdge]] = {}
        outgoing: dict[str, list[GraphEdge]] = {}

        for edge in all_edges:
            edges_by_type.setdefault(edge.edge_type, []).append(edge)
            incoming.setdefault(edge.target_id, []).append(edge)
            outgoing.setdefault(edge.source_id, []).append(edge)

        return cls(
            nodes_by_id=nodes,
            edges_by_type={
                edge_type: tuple(sorted(edges, key=_edge_sort_key))
                for edge_type, edges in edges_by_type.items()
            },
            incoming_edges_by_target={
                node_id: tuple(sorted(edges, key=_edge_sort_key))
                for node_id, edges in incoming.items()
            },
            outgoing_edges_by_source={
                node_id: tuple(sorted(edges, key=_edge_sort_key))
                for node_id, edges in outgoing.items()
            },
        )

    def get_node(self, node_id: str) -> GraphNode | None:
        return self.nodes_by_id.get(node_id)

    def outgoing(self, node_id: str, edge_type: str) -> tuple[GraphEdge, ...]:
        return tuple(
            edge
            for edge in self.outgoing_edges_by_source.get(node_id, ())
            if edge.edge_type == edge_type
        )

    def incoming(self, node_id: str, edge_type: str) -> tuple[GraphEdge, ...]:
        return tuple(
            edge
            for edge in self.incoming_edges_by_target.get(node_id, ())
            if edge.edge_type == edge_type
        )


def _verify_candidate(
    candidate: Finding,
    *,
    graph_store: GraphStore,
    locator: SourceLocator,
    llm: LLMClient,
    model_id: str,
    max_tokens: int,
    prompt_version: str,
    confidence_cap: float,
) -> _VerificationResult:
    source_slices = _collect_source_slices(candidate, graph_store=graph_store, locator=locator)
    if not source_slices:
        return _VerificationResult(retained=candidate)

    request = _build_verification_request(
        candidate,
        source_slices=source_slices,
        model_id=model_id,
        max_tokens=max_tokens,
        prompt_version=prompt_version,
    )
    response = llm.complete(request)
    payload = _validate_verification_payload(response.structured_payload)
    if not _reasoning_within_source_slices(payload.reasoning, source_slices):
        return _VerificationResult(retained=candidate)
    allowed_node_ids = _allowed_node_ids(candidate, source_slices)

    if payload.verdict == "dismissed":
        reason = payload.dismissal_reason or "The model dismissed the candidate without a reason."
        cited_node_ids = tuple(reasoning.node_id for reasoning in payload.reasoning)
        return _VerificationResult(
            dismissal=SecurityCandidateDismissal(
                finding_id=candidate.finding_id,
                reason=reason,
                source_node_ids=cited_node_ids,
            )
        )

    retained = _apply_verification_payload(
        candidate,
        payload=payload,
        model_id=response.model_id,
        prompt_version=prompt_version,
        confidence_cap=confidence_cap,
    )
    if not enforce_grounding(retained, allowed_node_ids):
        return _VerificationResult(retained=candidate)
    return _VerificationResult(retained=retained)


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

    dependency_signal, dependency_evidence = _sensitive_dependency_signal(service, context)
    call_signal, call_evidence = _call_path_signal(file_node, service, dependency_signal, context)
    churn_signal, churn_evidence = _risky_change_signal(file_node)
    import_signal, import_evidence = _unsafe_import_signal(file_node, context)
    inheritance_signal, inheritance_evidence = _risky_inheritance_signal(file_node, context)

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
        created_at=_finding_created_at(file_node),
    )
    return _SecurityCandidateRecord(finding=finding, score=weighted.score)


def _apply_verification_payload(
    candidate: Finding,
    *,
    payload: _VerificationPayload,
    model_id: str,
    prompt_version: str,
    confidence_cap: float,
) -> Finding:
    reasoning_evidence = tuple(
        EvidenceItem(
            evidence_type="verification-reasoning",
            label="Verification reasoning",
            value=f"lines {reasoning.start_line}-{reasoning.end_line}",
            source_node_id=reasoning.node_id,
            explanation=reasoning.summary,
        )
        for reasoning in payload.reasoning
    )

    verified_recommendations = candidate.recommendations
    if payload.verdict == "confirmed" and payload.fix is not None:
        verified_recommendations = candidate.recommendations + (payload.fix,)

    if payload.verdict == "confirmed":
        severity = payload.severity or Severity.MEDIUM
        if severity == Severity.LOW:
            severity = Severity.MEDIUM
        raw_confidence = payload.confidence or _VERIFIED_CONFIDENCE_DEFAULT
        confidence = cap_confidence(max(raw_confidence, _VERIFIED_CONFIDENCE_FLOOR), confidence_cap)
        verification_status = "confirmed"
        summary = (
            "The candidate was LLM-verified against the bounded source slice and appears "
            "reachable enough to keep as a concrete issue."
        )
    else:
        severity = Severity.LOW
        raw_confidence = payload.confidence or _UNCERTAIN_CONFIDENCE_CEILING
        confidence = cap_confidence(
            min(max(raw_confidence, _UNCERTAIN_CONFIDENCE_FLOOR), _UNCERTAIN_CONFIDENCE_CEILING),
            confidence_cap,
        )
        verification_status = "uncertain"
        summary = (
            "The candidate remains uncertain after bounded LLM verification and still "
            "needs human review."
        )

    evidence = tuple(
        item
        for item in candidate.evidence
        if item.evidence_type != "verification-status" and item.evidence_type != "provenance"
    ) + (
        EvidenceItem(
            evidence_type="verification-status",
            label="Verification status",
            value=verification_status,
            source_node_id=candidate.affected_nodes[-1].node_id,
            explanation="Set during the LLM verification phase.",
        ),
    ) + reasoning_evidence + (
        provenance_evidence(
            "llm-verified",
            model=model_id,
            prompt_version=prompt_version,
        ),
    )

    return Finding(
        finding_id=candidate.finding_id,
        agent_name=candidate.agent_name,
        title=candidate.title,
        severity=severity,
        confidence=confidence,
        affected_nodes=candidate.affected_nodes,
        summary=summary,
        evidence=evidence,
        recommendations=verified_recommendations,
        created_at=candidate.created_at,
    )


def _build_verification_request(
    candidate: Finding,
    *,
    source_slices: tuple[tuple[str, SourceSlice], ...],
    model_id: str,
    max_tokens: int,
    prompt_version: str,
) -> LLMRequest:
    user_payload = {
        "finding": {
            "finding_id": candidate.finding_id,
            "title": candidate.title,
            "severity": candidate.severity.value,
            "confidence": candidate.confidence,
            "summary": candidate.summary,
            "affected_nodes": [
                {
                    "node_id": node.node_id,
                    "node_type": node.node_type,
                }
                for node in candidate.affected_nodes
            ],
            "evidence": [
                {
                    "evidence_type": item.evidence_type,
                    "label": item.label,
                    "value": item.value,
                    "source_node_id": item.source_node_id,
                    "explanation": item.explanation,
                }
                for item in candidate.evidence
                if item.evidence_type != "provenance"
            ],
        },
        "source_slices": [
            {
                "node_id": node_id,
                "repository_id": source_slice.repository_id,
                "file_path": source_slice.file_path.as_posix(),
                "start_line": source_slice.start_line,
                "end_line": source_slice.end_line,
                "text": source_slice.text,
            }
            for node_id, source_slice in source_slices
        ],
        "allowed_node_ids": sorted(
            {
                node.node_id
                for node in candidate.affected_nodes
            }
            | {
                item.source_node_id
                for item in candidate.evidence
                if item.source_node_id is not None
            }
            | {node_id for node_id, _ in source_slices}
        ),
    }
    return LLMRequest(
        system_prompt=(
            "You verify a security review candidate using only the supplied structured evidence "
            "and bounded source slices. Decide whether the issue is confirmed, dismissed, or "
            "uncertain. Every cited node_id must come from allowed_node_ids and every line "
            "reference must fall within the supplied source_slices."
        ),
        user_content=json.dumps(user_payload, sort_keys=True),
        json_schema={
            "type": "object",
            "properties": {
                "verdict": {
                    "type": "string",
                    "enum": ["confirmed", "dismissed", "uncertain"],
                },
                "severity": {
                    "type": "string",
                    "enum": ["low", "medium", "high", "critical"],
                },
                "confidence": {"type": "number"},
                "dismissal_reason": {"type": "string"},
                "fix": {
                    "type": "object",
                    "properties": {
                        "summary": {"type": "string"},
                        "action": {"type": "string"},
                        "priority": {"type": "string"},
                    },
                    "required": ["summary", "action", "priority"],
                    "additionalProperties": False,
                },
                "reasoning": {
                    "type": "array",
                    "minItems": 1,
                    "items": {
                        "type": "object",
                        "properties": {
                            "node_id": {"type": "string"},
                            "start_line": {"type": "integer"},
                            "end_line": {"type": "integer"},
                            "summary": {"type": "string"},
                        },
                        "required": ["node_id", "start_line", "end_line", "summary"],
                        "additionalProperties": False,
                    },
                },
            },
            "required": ["verdict", "reasoning"],
            "additionalProperties": False,
        },
        model_id=model_id,
        max_tokens=max_tokens,
        prompt_version=prompt_version,
    )


def _validate_verification_payload(payload: JSONValue | None) -> _VerificationPayload:
    if not isinstance(payload, dict):
        raise ValueError("Security verification requires a structured object response.")

    verdict = payload.get("verdict")
    if verdict not in {"confirmed", "dismissed", "uncertain"}:
        raise ValueError("Security verification verdict must be confirmed, dismissed, or uncertain.")

    severity = None
    raw_severity = payload.get("severity")
    if raw_severity is not None:
        try:
            severity = Severity(str(raw_severity))
        except ValueError as exc:
            raise ValueError("Security verification severity must be a supported severity.") from exc

    confidence = None
    raw_confidence = payload.get("confidence")
    if raw_confidence is not None:
        if not isinstance(raw_confidence, int | float):
            raise ValueError("Security verification confidence must be numeric.")
        confidence = float(raw_confidence)

    dismissal_reason = payload.get("dismissal_reason")
    if dismissal_reason is not None and (not isinstance(dismissal_reason, str) or not dismissal_reason.strip()):
        raise ValueError("Security verification dismissal_reason must be a non-empty string.")

    raw_fix = payload.get("fix")
    fix = None
    if raw_fix is not None:
        if not isinstance(raw_fix, dict):
            raise ValueError("Security verification fix must be an object.")
        summary = raw_fix.get("summary")
        action = raw_fix.get("action")
        priority = raw_fix.get("priority")
        if not all(isinstance(value, str) and value.strip() for value in (summary, action, priority)):
            raise ValueError("Security verification fix fields must be non-empty strings.")
        fix = Recommendation(
            summary=summary,
            action=action,
            priority=priority,
        )

    raw_reasoning = payload.get("reasoning")
    if not isinstance(raw_reasoning, list) or not raw_reasoning:
        raise ValueError("Security verification reasoning must contain at least one citation.")
    reasoning: list[_VerificationReasoning] = []
    for item in raw_reasoning:
        if not isinstance(item, dict):
            raise ValueError("Security verification reasoning items must be objects.")
        node_id = item.get("node_id")
        start_line = item.get("start_line")
        end_line = item.get("end_line")
        summary = item.get("summary")
        if not isinstance(node_id, str) or not node_id.strip():
            raise ValueError("Security verification reasoning.node_id must be a non-empty string.")
        if not isinstance(start_line, int) or start_line <= 0:
            raise ValueError("Security verification reasoning.start_line must be a positive integer.")
        if not isinstance(end_line, int) or end_line < start_line:
            raise ValueError("Security verification reasoning.end_line must be >= start_line.")
        if not isinstance(summary, str) or not summary.strip():
            raise ValueError("Security verification reasoning.summary must be non-empty.")
        reasoning.append(
            _VerificationReasoning(
                node_id=node_id,
                start_line=start_line,
                end_line=end_line,
                summary=summary,
            )
        )

    if verdict == "confirmed" and fix is None:
        raise ValueError("Confirmed security verification requires a concrete fix recommendation.")
    if verdict == "dismissed" and dismissal_reason is None:
        raise ValueError("Dismissed security verification requires a dismissal_reason.")

    return _VerificationPayload(
        verdict=verdict,
        severity=severity,
        confidence=confidence,
        dismissal_reason=dismissal_reason,
        fix=fix,
        reasoning=tuple(reasoning),
    )


def _collect_source_slices(
    candidate: Finding,
    *,
    graph_store: GraphStore,
    locator: SourceLocator,
) -> tuple[tuple[str, SourceSlice], ...]:
    ordered_node_ids: list[str] = []
    seen: set[str] = set()

    for node in candidate.affected_nodes:
        if node.node_id not in seen:
            seen.add(node.node_id)
            ordered_node_ids.append(node.node_id)
    for evidence_item in candidate.evidence:
        if evidence_item.source_node_id is None or evidence_item.source_node_id in seen:
            continue
        seen.add(evidence_item.source_node_id)
        ordered_node_ids.append(evidence_item.source_node_id)

    collected: list[tuple[str, SourceSlice]] = []
    for node_id in ordered_node_ids:
        if len(collected) >= _MAX_SOURCE_SLICES:
            break
        graph_node = graph_store.get_node(node_id)
        if graph_node is None:
            continue
        source_slice = locator.locate(graph_node, graph_store)
        if source_slice is None:
            continue
        collected.append((node_id, source_slice))
    return tuple(collected)


def _reasoning_within_source_slices(
    reasoning: tuple[_VerificationReasoning, ...],
    source_slices: tuple[tuple[str, SourceSlice], ...],
) -> bool:
    source_ranges = {
        node_id: (source_slice.start_line, source_slice.end_line)
        for node_id, source_slice in source_slices
    }
    for item in reasoning:
        line_range = source_ranges.get(item.node_id)
        if line_range is None:
            return False
        start_line, end_line = line_range
        if item.start_line < start_line or item.end_line > end_line:
            return False
    return True


def _allowed_node_ids(
    candidate: Finding,
    source_slices: tuple[tuple[str, SourceSlice], ...],
) -> frozenset[str]:
    return frozenset(
        {
            node.node_id for node in candidate.affected_nodes
        }
        | {
            item.source_node_id
            for item in candidate.evidence
            if item.source_node_id is not None
        }
        | {node_id for node_id, _ in source_slices}
    )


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

    score = min(sum(len(matches) for _, matches in matched_resources) / 3.0, 1.0)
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
            value=function_node.properties.get("qualified_name", function_node.node_id),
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
        churn_component = min((churn_count * (30.0 / churn_window)) / 10.0, 1.0)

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
        for edge in context.outgoing(module_node.node_id, "IMPORTS"):
            imported_module = edge.target_id.removeprefix("module-ref:")
            matches = _keyword_matches(imported_module, _UNSAFE_IMPORT_KEYWORDS)
            if matches:
                matched_modules.append((module_node, imported_module, matches))

    if not matched_modules:
        return SignalScore(score=0.0), ()

    score = min(sum(len(matches) for _, _, matches in matched_modules) / 2.0, 1.0)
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

    score = min(sum(len(matches) for _, _, matches in matched_classes) / 2.0, 1.0)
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
    normalized = value.lower()
    return tuple(keyword for keyword in keywords if keyword in normalized)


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


def _finding_created_at(file_node: GraphNode) -> datetime:
    timestamp = file_node.properties.get("updated_at")
    if timestamp is not None:
        try:
            return datetime.fromisoformat(timestamp.replace("Z", "+00:00"))
        except ValueError:
            pass
    return datetime(2026, 1, 1, tzinfo=UTC)


def _edge_sort_key(edge: GraphEdge) -> tuple[str, str, tuple[str, ...]]:
    return (edge.source_id, edge.target_id, edge.key_parts)
