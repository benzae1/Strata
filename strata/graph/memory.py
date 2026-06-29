"""In-memory graph adapter for tests and early development."""

from __future__ import annotations

from collections import Counter

from strata.core.graph import GraphMutationBatch
from strata.graph.models import GraphEdge, GraphNode, GraphStats


class InMemoryGraphStore:
    """A deterministic in-memory graph store with idempotent upserts."""

    def __init__(self) -> None:
        self._nodes: dict[str, GraphNode] = {}
        self._edges: dict[tuple[str, str, str, tuple[str, ...]], GraphEdge] = {}

    def apply_mutations(self, batch: GraphMutationBatch) -> None:
        for node_mutation in batch.node_mutations:
            existing = self._nodes.get(node_mutation.node.node_id)
            labels = tuple(sorted(set(node_mutation.node.labels)))
            properties = dict(sorted(node_mutation.properties.items()))
            if existing is not None:
                labels = tuple(sorted(set(existing.labels) | set(labels)))
                properties = dict(sorted({**existing.properties, **properties}.items()))
            self._nodes[node_mutation.node.node_id] = GraphNode(
                node_id=node_mutation.node.node_id,
                node_type=node_mutation.node.node_type,
                labels=labels,
                properties=properties,
            )

        for edge_mutation in batch.edge_mutations:
            edge_key = (
                edge_mutation.edge.edge_type,
                edge_mutation.edge.source.node_id,
                edge_mutation.edge.target.node_id,
                edge_mutation.edge.key_parts,
            )
            existing_edge = self._edges.get(edge_key)
            properties = dict(sorted(edge_mutation.properties.items()))
            if existing_edge is not None:
                properties = dict(sorted({**existing_edge.properties, **properties}.items()))
            self._edges[edge_key] = GraphEdge(
                edge_type=edge_mutation.edge.edge_type,
                source_id=edge_mutation.edge.source.node_id,
                target_id=edge_mutation.edge.target.node_id,
                key_parts=edge_mutation.edge.key_parts,
                properties=properties,
            )

    def get_node(self, node_id: str) -> GraphNode | None:
        return self._nodes.get(node_id)

    def list_nodes(self, *, node_type: str | None = None) -> list[GraphNode]:
        nodes = list(self._nodes.values())
        if node_type is not None:
            nodes = [node for node in nodes if node.node_type == node_type]
        return sorted(nodes, key=lambda node: node.node_id)

    def list_edges(self, *, edge_type: str | None = None) -> list[GraphEdge]:
        edges = list(self._edges.values())
        if edge_type is not None:
            edges = [edge for edge in edges if edge.edge_type == edge_type]
        return sorted(edges, key=lambda edge: (edge.edge_type, edge.source_id, edge.target_id))

    def get_neighbors(self, node_id: str, *, edge_type: str | None = None) -> list[GraphNode]:
        neighbors: list[GraphNode] = []
        for edge in self.list_edges(edge_type=edge_type):
            if edge.source_id != node_id:
                continue
            neighbor = self.get_node(edge.target_id)
            if neighbor is not None:
                neighbors.append(neighbor)
        return neighbors

    def graph_stats(self) -> GraphStats:
        node_counts = Counter(node.node_type for node in self._nodes.values())
        edge_counts = Counter(edge.edge_type for edge in self._edges.values())
        return GraphStats(
            node_count=len(self._nodes),
            edge_count=len(self._edges),
            node_counts_by_type=dict(sorted(node_counts.items())),
            edge_counts_by_type=dict(sorted(edge_counts.items())),
        )
