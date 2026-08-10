"""Persistence helpers for structured Strata findings."""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from strata.persistence.atomic import AtomicFile
from strata.core.findings import Finding


@dataclass(frozen=True, slots=True)
class AgentRunRecord:
    """Summary metadata for the most recent run of an individual agent."""

    agent_name: str
    findings_count: int
    updated_at: datetime

    def to_dict(self) -> dict[str, Any]:
        return {
            "agent_name": self.agent_name,
            "findings_count": self.findings_count,
            "updated_at": self.updated_at.isoformat(),
        }

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> AgentRunRecord:
        return cls(
            agent_name=str(payload["agent_name"]),
            findings_count=int(payload["findings_count"]),
            updated_at=datetime.fromisoformat(str(payload["updated_at"])),
        )


class LocalFindingStore:
    """Persist findings in a simple local JSON file for CLI inspection."""

    def __init__(self, store_path: Path) -> None:
        self._store_path = store_path

    def save_findings(self, findings: tuple[Finding, ...]) -> None:
        """Persist findings to disk."""

        self._write_findings(findings)

    def save_agent_findings(self, agent_name: str, findings: tuple[Finding, ...]) -> None:
        """Replace one agent's findings while preserving all others in the same store."""

        normalized_agent_name = agent_name.strip()
        if not normalized_agent_name:
            raise ValueError("agent_name must not be empty.")
        if any(finding.agent_name != normalized_agent_name for finding in findings):
            raise ValueError("All findings must belong to the supplied agent_name.")

        existing = self.list_findings()
        preserved = tuple(
            finding for finding in existing if finding.agent_name != normalized_agent_name
        )
        merged = tuple(sorted(preserved + findings, key=lambda finding: finding.finding_id))
        existing_runs = {
            record.agent_name: record for record in self.list_agent_runs()
        }
        existing_runs[normalized_agent_name] = AgentRunRecord(
            agent_name=normalized_agent_name,
            findings_count=len(findings),
            updated_at=datetime.now(UTC),
        )
        self._write_payload(merged, tuple(existing_runs.values()))

    def _write_findings(self, findings: tuple[Finding, ...]) -> None:
        """Write the complete findings payload to disk."""

        existing_runs = self.list_agent_runs()
        self._write_payload(findings, existing_runs)

    def _write_payload(
        self,
        findings: tuple[Finding, ...],
        agent_runs: tuple[AgentRunRecord, ...],
    ) -> None:
        """Write the complete store payload to disk."""

        self._store_path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "schema_version": 1,
            "findings": [finding.to_dict() for finding in findings],
            "agent_runs": [
                record.to_dict()
                for record in sorted(agent_runs, key=lambda record: record.agent_name)
            ],
        }
        AtomicFile(self._store_path).write_json(payload)

    def list_findings(self) -> tuple[Finding, ...]:
        """Load all persisted findings."""

        if not self._store_path.is_file():
            return ()

        payload = AtomicFile(self._store_path).read_json() or {}

        if payload.get("schema_version") != 1:
            raise ValueError("Unsupported findings store schema version.")

        raw_findings = payload.get("findings", [])
        if not isinstance(raw_findings, list):
            raise ValueError(f"Invalid findings store format in {self._store_path}.")

        return tuple(Finding.from_dict(item) for item in raw_findings)


    def list_agent_runs(self) -> tuple[AgentRunRecord, ...]:
        """Load the latest per-agent run summaries from disk."""

        if not self._store_path.is_file():
            return ()

        payload = AtomicFile(self._store_path).read_json() or {}

        if payload.get("schema_version") != 1:
            raise ValueError("Unsupported findings store schema version.")

        raw_agent_runs = payload.get("agent_runs", [])
        if not isinstance(raw_agent_runs, list):
            raise ValueError(f"Invalid findings store format in {self._store_path}.")

        return tuple(AgentRunRecord.from_dict(item) for item in raw_agent_runs)


    def get_finding(self, finding_id: str) -> Finding | None:
        """Return a single persisted finding by ID."""

        for finding in self.list_findings():
            if finding.finding_id == finding_id:
                return finding
        return None
