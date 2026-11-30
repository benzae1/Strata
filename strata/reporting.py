"""Deterministic JSON/SARIF exports and minimal CI policy evaluation."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import quote

from strata.core.baseline import Baseline, filter_new_since_baseline
from strata.core.findings import Finding, FindingLocation, Severity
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


def load_baseline(path: Path) -> Baseline:
    """Read a baseline from an earlier Strata JSON export."""
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(payload, dict) or payload.get("schema_version") != 1:
            raise ValueError("Expected a Strata JSON export with schema version 1.")
        if not isinstance(payload.get("findings"), list):
            raise ValueError("Expected a findings list.")
        return Baseline(tuple(Finding.from_dict(item) for item in payload["findings"]), ())
    except (OSError, KeyError, TypeError, AttributeError, ValueError) as exc:
        raise ValueError(f"Cannot read baseline {path}: {exc}") from exc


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
    results = [_sarif_result(item) for item in sorted(findings, key=lambda item: item.finding_id)]
    payload = {
        "version": "2.1.0",
        "$schema": "https://json.schemastore.org/sarif-2.1.0.json",
        "runs": [{"tool": {"driver": {"name": "Strata"}}, "results": results}],
    }
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(payload, indent=2), encoding="utf-8")


def _sarif_result(finding: Finding) -> dict[str, object]:
    result: dict[str, object] = {
        "ruleId": f"{finding.agent_name}/{finding.rule_id}"
        if finding.rule_id else finding.agent_name,
        "level": "error" if finding.severity.rank >= Severity.HIGH.rank else "warning",
        "message": {"text": finding.title},
        "partialFingerprints": {"strata/finding": finding.finding_id},
    }
    locations = finding.locations or _legacy_locations(finding)
    if locations:
        result["locations"] = [
            {"physicalLocation": _physical_location(item)} for item in locations
        ]
    return result


def _physical_location(location: FindingLocation) -> dict[str, object]:
    physical: dict[str, object] = {"artifactLocation": {"uri": quote(location.path)}}
    if location.line is not None:
        physical["region"] = {"startLine": location.line}
    return physical


def _legacy_locations(finding: Finding) -> tuple[FindingLocation, ...]:
    locations: list[FindingLocation] = []
    for evidence in finding.evidence:
        if evidence.evidence_type != "code-pattern":
            continue
        path, _, line = evidence.value.rpartition(":")
        try:
            locations.append(FindingLocation(path, int(line)))
        except ValueError:
            continue
    if locations:
        return tuple(dict.fromkeys(locations))

    debt_suffix = f" is {finding.severity.value}-risk technical debt"
    if finding.rule_id == "file-debt" and finding.title.endswith(debt_suffix):
        path = finding.title.removesuffix(debt_suffix)
    elif finding.rule_id == "review-candidate" and finding.title.startswith(
        "Security review candidate: "
    ):
        path = finding.title.removeprefix("Security review candidate: ")
    else:
        return ()
    try:
        return (FindingLocation(path),)
    except ValueError:
        return ()
