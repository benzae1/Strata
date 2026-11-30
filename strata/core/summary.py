"""
Finding grouping + summary utilities for Strata.

Provides:
- Grouping by lifecycle
- Grouping by agent
- Summary counts
- History summaries
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass

from strata.core.findings import Finding
from strata.core.history import FindingHistoryRecord, FindingLifecycle

# ----------------------------------------------------------------------
# Grouping by lifecycle
# ----------------------------------------------------------------------

def group_by_lifecycle(
    history: Iterable[FindingHistoryRecord],
) -> Mapping[FindingLifecycle, tuple[FindingHistoryRecord, ...]]:
    buckets: dict[FindingLifecycle, list[FindingHistoryRecord]] = {
        lc: [] for lc in FindingLifecycle
    }

    for rec in history:
        buckets[rec.lifecycle].append(rec)

    return {lc: tuple(items) for lc, items in buckets.items()}


# ----------------------------------------------------------------------
# Grouping by agent
# ----------------------------------------------------------------------

def group_by_agent(
    findings: Iterable[Finding],
) -> Mapping[str, tuple[Finding, ...]]:
    buckets: dict[str, list[Finding]] = {}

    for f in findings:
        buckets.setdefault(f.agent_name, []).append(f)

    return {agent: tuple(items) for agent, items in buckets.items()}


# ----------------------------------------------------------------------
# Summary counts
# ----------------------------------------------------------------------

@dataclass(frozen=True, slots=True)
class LifecycleSummary:
    open: int
    resolved: int
    false_positive: int
    ignored: int


def summarize_lifecycle(
    history: Iterable[FindingHistoryRecord],
) -> LifecycleSummary:
    counts = {
        FindingLifecycle.OPEN: 0,
        FindingLifecycle.RESOLVED: 0,
        FindingLifecycle.FALSE_POSITIVE: 0,
        FindingLifecycle.IGNORED: 0,
    }

    for rec in history:
        counts[rec.lifecycle] += 1

    return LifecycleSummary(
        open=counts[FindingLifecycle.OPEN],
        resolved=counts[FindingLifecycle.RESOLVED],
        false_positive=counts[FindingLifecycle.FALSE_POSITIVE],
        ignored=counts[FindingLifecycle.IGNORED],
    )


# ----------------------------------------------------------------------
# History summaries
# ----------------------------------------------------------------------

@dataclass(frozen=True, slots=True)
class HistorySummary:
    total: int
    open: int
    resolved: int
    false_positive: int
    ignored: int


def summarize_history(
    history: Iterable[FindingHistoryRecord],
) -> HistorySummary:
    lifecycle = summarize_lifecycle(history)

    return HistorySummary(
        total=lifecycle.open + lifecycle.resolved +
              lifecycle.false_positive + lifecycle.ignored,
        open=lifecycle.open,
        resolved=lifecycle.resolved,
        false_positive=lifecycle.false_positive,
        ignored=lifecycle.ignored,
    )
