"""Atomic JSON persistence for findings, agent runs, and lifecycle history."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from strata.core.agents import AgentRunRecord
from strata.core.findings import Finding
from strata.core.history import FindingHistory, FindingLifecycle, compute_diff
from strata.persistence.atomic import AtomicFile

_SCHEMA_VERSION = 3
_READABLE_SCHEMA_VERSIONS = (1, 2, 3)


@dataclass(slots=True)
class _StoreState:
    findings: tuple[Finding, ...]
    agent_runs: tuple[AgentRunRecord, ...]
    history: FindingHistory
    incomplete_agents: set[str]


@dataclass(frozen=True, slots=True)
class LocalFindingStore:
    """Persist findings and their history in a local JSON file."""

    _store_path: Path

    @property
    def path(self) -> Path:
        """Return the file backing this store."""

        return self._store_path

    def exists(self) -> bool:
        """Return whether any results were ever stored."""

        return self._store_path.is_file()

    def list_findings(self) -> tuple[Finding, ...]:
        """Load all findings from the store."""

        return self._load().findings

    def list_agent_runs(self) -> tuple[AgentRunRecord, ...]:
        """Load agent run summaries."""

        return self._load().agent_runs

    def list_history(self) -> FindingHistory:
        """Load finding history records."""

        return self._load().history

    def policy_snapshot(self) -> tuple[tuple[Finding, ...], FindingHistory, tuple[str, ...]]:
        state = self._load()
        return state.findings, state.history, tuple(sorted(state.incomplete_agents))

    def mark_incomplete(self, agent_names: tuple[str, ...]) -> None:
        """Keep previous findings and mark the affected agents' latest scan incomplete."""
        self._update(lambda state: state.incomplete_agents.update(agent_names))

    def get_finding(self, finding_id: str) -> Finding | None:
        """Return one finding by ID."""

        return next((item for item in self.list_findings() if item.finding_id == finding_id), None)

    def save_agent_findings(self, agent_name: str, findings: tuple[Finding, ...]) -> None:
        """Replace one agent's findings while preserving all others."""

        name = agent_name.strip()
        if not name:
            raise ValueError("agent_name must not be empty.")
        if any(finding.agent_name != name for finding in findings):
            raise ValueError("All findings must belong to the supplied agent_name.")

        def update(state: _StoreState) -> None:
            others = tuple(item for item in state.findings if item.agent_name != name)
            _replace_findings(state, others + findings)
            runs = {record.agent_name: record for record in state.agent_runs}
            runs[name] = AgentRunRecord(
                agent_name=name,
                findings_count=len(findings),
                updated_at=datetime.now(UTC),
            )
            state.agent_runs = tuple(runs[key] for key in sorted(runs))
            state.incomplete_agents.discard(name)

        self._update(update)

    def save_findings(self, findings: tuple[Finding, ...]) -> None:
        """Replace the complete finding set while retaining lifecycle history."""

        self._update(lambda state: _replace_findings(state, findings))

    def set_lifecycle(
        self,
        finding_id: str,
        lifecycle: str,
        *,
        actor: str,
        reason: str,
        expires_at: datetime | None = None,
    ) -> None:
        """Record a human decision about a stored finding."""

        decision = FindingLifecycle(lifecycle)

        def update(state: _StoreState) -> None:
            finding = next(
                (item for item in state.findings if item.finding_id == finding_id), None
            )
            if finding is None:
                raise ValueError(f"Finding not found: {finding_id}")
            state.history.decide(
                finding_id,
                decision,
                actor=actor,
                reason=reason,
                expires_at=expires_at,
                severity=finding.severity,
            )

        self._update(update)

    def _load(self) -> _StoreState:
        return _decode(AtomicFile(self._store_path).read_json() or {}, self._store_path)

    def _update(self, change: Callable[[_StoreState], None]) -> None:
        # The whole read/modify/write happens under one lock; otherwise two agents
        # finishing together could silently discard each other's findings.
        def apply(payload: dict[str, Any]) -> dict[str, Any]:
            state = _decode(payload, self._store_path)
            change(state)
            return {
                "schema_version": _SCHEMA_VERSION,
                "findings": [item.to_dict() for item in state.findings],
                "agent_runs": [item.to_dict() for item in state.agent_runs],
                "history": state.history.to_list(),
                "incomplete_agents": sorted(state.incomplete_agents),
            }

        AtomicFile(self._store_path).update_json(apply)


def _replace_findings(state: _StoreState, findings: tuple[Finding, ...]) -> None:
    diff = compute_diff(state.findings, findings, history=state.history)
    state.history.update_with_diff(diff, findings)
    state.findings = tuple(sorted(findings, key=lambda item: item.finding_id))


def _decode(payload: dict[str, Any], path: Path) -> _StoreState:
    if payload and payload.get("schema_version") not in _READABLE_SCHEMA_VERSIONS:
        raise ValueError("Unsupported findings store schema version.")
    for key in ("findings", "agent_runs", "history", "incomplete_agents"):
        if not isinstance(payload.get(key, []), list):
            raise ValueError(f"Invalid {key} format in {path}.")
    incomplete = payload.get("incomplete_agents", [])
    if any(not isinstance(name, str) for name in incomplete):
        raise ValueError(f"Invalid incomplete_agents format in {path}.")
    return _StoreState(
        findings=tuple(Finding.from_dict(item) for item in payload.get("findings", [])),
        agent_runs=tuple(
            AgentRunRecord.from_dict(item) for item in payload.get("agent_runs", [])
        ),
        history=FindingHistory.from_list(payload.get("history", [])),
        incomplete_agents=set(incomplete),
    )
