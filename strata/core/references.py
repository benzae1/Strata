"""Reference models for graph nodes and edges."""

from __future__ import annotations

from dataclasses import dataclass, field

from strata.core._validation import require_non_empty_collection, require_non_empty_text


@dataclass(frozen=True, slots=True)
class GraphNodeReference:
    """A typed reference to a node in the property graph."""

    node_id: str
    node_type: str
    labels: tuple[str, ...] = field(default_factory=tuple)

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
        object.__setattr__(
            self,
            "labels",
            tuple(require_non_empty_text(label, field_name="labels[]") for label in self.labels),
        )


@dataclass(frozen=True, slots=True)
class GraphEdgeReference:
    """A typed reference to an edge in the property graph."""

    edge_type: str
    source: GraphNodeReference
    target: GraphNodeReference
    key_parts: tuple[str, ...] = field(default_factory=tuple)

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "edge_type",
            require_non_empty_text(self.edge_type, field_name="edge_type"),
        )
        if self.key_parts:
            object.__setattr__(
                self,
                "key_parts",
                tuple(
                    require_non_empty_text(part, field_name="key_parts[]")
                    for part in self.key_parts
                ),
            )
        else:
            object.__setattr__(self, "key_parts", require_non_empty_collection(
                (self.source.node_id, self.target.node_id), field_name="key_parts"
            ))
