"""Agent execution context contracts."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from strata.core._validation import require_non_empty_text
from strata.core.references import GraphNodeReference


@dataclass(frozen=True, slots=True)
class AgentContext:
    """Execution context exposed to an agent."""

    agent_name: str
    repository_id: str
    required_node_types: tuple[str, ...] = field(default_factory=tuple)
    scope_nodes: tuple[GraphNodeReference, ...] = field(default_factory=tuple)
    options: dict[str, str] = field(default_factory=dict)

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "agent_name",
            require_non_empty_text(self.agent_name, field_name="agent_name"),
        )
        object.__setattr__(
            self,
            "repository_id",
            require_non_empty_text(self.repository_id, field_name="repository_id"),
        )
        object.__setattr__(
            self,
            "required_node_types",
            tuple(
                require_non_empty_text(node_type, field_name="required_node_types[]")
                for node_type in self.required_node_types
            ),
        )


@dataclass(frozen=True, slots=True)
class AgentRunRecord:
    """Latest persisted run summary for one analysis agent."""

    agent_name: str
    findings_count: int
    updated_at: datetime

    def to_dict(self) -> dict[str, str | int]:
        return {
            "agent_name": self.agent_name,
            "findings_count": self.findings_count,
            "updated_at": self.updated_at.isoformat(),
        }

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> AgentRunRecord:
        return cls(
            str(payload["agent_name"]),
            int(payload["findings_count"]),
            datetime.fromisoformat(str(payload["updated_at"])),
        )
