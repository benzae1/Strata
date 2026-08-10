"""Concrete graph models for adapters and querying."""

from __future__ import annotations

import base64
import json
from dataclasses import dataclass, field
from enum import StrEnum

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


class EdgeDirection(StrEnum):
    OUTGOING = "outgoing"
    INCOMING = "incoming"
    BOTH = "both"


@dataclass(frozen=True, slots=True)
class PropertyPredicate:
    key: str
    value: str


@dataclass(frozen=True, slots=True)
class NodeQuery:
    node_type: str | None = None
    properties: tuple[PropertyPredicate, ...] = ()
    limit: int = 100
    cursor: str | None = None


@dataclass(frozen=True, slots=True)
class EdgeQuery:
    edge_type: str | None = None
    source_id: str | None = None
    target_id: str | None = None
    properties: tuple[PropertyPredicate, ...] = ()
    limit: int = 100
    cursor: str | None = None


@dataclass(frozen=True, slots=True)
class GraphPage:
    nodes: tuple[GraphNode, ...] = ()
    edges: tuple[GraphEdge, ...] = ()
    next_cursor: str | None = None


@dataclass(frozen=True, slots=True)
class TraversalQuery:
    start_node_id: str
    direction: EdgeDirection = EdgeDirection.OUTGOING
    edge_type: str | None = None
    max_depth: int = 1
    max_results: int = 100


@dataclass(frozen=True, slots=True)
class TraversalResult:
    nodes: tuple[GraphNode, ...]
    edges: tuple[GraphEdge, ...]


def encode_cursor(value: tuple[str, ...]) -> str:
    return base64.urlsafe_b64encode(json.dumps(value, separators=(",", ":")).encode()).decode()


def decode_cursor(cursor: str | None, *, size: int) -> tuple[str, ...] | None:
    if cursor is None:
        return None
    try:
        value = tuple(json.loads(base64.urlsafe_b64decode(cursor.encode()).decode()))
    except (ValueError, UnicodeDecodeError, json.JSONDecodeError) as error:
        raise ValueError("Invalid graph cursor") from error
    if len(value) != size or not all(isinstance(item, str) for item in value):
        raise ValueError("Invalid graph cursor")
    return value
