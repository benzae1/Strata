"""Graph context and indexing helpers for debt analysis."""

from __future__ import annotations

from dataclasses import dataclass

from strata.agents.related_tests import RepositoryTests, build_test_index
from strata.graph.models import GraphEdge, GraphNode
from strata.graph.store import GraphStore


@dataclass(frozen=True, slots=True)
class _GraphDebtContext:
    """Indexed graph context used by deterministic debt analysis."""

    nodes_by_id: dict[str, GraphNode]
    edges_by_type: dict[str, tuple[GraphEdge, ...]]
    incoming_edges_by_target: dict[str, tuple[GraphEdge, ...]]
    outgoing_edges_by_source: dict[str, tuple[GraphEdge, ...]]
    tests_by_repository: dict[str, RepositoryTests]
    incidents_known: bool

    @classmethod
    def from_store(
        cls,
        graph_store: GraphStore,
    ) -> _GraphDebtContext:
        nodes = {node.node_id: node for node in _all_nodes(graph_store)}
        all_edges = tuple(_all_edges(graph_store))

        edges_by_type: dict[str, list[GraphEdge]] = {}
        incoming: dict[str, list[GraphEdge]] = {}
        outgoing: dict[str, list[GraphEdge]] = {}

        for edge in all_edges:
            edges_by_type.setdefault(
                edge.edge_type,
                [],
            ).append(edge)
            incoming.setdefault(
                edge.target_id,
                [],
            ).append(edge)
            outgoing.setdefault(
                edge.source_id,
                [],
            ).append(edge)

        outgoing_edges = {
            node_id: tuple(sorted(edges, key=_edge_sort_key)) for node_id, edges in outgoing.items()
        }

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
            outgoing_edges_by_source=outgoing_edges,
            tests_by_repository=build_test_index(nodes, outgoing_edges),
            incidents_known=any(node.node_type == "Incident" for node in nodes.values()),
        )

    def get_node(self, node_id: str) -> GraphNode | None:
        """Return a graph node by ID."""

        return self.nodes_by_id.get(node_id)

    def incoming(
        self,
        node_id: str,
        *,
        edge_type: str | None = None,
    ) -> tuple[GraphEdge, ...]:
        """Return incoming edges for a node."""

        edges = self.incoming_edges_by_target.get(
            node_id,
            (),
        )

        if edge_type is None:
            return edges

        return tuple(edge for edge in edges if edge.edge_type == edge_type)

    def outgoing(
        self,
        node_id: str,
        *,
        edge_type: str | None = None,
    ) -> tuple[GraphEdge, ...]:
        """Return outgoing edges for a node."""

        edges = self.outgoing_edges_by_source.get(
            node_id,
            (),
        )

        if edge_type is None:
            return edges

        return tuple(edge for edge in edges if edge.edge_type == edge_type)


def _edge_sort_key(
    edge: GraphEdge,
) -> tuple[str, str, str, tuple[str, ...]]:
    return (
        edge.edge_type,
        edge.source_id,
        edge.target_id,
        edge.key_parts,
    )


def _all_nodes(store: GraphStore) -> list[GraphNode]:
    """Return every node; a partial context would silently change debt scores."""

    return store.list_nodes()


def _all_edges(store: GraphStore) -> list[GraphEdge]:
    return store.list_edges()
