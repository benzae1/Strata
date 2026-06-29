"""Graph store protocol definitions."""

from __future__ import annotations

from typing import Protocol

from strata.core.graph import GraphMutationBatch
from strata.graph.models import GraphEdge, GraphNode, GraphStats


class GraphStore(Protocol):
    """Protocol for graph adapters that apply projected mutations."""

    def apply_mutations(self, batch: GraphMutationBatch) -> None:
        """Apply a batch of graph mutations."""

    def get_node(self, node_id: str) -> GraphNode | None:
        """Return a node by ID if it exists."""

    def list_nodes(self, *, node_type: str | None = None) -> list[GraphNode]:
        """List all nodes or filter them by type."""

    def list_edges(self, *, edge_type: str | None = None) -> list[GraphEdge]:
        """List all edges or filter them by type."""

    def get_neighbors(self, node_id: str, *, edge_type: str | None = None) -> list[GraphNode]:
        """Return outward neighbors for a node, optionally filtered by edge type."""

    def graph_stats(self) -> GraphStats:
        """Return basic graph statistics."""
