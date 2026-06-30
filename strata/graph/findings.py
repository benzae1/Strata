"""Persistence helpers for structured Strata findings."""

from __future__ import annotations

import json
from pathlib import Path

from strata.core.findings import Finding


class LocalFindingStore:
    """Persist findings in a simple local JSON file for CLI inspection."""

    def __init__(self, store_path: Path) -> None:
        self._store_path = store_path

    def save_findings(self, findings: tuple[Finding, ...]) -> None:
        """Persist findings to disk."""

        self._store_path.parent.mkdir(parents=True, exist_ok=True)
        payload = {"findings": [finding.to_dict() for finding in findings]}
        self._store_path.write_text(
            json.dumps(payload, indent=2, sort_keys=True),
            encoding="utf-8",
        )

    def list_findings(self) -> tuple[Finding, ...]:
        """Load all persisted findings."""

        if not self._store_path.is_file():
            return ()
        payload = json.loads(self._store_path.read_text(encoding="utf-8"))
        raw_findings = payload.get("findings", [])
        if not isinstance(raw_findings, list):
            raise ValueError(f"Invalid findings store format in {self._store_path}.")
        return tuple(Finding.from_dict(item) for item in raw_findings)

    def get_finding(self, finding_id: str) -> Finding | None:
        """Return a single persisted finding by ID."""

        for finding in self.list_findings():
            if finding.finding_id == finding_id:
                return finding
        return None
