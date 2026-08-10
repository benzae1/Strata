"""Deterministic JSON/SARIF exports and minimal CI policy evaluation."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

from strata.core.baseline import Baseline, filter_new_since_baseline
from strata.core.findings import Finding, Severity


@dataclass(frozen=True, slots=True)
class PolicyOutcome:
    status: str
    message: str
    violations: tuple[Finding, ...] = ()


def evaluate_policy(findings: tuple[Finding, ...], *, minimum_severity: Severity = Severity.HIGH, new_only: bool = False, baseline: Baseline | None = None) -> PolicyOutcome:
    if new_only and baseline is None:
        return PolicyOutcome("invalid", "A baseline is required when new_only is enabled.")
    scoped = filter_new_since_baseline(findings, baseline) if new_only and baseline else findings
    order = {Severity.LOW: 0, Severity.MEDIUM: 1, Severity.HIGH: 2, Severity.CRITICAL: 3}
    violations = tuple(item for item in scoped if order[item.severity] >= order[minimum_severity])
    return PolicyOutcome("violation", f"{len(violations)} finding(s) violate policy.", violations) if violations else PolicyOutcome("pass", "No findings violate policy.")


def export_json(findings: tuple[Finding, ...], output: Path) -> None:
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps({"schema_version": 1, "findings": [item.to_dict() for item in sorted(findings, key=lambda item: item.finding_id)]}, indent=2), encoding="utf-8")


def export_sarif(findings: tuple[Finding, ...], output: Path) -> None:
    results = [{"ruleId": item.agent_name, "level": "error" if item.severity in (Severity.HIGH, Severity.CRITICAL) else "warning", "message": {"text": item.title}, "partialFingerprints": {"strata/finding": item.finding_id}} for item in sorted(findings, key=lambda item: item.finding_id)]
    payload = {"version": "2.1.0", "$schema": "https://json.schemastore.org/sarif-2.1.0.json", "runs": [{"tool": {"driver": {"name": "Strata"}}, "results": results}]}
    output.parent.mkdir(parents=True, exist_ok=True); output.write_text(json.dumps(payload, indent=2), encoding="utf-8")
