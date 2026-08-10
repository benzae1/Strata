"""
LocalFindingStore — atomic JSON persistence + history tracking.

Implements:
- schema_version = 2
- atomic writes
- finding history
- diff engine integration
- agent run summaries
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Iterable

from strata.persistence.atomic import AtomicFile
from strata.core.findings import Finding
from strata.core.history import (
    FindingHistory,
    compute_diff,
)
from strata.core.agents import AgentRunRecord


@dataclass(frozen=True, slots=True)
class LocalFindingStore:
    """Persist findings + history in a local JSON file."""

    _store_path: Path

    # ----------------------------------------------------------------------
    # READ METHODS
    # ----------------------------------------------------------------------

    def list_findings(self) -> tuple[Finding, ...]:
        """Load all findings from the store."""

        if not self._store_path.is_file():
            return ()

        payload = AtomicFile(self._store_path).read_json() or {}

        if payload.get("schema_version") not in (1, 2):
            raise ValueError("Unsupported findings store schema version.")

        raw_findings = payload.get("findings", [])
        if not isinstance(raw_findings, list):
            raise ValueError(f"Invalid findings format in {self._store_path}.")

        return tuple(Finding.from_dict(item) for item in raw_findings)

    def list_agent_runs(self) -> tuple[AgentRunRecord, ...]:
        """Load agent run summaries."""

        if not self._store_path.is_file():
            return ()

        payload = AtomicFile(self._store_path).read_json() or {}

        if payload.get("schema_version") not in (1, 2):
            raise ValueError("Unsupported findings store schema version.")

        raw_runs = payload.get("agent_runs", [])
        if not isinstance(raw_runs, list):
            raise ValueError(f"Invalid agent_runs format in {self._store_path}.")

        return tuple(AgentRunRecord.from_dict(item) for item in raw_runs)

    def list_history(self) -> FindingHistory:
        """Load finding history records."""

        if not self._store_path.is_file():
            return FindingHistory()

        payload = AtomicFile(self._store_path).read_json() or {}

        if payload.get("schema_version") not in (1, 2):
            raise ValueError("Unsupported findings store schema version.")

        raw_history = payload.get("history", [])
        if not isinstance(raw_history, list):
            raise ValueError(f"Invalid history format in {self._store_path}.")

        return FindingHistory.from_list(raw_history)

    # ----------------------------------------------------------------------
    # WRITE METHODS
    # ----------------------------------------------------------------------

    def _write_payload(
        self,
        findings: tuple[Finding, ...],
        agent_runs: tuple[AgentRunRecord, ...],
        history: FindingHistory,
    ) -> None:
        """Write the complete store payload to disk."""

        self._store_path.parent.mkdir(parents=True, exist_ok=True)

        payload = {
            "schema_version": 2,
            "findings": [f.to_dict() for f in findings],
            "agent_runs": [r.to_dict() for r in agent_runs],
            "history": history.to_list(),
        }

        AtomicFile(self._store_path).write_json(payload)

    # ----------------------------------------------------------------------
    # MAIN UPDATE METHOD
    # ----------------------------------------------------------------------

    def save_agent_findings(self, agent_name: str, findings: tuple[Finding, ...]) -> None:
        """Replace one agent's findings while preserving all others."""

        normalized_agent_name = agent_name.strip()
        if not normalized_agent_name:
            raise ValueError("agent_name must not be empty.")

        if any(f.agent_name != normalized_agent_name for f in findings):
            raise ValueError("All findings must belong to the supplied agent_name.")

        # Load previous state
        previous_findings = self.list_findings()
        previous_history = self.list_history()

        # Merge findings (replace only this agent's findings)
        preserved = tuple(
            f for f in previous_findings if f.agent_name != normalized_agent_name
        )
        merged = tuple(sorted(preserved + findings, key=lambda f: f.finding_id))

        # Compute diff
        diff = compute_diff(previous_findings, merged)

        # Update history
        previous_history.update_with_diff(diff)

        # Update agent run summaries
        existing_runs = {
            r.agent_name: r for r in self.list_agent_runs()
        }
        existing_runs[normalized_agent_name] = AgentRunRecord(
            agent_name=normalized_agent_name,
            findings_count=len(findings),
            updated_at=datetime.now(UTC),
        )

        # Write everything back
        self._write_payload(
            merged,
            tuple(existing_runs.values()),
            previous_history,
        )

    def save_findings(self, findings: tuple[Finding, ...]) -> None:
        """Replace the complete finding set while retaining lifecycle history."""
        history = self.list_history()
        history.update_with_diff(compute_diff(self.list_findings(), findings))
        self._write_payload(tuple(sorted(findings, key=lambda item: item.finding_id)), self.list_agent_runs(), history)

    def get_finding(self, finding_id: str) -> Finding | None:
        return next((item for item in self.list_findings() if item.finding_id == finding_id), None)

    def set_lifecycle(
        self,
        finding_id: str,
        lifecycle: str,
        *,
        actor: str,
        reason: str,
        expires_at: datetime | None = None,
    ) -> None:
        from strata.core.history import FindingLifecycle

        if self.get_finding(finding_id) is None:
            raise ValueError(f"Finding not found: {finding_id}")
        history = self.list_history()
        history.decide(
            finding_id,
            FindingLifecycle(lifecycle),
            actor=actor,
            reason=reason,
            expires_at=expires_at,
        )
        self._write_payload(self.list_findings(), self.list_agent_runs(), history)
