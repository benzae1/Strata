"""LLM enrichment helpers for debt findings."""

from __future__ import annotations

import json
from dataclasses import dataclass

from strata.agents.hybrid import provenance_evidence
from strata.core.findings import Finding, Recommendation
from strata.llm.client import JSONValue, LLMClient, LLMRequest


@dataclass(frozen=True, slots=True)
class _EnrichmentPayload:
    summary: str
    recommendation_actions: tuple[str, ...]


def _enrich_finding(
    finding: Finding,
    *,
    llm: LLMClient,
    model_id: str,
    max_tokens: int,
    prompt_version: str,
) -> Finding:
    request = _build_enrichment_request(
        finding,
        model_id=model_id,
        max_tokens=max_tokens,
        prompt_version=prompt_version,
    )

    response = llm.complete(request)

    payload = _validate_enrichment_payload(
        response.structured_payload,
        recommendation_count=len(finding.recommendations),
    )

    rewritten_recommendations = tuple(
        Recommendation(
            summary=recommendation.summary,
            action=action,
            priority=recommendation.priority,
        )
        for recommendation, action in zip(
            finding.recommendations,
            payload.recommendation_actions,
            strict=True,
        )
    )

    return Finding(
        finding_id=finding.finding_id,
        rule_id=finding.rule_id,
        agent_name=finding.agent_name,
        title=finding.title,
        severity=finding.severity,
        confidence=finding.confidence,
        affected_nodes=finding.affected_nodes,
        summary=payload.summary,
        evidence=finding.evidence
        + (
            provenance_evidence(
                "llm-enriched",
                model=response.model_id,
                prompt_version=prompt_version,
            ),
        ),
        recommendations=rewritten_recommendations,
        created_at=finding.created_at,
    )


def _build_enrichment_request(
    finding: Finding,
    *,
    model_id: str,
    max_tokens: int,
    prompt_version: str,
) -> LLMRequest:
    recommendation_count = len(finding.recommendations)

    payload = {
        "title": finding.title,
        "severity": finding.severity.value,
        "current_summary": finding.summary,
        "evidence": [
            {
                "type": item.evidence_type,
                "label": item.label,
                "value": item.value,
                "explanation": item.explanation,
            }
            for item in finding.evidence
        ],
        "recommendations": [
            {
                "summary": recommendation.summary,
                "action": recommendation.action,
                "priority": recommendation.priority,
            }
            for recommendation in finding.recommendations
        ],
    }

    return LLMRequest(
        system_prompt=(
            "You rewrite debt findings into clearer, more specific prose. "
            "Use only the supplied evidence. Do not change severity, scores, "
            "confidence, affected nodes, or recommendation intent."
        ),
        user_content=json.dumps(
            payload,
            sort_keys=True,
        ),
        json_schema={
            "type": "object",
            "properties": {
                "summary": {
                    "type": "string",
                },
                "recommendation_actions": {
                    "type": "array",
                    "items": {
                        "type": "string",
                    },
                    "minItems": recommendation_count,
                    "maxItems": recommendation_count,
                },
            },
            "required": [
                "summary",
                "recommendation_actions",
            ],
            "additionalProperties": False,
        },
        model_id=model_id,
        max_tokens=max_tokens,
        prompt_version=prompt_version,
    )


def _validate_enrichment_payload(
    payload: JSONValue | None,
    *,
    recommendation_count: int,
) -> _EnrichmentPayload:
    if not isinstance(payload, dict):
        raise ValueError(
            "Debt enrichment requires a structured object response."
        )

    summary = payload.get("summary")
    actions = payload.get("recommendation_actions")

    if not isinstance(summary, str) or not summary.strip():
        raise ValueError(
            "Debt enrichment response must include a non-empty summary."
        )

    if (
        not isinstance(actions, list)
        or len(actions) != recommendation_count
    ):
        raise ValueError(
            "Debt enrichment response must rewrite every "
            "recommendation action."
        )

    if not all(
        isinstance(action, str) and action.strip()
        for action in actions
    ):
        raise ValueError(
            "Debt enrichment recommendation actions must be "
            "non-empty strings."
        )

    return _EnrichmentPayload(
        summary=summary,
        recommendation_actions=tuple(actions),
    )
