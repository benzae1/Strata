"""Graph mutation contracts shared with projectors and stores."""

from __future__ import annotations

from dataclasses import dataclass, field

from strata.core._validation import require_non_empty_text
from strata.core.references import GraphEdgeReference, GraphNodeReference


@dataclass(frozen=True, slots=True)
class GraphNodeMutation:
    """An idempotent node upsert instruction."""

    node: GraphNodeReference
    properties: dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class GraphEdgeMutation:
    """An idempotent edge upsert instruction."""

    edge: GraphEdgeReference
    properties: dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class GraphMutationBatch:
    """A named batch of graph mutations."""

    batch_name: str
    node_mutations: tuple[GraphNodeMutation, ...] = field(default_factory=tuple)
    edge_mutations: tuple[GraphEdgeMutation, ...] = field(default_factory=tuple)

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "batch_name",
            require_non_empty_text(self.batch_name, field_name="batch_name"),
        )
