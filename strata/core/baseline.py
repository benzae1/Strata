"""
Baseline selection + finding filtering utilities for Strata.

Provides:
- Baseline selection helpers
- Filtering: new, resolved, unchanged
- Run comparison utilities
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass

from strata.core.findings import Finding
from strata.core.history import FindingHistoryRecord, FindingLifecycle


@dataclass(frozen=True, slots=True)
class Baseline:
    """Represents a baseline run for comparison."""
    findings: tuple[Finding, ...]
    history: tuple[FindingHistoryRecord, ...]


# ----------------------------------------------------------------------
# Baseline selection
# ----------------------------------------------------------------------

def select_baseline(
    all_history: Iterable[FindingHistoryRecord],
    all_findings: Iterable[Finding],
) -> Baseline:
    """
    Select a baseline for comparison.

    For C3, the baseline is simply:
    - all findings that are OPEN at the time of selection
    - their corresponding history records
    """

    history_map = {h.finding_id: h for h in all_history}

    baseline_findings = []
    baseline_history = []

    for f in all_findings:
        rec = history_map.get(f.finding_id)
        if rec and rec.lifecycle == FindingLifecycle.OPEN:
            baseline_findings.append(f)
            baseline_history.append(rec)

    return Baseline(
        findings=tuple(baseline_findings),
        history=tuple(baseline_history),
    )


# ----------------------------------------------------------------------
# Filtering helpers
# ----------------------------------------------------------------------

def filter_new_since_baseline(
    current: Iterable[Finding],
    baseline: Baseline,
) -> tuple[Finding, ...]:
    baseline_ids = {f.finding_id for f in baseline.findings}
    return tuple(f for f in current if f.finding_id not in baseline_ids)


def filter_resolved_since_baseline(
    current: Iterable[Finding],
    baseline: Baseline,
) -> tuple[Finding, ...]:
    current_ids = {f.finding_id for f in current}
    return tuple(f for f in baseline.findings if f.finding_id not in current_ids)


def filter_unchanged_since_baseline(
    current: Iterable[Finding],
    baseline: Baseline,
) -> tuple[Finding, ...]:
    baseline_ids = {f.finding_id for f in baseline.findings}
    return tuple(f for f in current if f.finding_id in baseline_ids)
