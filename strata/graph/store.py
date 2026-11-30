"""Graph store protocol definitions."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Protocol

from strata.core.graph import GraphMutationBatch, SnapshotScope
from strata.graph.models import (
    EdgeQuery,
    GraphEdge,
    GraphNode,
    GraphPage,
    GraphStats,
    NodeQuery,
    TraversalQuery,
    TraversalResult,
)


class GraphStore(Protocol):
    """Protocol for graph adapters that apply projected mutations."""

    def apply_mutations(self, batch: GraphMutationBatch) -> None:
        """Apply a batch of graph mutations."""

    def replace_snapshot(self, scope: SnapshotScope, batch: GraphMutationBatch) -> None:
        """Atomically replace the entities observed for one source."""

    def replace_snapshots(
        self, replacements: Sequence[tuple[SnapshotScope, GraphMutationBatch]]
    ) -> None:
        """Atomically replace a set of source snapshots."""

    def read_snapshot(self, source: str) -> tuple[tuple[GraphNode, ...], tuple[GraphEdge, ...]]:
        """Return the nodes and edges currently owned by one source."""

    def query_nodes(self, query: NodeQuery) -> GraphPage: ...

    def query_edges(self, query: EdgeQuery) -> GraphPage: ...

    def traverse(self, query: TraversalQuery) -> TraversalResult: ...

    def get_checkpoint(self, key: str) -> str | None: ...

    def set_checkpoint(self, key: str, value: str) -> None: ...

    def close(self) -> None: ...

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
