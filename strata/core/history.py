"""Versioned finding observations, lifecycle decisions, and run diffs."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any, Iterable

from strata.core.findings import Finding


class FindingLifecycle(StrEnum):
    OPEN = "open"
    ACKNOWLEDGED = "acknowledged"
    RESOLVED = "resolved"
    FALSE_POSITIVE = "false_positive"
    ACCEPTED_RISK = "accepted_risk"
    # Compatibility spelling retained for existing local stores.
    IGNORED = "ignored"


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

    def to_dict(self) -> dict[str, Any]:
        return {"finding_id": self.finding_id, "lifecycle": self.lifecycle.value,
                "first_seen_at": self.first_seen_at.isoformat(), "last_seen_at": self.last_seen_at.isoformat(),
                "actor": self.actor, "reason": self.reason,
                "expires_at": self.expires_at.isoformat() if self.expires_at else None}

    @classmethod
    def from_dict(cls, value: dict[str, Any]) -> "FindingHistoryRecord":
        return cls(str(value["finding_id"]), FindingLifecycle(str(value.get("lifecycle", "open"))),
                   datetime.fromisoformat(str(value["first_seen_at"])), datetime.fromisoformat(str(value["last_seen_at"])),
                   value.get("actor"), value.get("reason"),
                   datetime.fromisoformat(str(value["expires_at"])) if value.get("expires_at") else None)


@dataclass(frozen=True, slots=True)
class FindingDiff:
    changes: dict[str, FindingChange]


def compute_diff(previous: Iterable[Finding], current: Iterable[Finding]) -> FindingDiff:
    before = {item.finding_id: item for item in previous}
    after = {item.finding_id: item for item in current}
    changes: dict[str, FindingChange] = {}
    for finding_id in sorted(before.keys() | after.keys()):
        if finding_id not in before: changes[finding_id] = FindingChange.NEW
        elif finding_id not in after: changes[finding_id] = FindingChange.RESOLVED
        elif before[finding_id] == after[finding_id]: changes[finding_id] = FindingChange.UNCHANGED
        else: changes[finding_id] = FindingChange.CHANGED
    return FindingDiff(changes)


@dataclass(slots=True)
class FindingHistory:
    records: dict[str, FindingHistoryRecord] = field(default_factory=dict)

    @classmethod
    def from_list(cls, values: list[dict[str, Any]]) -> "FindingHistory":
        return cls({record.finding_id: record for record in map(FindingHistoryRecord.from_dict, values)})

    def to_list(self) -> list[dict[str, Any]]:
        return [self.records[key].to_dict() for key in sorted(self.records)]

    def update_with_diff(self, diff: FindingDiff) -> None:
        now = datetime.now(UTC)
        for finding_id, change in diff.changes.items():
            old = self.records.get(finding_id)
            if change is FindingChange.NEW:
                self.records[finding_id] = FindingHistoryRecord(finding_id, first_seen_at=now, last_seen_at=now)
            elif change is FindingChange.RESOLVED and old:
                self.records[finding_id] = FindingHistoryRecord(finding_id, FindingLifecycle.RESOLVED, old.first_seen_at, now, old.actor, old.reason, old.expires_at)
            elif old:
                lifecycle = (
                    FindingLifecycle.OPEN
                    if old.lifecycle is FindingLifecycle.RESOLVED
                    else old.lifecycle
                )
                if old.expires_at is not None and old.expires_at <= now:
                    lifecycle = FindingLifecycle.OPEN
                self.records[finding_id] = FindingHistoryRecord(finding_id, lifecycle, old.first_seen_at, now, old.actor, old.reason, old.expires_at)

    def decide(self, finding_id: str, lifecycle: FindingLifecycle, *, actor: str, reason: str, expires_at: datetime | None = None) -> None:
        old = self.records.get(finding_id)
        now = datetime.now(UTC)
        self.records[finding_id] = FindingHistoryRecord(finding_id, lifecycle, old.first_seen_at if old else now, now, actor, reason, expires_at)
