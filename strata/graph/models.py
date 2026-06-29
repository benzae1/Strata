"""Concrete graph models for adapters and querying."""

from __future__ import annotations

from dataclasses import dataclass, field

from strata.core._validation import require_non_empty_text


@dataclass(frozen=True, slots=True)
class GraphNode:
    """A concrete node stored in a graph adapter."""

    node_id: str
    node_type: str
    labels: tuple[str, ...] = field(default_factory=tuple)
    properties: dict[str, str] = field(default_factory=dict)

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "node_id",
            require_non_empty_text(self.node_id, field_name="node_id"),
        )
        object.__setattr__(
            self,
            "node_type",
            require_non_empty_text(self.node_type, field_name="node_type"),
        )


@dataclass(frozen=True, slots=True)
class GraphEdge:
    """A concrete edge stored in a graph adapter."""

    edge_type: str
    source_id: str
    target_id: str
    key_parts: tuple[str, ...] = field(default_factory=tuple)
    properties: dict[str, str] = field(default_factory=dict)

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "edge_type",
            require_non_empty_text(self.edge_type, field_name="edge_type"),
        )
        object.__setattr__(
            self,
            "source_id",
            require_non_empty_text(self.source_id, field_name="source_id"),
        )
        object.__setattr__(
            self,
            "target_id",
            require_non_empty_text(self.target_id, field_name="target_id"),
        )


@dataclass(frozen=True, slots=True)
class GraphStats:
    """Basic graph statistics for inspection and tests."""

    node_count: int
    edge_count: int
    node_counts_by_type: dict[str, int] = field(default_factory=dict)
    edge_counts_by_type: dict[str, int] = field(default_factory=dict)
