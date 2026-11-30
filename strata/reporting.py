"""Deterministic JSON/SARIF exports and minimal CI policy evaluation."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

from strata.core.baseline import Baseline, filter_new_since_baseline
from strata.core.findings import Finding, Severity
from strata.core.history import FindingHistory


@dataclass(frozen=True, slots=True)
class PolicyOutcome:
    status: str
    message: str
    violations: tuple[Finding, ...] = ()


def evaluate_policy(
    findings: tuple[Finding, ...],
    *,
    minimum_severity: Severity = Severity.HIGH,
    new_only: bool = False,
    baseline: Baseline | None = None,
    history: FindingHistory | None = None,
) -> PolicyOutcome:
    """Evaluate findings, excluding those covered by an active triage decision."""

    if new_only and baseline is None:
        return PolicyOutcome("invalid", "A baseline is required when new_only is enabled.")
    scoped = filter_new_since_baseline(findings, baseline) if new_only and baseline else findings
    relevant = [item for item in scoped if item.severity.rank >= minimum_severity.rank]
    violations = tuple(item for item in relevant if not _is_suppressed(item, history))
    suppressed = len(relevant) - len(violations)
    note = f" ({suppressed} suppressed by triage)" if suppressed else ""
    if violations:
        return PolicyOutcome(
            "violation", f"{len(violations)} finding(s) violate policy{note}.", violations
        )
    return PolicyOutcome("pass", f"No findings violate policy{note}.")


def _is_suppressed(finding: Finding, history: FindingHistory | None) -> bool:
    record = history.records.get(finding.finding_id) if history is not None else None
    return record is not None and record.is_suppressed(severity=finding.severity)


def export_json(findings: tuple[Finding, ...], output: Path) -> None:
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "findings": [
                    item.to_dict() for item in sorted(findings, key=lambda item: item.finding_id)
                ],
            },
            indent=2,
        ),
        encoding="utf-8",
    )


def export_sarif(findings: tuple[Finding, ...], output: Path) -> None:
    results = [
        {
            "ruleId": f"{item.agent_name}/{item.rule_id}" if item.rule_id else item.agent_name,
            "level": "error" if item.severity in (Severity.HIGH, Severity.CRITICAL) else "warning",
            "message": {"text": item.title},
            "partialFingerprints": {"strata/finding": item.finding_id},
        }
        for item in sorted(findings, key=lambda item: item.finding_id)
    ]
    payload = {
        "version": "2.1.0",
        "$schema": "https://json.schemastore.org/sarif-2.1.0.json",
        "runs": [{"tool": {"driver": {"name": "Strata"}}, "results": results}],
    }
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(payload, indent=2), encoding="utf-8")
