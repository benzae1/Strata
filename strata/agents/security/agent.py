"""Deterministic security candidate generation and LLM verification."""

from __future__ import annotations

import json
from dataclasses import dataclass

from strata.agents.hybrid import HybridAgent, cap_confidence, enforce_grounding, provenance_evidence
from strata.agents.security.candidates import (
    _evaluate_file_candidate,
    _SecurityCandidateRecord,
)
from strata.agents.security.context import _GraphSecurityContext
from strata.config.models import StrataConfig
from strata.core.findings import EvidenceItem, Finding, Recommendation, Severity
from strata.graph.store import GraphStore
from strata.llm.client import JSONValue, LLMClient, LLMRequest
from strata.llm.source import SourceLocator, SourceSlice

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
        file_nodes = sorted(graph_store.list_nodes(
            node_type="File"), key=lambda node: node.node_id)

        for file_node in file_nodes:
            record = _evaluate_file_candidate(
                file_node=file_node, context=context, config=config)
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
    source_slices = _collect_source_slices(
        candidate, graph_store=graph_store, locator=locator)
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
        cited_node_ids = tuple(
            reasoning.node_id for reasoning in payload.reasoning)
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
        confidence = cap_confidence(
            max(raw_confidence, _VERIFIED_CONFIDENCE_FLOOR), confidence_cap)
        verification_status = "confirmed"
        summary = (
            "The candidate was LLM-verified against the bounded source slice and appears "
            "reachable enough to keep as a concrete issue."
        )
    else:
        severity = Severity.LOW
        raw_confidence = payload.confidence or _UNCERTAIN_CONFIDENCE_CEILING
        confidence = cap_confidence(
            min(max(raw_confidence, _UNCERTAIN_CONFIDENCE_FLOOR),
                _UNCERTAIN_CONFIDENCE_CEILING),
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
        raise ValueError(
            "Security verification requires a structured object response."
        )

    verdict = payload.get("verdict")
    if verdict not in {"confirmed", "dismissed", "uncertain"}:
        raise ValueError(
            "Security verification verdict must be confirmed, dismissed, or uncertain."
        )

    severity = None
    raw_severity = payload.get("severity")
    if raw_severity is not None:
        try:
            severity = Severity(str(raw_severity))
        except ValueError as exc:
            raise ValueError(
                "Security verification severity must be a supported severity."
            ) from exc

    confidence = None
    raw_confidence = payload.get("confidence")
    if raw_confidence is not None:
        if not isinstance(raw_confidence, int | float):
            raise ValueError(
                "Security verification confidence must be numeric."
            )
        confidence = float(raw_confidence)

    dismissal_reason = payload.get("dismissal_reason")
    if dismissal_reason is not None and (
        not isinstance(dismissal_reason, str)
        or not dismissal_reason.strip()
    ):
        raise ValueError(
            "Security verification dismissal_reason must be a non-empty string."
        )

    raw_fix = payload.get("fix")
    fix = None
    if raw_fix is not None:
        if not isinstance(raw_fix, dict):
            raise ValueError(
                "Security verification fix must be an object."
            )
        summary = raw_fix.get("summary")
        action = raw_fix.get("action")
        priority = raw_fix.get("priority")
        if not all(isinstance(value, str) and value.strip() for value in (summary, action, priority)
                   ):
            raise ValueError(
                "Security verification fix fields must be non-empty strings."
            )
        fix = Recommendation(
            summary=summary,
            action=action,
            priority=priority,
        )

    raw_reasoning = payload.get("reasoning")
    if not isinstance(raw_reasoning, list) or not raw_reasoning:
        raise ValueError(
            "Security verification reasoning must contain at least one citation."
        )
    reasoning: list[_VerificationReasoning] = []
    for item in raw_reasoning:
        if not isinstance(item, dict):
            raise ValueError(
                "Security verification reasoning items must be objects."
            )
        node_id = item.get("node_id")
        start_line = item.get("start_line")
        end_line = item.get("end_line")
        summary = item.get("summary")
        if not isinstance(node_id, str) or not node_id.strip():
            raise ValueError(
                "Security verification reasoning.node_id must be a non-empty string."
            )
        if not isinstance(start_line, int) or start_line <= 0:
            raise ValueError(
                "Security verification reasoning.start_line must be a positive integer."
            )
        if not isinstance(end_line, int) or end_line < start_line:
            raise ValueError(
                "Security verification reasoning.end_line must be >= start_line."
            )
        if not isinstance(summary, str) or not summary.strip():
            raise ValueError(
                "Security verification reasoning.summary must be non-empty."
            )
        reasoning.append(
            _VerificationReasoning(
                node_id=node_id,
                start_line=start_line,
                end_line=end_line,
                summary=summary,
            )
        )

    if verdict == "confirmed" and fix is None:
        raise ValueError(
            "Confirmed security verification requires a concrete fix recommendation."
        )
    if verdict == "dismissed" and dismissal_reason is None:
        raise ValueError(
            "Dismissed security verification requires a dismissal_reason."
        )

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
