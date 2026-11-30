"""Versioned finding observations, lifecycle decisions, and run diffs."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any

from strata.core.findings import Finding, Severity


class FindingLifecycle(StrEnum):
    OPEN = "open"
    ACKNOWLEDGED = "acknowledged"
    RESOLVED = "resolved"
    FALSE_POSITIVE = "false_positive"
    ACCEPTED_RISK = "accepted_risk"
    # Compatibility spelling retained for existing local stores.
    IGNORED = "ignored"


# Decisions that keep a finding from failing policy checks.
SUPPRESSING_LIFECYCLES = frozenset(
    {
        FindingLifecycle.FALSE_POSITIVE,
        FindingLifecycle.ACCEPTED_RISK,
        FindingLifecycle.IGNORED,
    }
)
# Decisions that still apply when a finding disappears and later returns.
_DURABLE_LIFECYCLES = SUPPRESSING_LIFECYCLES | {FindingLifecycle.ACKNOWLEDGED}


class FindingChange(StrEnum):
    NEW = "new"
    UNCHANGED = "unchanged"
    CHANGED = "changed"
    RESOLVED = "resolved"
    REOPENED = "reopened"


@dataclass(frozen=True, slots=True)
class FindingHistoryRecord:
    finding_id: str
    lifecycle: FindingLifecycle = FindingLifecycle.OPEN
    first_seen_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    last_seen_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    actor: str | None = None
    reason: str | None = None
    expires_at: datetime | None = None
    decision: FindingLifecycle | None = None
    decided_severity: Severity | None = None

    def is_suppressed(
        self, *, severity: Severity | None = None, now: datetime | None = None
    ) -> bool:
        """Return whether an unexpired decision still covers this finding."""

        return (
            self.lifecycle in SUPPRESSING_LIFECYCLES
            and not self._is_expired(now or datetime.now(UTC))
            and not self._is_escalated(severity)
        )

    def _is_expired(self, now: datetime) -> bool:
        return self.expires_at is not None and self.expires_at <= now

    def _is_escalated(self, severity: Severity | None) -> bool:
        return (
            severity is not None
            and self.decided_severity is not None
            and severity.rank > self.decided_severity.rank
        )

    def observed(self, *, severity: Severity, now: datetime) -> FindingHistoryRecord:
        """Return this record after the finding was seen again."""

        decision = self.decision
        if decision is None and self.lifecycle in _DURABLE_LIFECYCLES:
            decision = self.lifecycle  # Stores written before decisions were separate.
        durable = (
            decision in _DURABLE_LIFECYCLES
            and not self._is_expired(now)
            and not self._is_escalated(severity)
        )
        lifecycle = decision if durable and decision else FindingLifecycle.OPEN
        return replace(self, lifecycle=lifecycle, last_seen_at=now)

    def to_dict(self) -> dict[str, Any]:
        return {
            "finding_id": self.finding_id,
            "lifecycle": self.lifecycle.value,
            "first_seen_at": self.first_seen_at.isoformat(),
            "last_seen_at": self.last_seen_at.isoformat(),
            "actor": self.actor,
            "reason": self.reason,
            "expires_at": self.expires_at.isoformat() if self.expires_at else None,
            "decision": self.decision.value if self.decision else None,
            "decided_severity": self.decided_severity.value if self.decided_severity else None,
        }

    @classmethod
    def from_dict(cls, value: dict[str, Any]) -> FindingHistoryRecord:
        expires_at = value.get("expires_at")
        decision = value.get("decision")
        severity = value.get("decided_severity")
        return cls(
            finding_id=str(value["finding_id"]),
            lifecycle=FindingLifecycle(str(value.get("lifecycle", "open"))),
            first_seen_at=datetime.fromisoformat(str(value["first_seen_at"])),
            last_seen_at=datetime.fromisoformat(str(value["last_seen_at"])),
            actor=value.get("actor"),
            reason=value.get("reason"),
            expires_at=datetime.fromisoformat(str(expires_at)) if expires_at else None,
            decision=FindingLifecycle(str(decision)) if decision else None,
            decided_severity=Severity(str(severity)) if severity else None,
        )


@dataclass(frozen=True, slots=True)
class FindingDiff:
    changes: dict[str, FindingChange]


def compute_diff(
    previous: Iterable[Finding],
    current: Iterable[Finding],
    *,
    history: FindingHistory | None = None,
) -> FindingDiff:
    """Compare two runs. With history, returning findings are reported as reopened."""

    before = {item.finding_id: item for item in previous}
    after = {item.finding_id: item for item in current}
    changes: dict[str, FindingChange] = {}
    for finding_id in sorted(before.keys() | after.keys()):
        if finding_id not in before:
            seen_before = history is not None and finding_id in history.records
            changes[finding_id] = FindingChange.REOPENED if seen_before else FindingChange.NEW
        elif finding_id not in after:
            changes[finding_id] = FindingChange.RESOLVED
        elif before[finding_id] == after[finding_id]:
            changes[finding_id] = FindingChange.UNCHANGED
        else:
            changes[finding_id] = FindingChange.CHANGED
    return FindingDiff(changes)


@dataclass(slots=True)
class FindingHistory:
    records: dict[str, FindingHistoryRecord] = field(default_factory=dict)

    @classmethod
    def from_list(cls, values: list[dict[str, Any]]) -> FindingHistory:
        records = map(FindingHistoryRecord.from_dict, values)
        return cls({record.finding_id: record for record in records})

    def to_list(self) -> list[dict[str, Any]]:
        return [self.records[key].to_dict() for key in sorted(self.records)]

    def update_with_diff(self, diff: FindingDiff, current: Iterable[Finding]) -> None:
        now = datetime.now(UTC)
        severities = {item.finding_id: item.severity for item in current}
        for finding_id, change in diff.changes.items():
            old = self.records.get(finding_id)
            if change is FindingChange.RESOLVED:
                if old is not None:
                    self.records[finding_id] = replace(
                        old,
                        lifecycle=FindingLifecycle.RESOLVED,
                        last_seen_at=now,
                        decision=old.decision
                        or (old.lifecycle if old.lifecycle in _DURABLE_LIFECYCLES else None),
                    )
            elif old is None:
                self.records[finding_id] = FindingHistoryRecord(
                    finding_id, first_seen_at=now, last_seen_at=now
                )
            else:
                self.records[finding_id] = old.observed(severity=severities[finding_id], now=now)

    def decide(
        self,
        finding_id: str,
        lifecycle: FindingLifecycle,
        *,
        actor: str,
        reason: str,
        expires_at: datetime | None = None,
        severity: Severity | None = None,
    ) -> None:
        old = self.records.get(finding_id)
        now = datetime.now(UTC)
        self.records[finding_id] = FindingHistoryRecord(
            finding_id=finding_id,
            lifecycle=lifecycle,
            first_seen_at=old.first_seen_at if old else now,
            last_seen_at=now,
            actor=actor,
            reason=reason,
            expires_at=expires_at,
            decision=lifecycle,
            decided_severity=severity,
        )
