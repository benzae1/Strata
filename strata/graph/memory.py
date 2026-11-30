"""In-memory graph adapter with snapshot reconciliation and bounded queries."""

from __future__ import annotations

from collections import Counter, deque
from collections.abc import Sequence

from strata.core.graph import GraphMutationBatch, SnapshotScope
from strata.graph.models import (
    EdgeDirection,
    EdgeQuery,
    GraphEdge,
    GraphNode,
    GraphPage,
    GraphStats,
    NodeQuery,
    TraversalQuery,
    TraversalResult,
    decode_cursor,
    encode_cursor,
)

_EdgeKey = tuple[str, str, str, tuple[str, ...]]


def _edge_key(edge: GraphEdge) -> _EdgeKey:
    return (edge.edge_type, edge.source_id, edge.target_id, edge.key_parts)


class InMemoryGraphStore:
    """Deterministic adapter; snapshot operations are all-or-nothing."""

    def __init__(self) -> None:
        self._nodes: dict[str, GraphNode] = {}
        self._edges: dict[_EdgeKey, GraphEdge] = {}
        self._snapshots: dict[
            str, tuple[str, set[str], set[_EdgeKey]]
        ] = {}
        self._checkpoints: dict[str, str] = {}

    def apply_mutations(self, batch: GraphMutationBatch) -> None:
        if batch.snapshot_scope is not None:
            self.replace_snapshot(batch.snapshot_scope, batch)
            return
        nodes = dict(self._nodes)
        edges = dict(self._edges)
        self._apply_to(nodes, edges, batch)
        self._nodes, self._edges = nodes, edges

    def replace_snapshot(self, scope: SnapshotScope, batch: GraphMutationBatch) -> None:
        self.replace_snapshots(((scope, batch),))

    def replace_snapshots(
        self, replacements: Sequence[tuple[SnapshotScope, GraphMutationBatch]]
    ) -> None:
        """Replace every given source, or leave the prior graph untouched.

        Records owned only by the replaced sources are removed before the new batches
        are applied, so stale properties do not survive. Dangling edges are pruned once
        at the end because sources may reference each other's nodes.
        """

        nodes, edges = dict(self._nodes), dict(self._edges)
        snapshots = dict(self._snapshots)
        replaced = [
            snapshots.pop(source)
            for source in dict.fromkeys(scope.source for scope, _ in replacements)
            if source in snapshots
        ]
        kept_nodes: set[str] = set().union(*(entry[1] for entry in snapshots.values()))
        kept_edges: set[_EdgeKey] = set().union(*(entry[2] for entry in snapshots.values()))
        for _, owned_nodes, owned_edges in replaced:
            for node_id in owned_nodes - kept_nodes:
                nodes.pop(node_id, None)
            for key in owned_edges - kept_edges:
                edges.pop(key, None)

        for scope, batch in replacements:
            self._apply_to(nodes, edges, batch)
            _, owned_nodes, owned_edges = snapshots.get(scope.source, ("", set(), set()))
            snapshots[scope.source] = (
                scope.snapshot_id,
                owned_nodes | {item.node.node_id for item in batch.node_mutations},
                owned_edges
                | {
                    (
                        item.edge.edge_type,
                        item.edge.source.node_id,
                        item.edge.target.node_id,
                        item.edge.key_parts,
                    )
                    for item in batch.edge_mutations
                },
            )
        edges = {
            key: edge
            for key, edge in edges.items()
            if edge.source_id in nodes and edge.target_id in nodes
        }
        self._nodes, self._edges, self._snapshots = nodes, edges, snapshots

    def read_snapshot(self, source: str) -> tuple[tuple[GraphNode, ...], tuple[GraphEdge, ...]]:
        _, owned_nodes, owned_edges = self._snapshots.get(source, ("", set(), set()))
        return (
            tuple(self._nodes[key] for key in sorted(owned_nodes) if key in self._nodes),
            tuple(self._edges[key] for key in sorted(owned_edges) if key in self._edges),
        )

    def snapshot_id(self, source: str) -> str | None:
        snapshot = self._snapshots.get(source)
        return snapshot[0] if snapshot is not None else None

    @staticmethod
    def _apply_to(
        nodes: dict[str, GraphNode],
        edges: dict[_EdgeKey, GraphEdge],
        batch: GraphMutationBatch,
    ) -> None:
        for mutation in batch.node_mutations:
            existing = nodes.get(mutation.node.node_id)
            labels = set(mutation.node.labels) | (set(existing.labels) if existing else set())
            properties = {**(existing.properties if existing else {}), **mutation.properties}
            nodes[mutation.node.node_id] = GraphNode(
                mutation.node.node_id,
                mutation.node.node_type,
                tuple(sorted(labels)),
                dict(sorted(properties.items())),
            )
        for edge_mutation in batch.edge_mutations:
            edge = GraphEdge(
                edge_mutation.edge.edge_type,
                edge_mutation.edge.source.node_id,
                edge_mutation.edge.target.node_id,
                edge_mutation.edge.key_parts,
                dict(sorted(edge_mutation.properties.items())),
            )
            existing_edge = edges.get(_edge_key(edge))
            if existing_edge:
                edge = GraphEdge(
                    edge.edge_type,
                    edge.source_id,
                    edge.target_id,
                    edge.key_parts,
                    dict(sorted({**existing_edge.properties, **edge.properties}.items())),
                )
            edges[_edge_key(edge)] = edge

    def get_node(self, node_id: str) -> GraphNode | None:
        return self._nodes.get(node_id)

    def list_nodes(self, *, node_type: str | None = None) -> list[GraphNode]:
        return sorted(
            (
                node
                for node in self._nodes.values()
                if node_type is None or node.node_type == node_type
            ),
            key=lambda node: node.node_id,
        )

    def list_edges(self, *, edge_type: str | None = None) -> list[GraphEdge]:
        return sorted(
            (
                edge
                for edge in self._edges.values()
                if edge_type is None or edge.edge_type == edge_type
            ),
            key=lambda edge: (edge.edge_type, edge.source_id, edge.target_id, edge.key_parts),
        )

    def query_nodes(self, query: NodeQuery) -> GraphPage:
        _limit(query.limit)
        after = decode_cursor(query.cursor, size=1)
        rows = [
            node
            for node in self._nodes.values()
            if (query.node_type is None or node.node_type == query.node_type)
            and all(node.properties.get(item.key) == item.value for item in query.properties)
        ]
        rows.sort(key=lambda node: node.node_id)
        if after:
            rows = [node for node in rows if node.node_id > after[0]]
        page = rows[: query.limit]
        return GraphPage(
            nodes=tuple(page),
            next_cursor=encode_cursor((page[-1].node_id,)) if len(rows) > len(page) else None,
        )

    def query_edges(self, query: EdgeQuery) -> GraphPage:
        _limit(query.limit)
        after = decode_cursor(query.cursor, size=4)
        rows = [
            edge
            for edge in self._edges.values()
            if (query.edge_type is None or edge.edge_type == query.edge_type)
            and (query.source_id is None or edge.source_id == query.source_id)
            and (query.target_id is None or edge.target_id == query.target_id)
            and all(edge.properties.get(item.key) == item.value for item in query.properties)
        ]
        rows.sort(
            key=lambda edge: (
                edge.edge_type,
                edge.source_id,
                edge.target_id,
                "\x1f".join(edge.key_parts),
            )
        )
        if after:
            rows = [
                edge
                for edge in rows
                if (edge.edge_type, edge.source_id, edge.target_id, "\x1f".join(edge.key_parts))
                > after
            ]
        page = rows[: query.limit]
        return GraphPage(
            edges=tuple(page),
            next_cursor=encode_cursor(
                (
                    page[-1].edge_type,
                    page[-1].source_id,
                    page[-1].target_id,
                    "\x1f".join(page[-1].key_parts),
                )
            )
            if len(rows) > len(page)
            else None,
        )

    def get_neighbors(self, node_id: str, *, edge_type: str | None = None) -> list[GraphNode]:
        return list(self.traverse(TraversalQuery(node_id, edge_type=edge_type)).nodes)

    def traverse(self, query: TraversalQuery) -> TraversalResult:
        if query.max_depth < 1 or query.max_results < 1:
            raise ValueError("Traversal bounds must be positive")
        seen = {query.start_node_id}
        nodes: list[GraphNode] = []
        edges: dict[_EdgeKey, GraphEdge] = {}
        queue = deque([(query.start_node_id, 0)])
        while queue and len(nodes) < query.max_results:
            current, depth = queue.popleft()
            if depth == query.max_depth:
                continue
            for edge in self.list_edges(edge_type=query.edge_type):
                candidates: list[str] = []
                if (
                    query.direction in (EdgeDirection.OUTGOING, EdgeDirection.BOTH)
                    and edge.source_id == current
                ):
                    candidates.append(edge.target_id)
                if (
                    query.direction in (EdgeDirection.INCOMING, EdgeDirection.BOTH)
                    and edge.target_id == current
                ):
                    candidates.append(edge.source_id)
                for target in candidates:
                    edges[_edge_key(edge)] = edge
                    if target not in seen and target in self._nodes:
                        seen.add(target)
                        nodes.append(self._nodes[target])
                        queue.append((target, depth + 1))
                        if len(nodes) == query.max_results:
                            break
        return TraversalResult(
            tuple(nodes),
            tuple(
                sorted(
                    edges.values(),
                    key=lambda item: (item.edge_type, item.source_id, item.target_id),
                )
            ),
        )

    def get_checkpoint(self, key: str) -> str | None:
        return self._checkpoints.get(key)

    def set_checkpoint(self, key: str, value: str) -> None:
        self._checkpoints[key] = value

    def graph_stats(self) -> GraphStats:
        return GraphStats(
            len(self._nodes),
            len(self._edges),
            dict(sorted(Counter(n.node_type for n in self._nodes.values()).items())),
            dict(sorted(Counter(e.edge_type for e in self._edges.values()).items())),
        )

    def close(self) -> None:
        pass


def _limit(limit: int) -> None:
    if not 1 <= limit <= 1_000:
        raise ValueError("Graph query limit must be between 1 and 1000")
