"""Graph context helpers for security analysis."""

from __future__ import annotations

from dataclasses import dataclass

from strata.graph.models import GraphEdge, GraphNode
from strata.graph.store import GraphStore


@dataclass(frozen=True, slots=True)
class _GraphSecurityContext:
    nodes_by_id: dict[str, GraphNode]
    edges_by_type: dict[str, tuple[GraphEdge, ...]]
    incoming_edges_by_target: dict[str, tuple[GraphEdge, ...]]
    outgoing_edges_by_source: dict[str, tuple[GraphEdge, ...]]

    @classmethod
    def from_store(cls, graph_store: GraphStore) -> _GraphSecurityContext:
        nodes = {node.node_id: node for node in graph_store.list_nodes()}
        all_edges = tuple(graph_store.list_edges())
        edges_by_type: dict[str, list[GraphEdge]] = {}
        incoming: dict[str, list[GraphEdge]] = {}
        outgoing: dict[str, list[GraphEdge]] = {}

        for edge in all_edges:
            edges_by_type.setdefault(edge.edge_type, []).append(edge)
            incoming.setdefault(edge.target_id, []).append(edge)
            outgoing.setdefault(edge.source_id, []).append(edge)

        return cls(
            nodes_by_id=nodes,
            edges_by_type={
                edge_type: tuple(sorted(edges, key=_edge_sort_key))
                for edge_type, edges in edges_by_type.items()
            },
            incoming_edges_by_target={
                node_id: tuple(sorted(edges, key=_edge_sort_key))
                for node_id, edges in incoming.items()
            },
            outgoing_edges_by_source={
                node_id: tuple(sorted(edges, key=_edge_sort_key))
                for node_id, edges in outgoing.items()
            },
        )

    def get_node(self, node_id: str) -> GraphNode | None:
        return self.nodes_by_id.get(node_id)

    def outgoing(self, node_id: str, edge_type: str) -> tuple[GraphEdge, ...]:
        return tuple(
            edge
            for edge in self.outgoing_edges_by_source.get(node_id, ())
            if edge.edge_type == edge_type
        )

    def incoming(self, node_id: str, edge_type: str) -> tuple[GraphEdge, ...]:
        return tuple(
            edge
            for edge in self.incoming_edges_by_target.get(node_id, ())
            if edge.edge_type == edge_type
        )


def _edge_sort_key(edge: GraphEdge) -> tuple[str, str, tuple[str, ...]]:
    return (edge.source_id, edge.target_id, edge.key_parts)
