"""SQLite graph adapter with versioned schema and transactional snapshots."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Sequence
from pathlib import Path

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

_SCHEMA_VERSION = 2


class SQLiteGraphStore:
    def __init__(self, db_path: Path) -> None:
        self._conn = sqlite3.connect(str(db_path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA foreign_keys=ON")
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._init_schema()

    def _init_schema(self) -> None:
        version = int(self._conn.execute("PRAGMA user_version").fetchone()[0])
        if version > _SCHEMA_VERSION:
            raise RuntimeError(
                f"Graph database schema {version} is newer than "
                f"supported version {_SCHEMA_VERSION}."
            )
        with self._conn:
            if version < 1:
                self._conn.executescript("""
            CREATE TABLE IF NOT EXISTS nodes (
                node_id TEXT PRIMARY KEY,
                node_type TEXT NOT NULL,
                labels TEXT NOT NULL,
                properties TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS edges (
                edge_type TEXT NOT NULL,
                source_id TEXT NOT NULL,
                target_id TEXT NOT NULL,
                key_parts TEXT NOT NULL,
                properties TEXT NOT NULL,
                PRIMARY KEY(edge_type, source_id, target_id, key_parts)
            );
            CREATE INDEX IF NOT EXISTS idx_nodes_type ON nodes(node_type);
            CREATE INDEX IF NOT EXISTS idx_edges_source ON edges(source_id);
            CREATE INDEX IF NOT EXISTS idx_edges_target ON edges(target_id);
            CREATE INDEX IF NOT EXISTS idx_edges_type_source ON edges(edge_type,source_id);
            CREATE INDEX IF NOT EXISTS idx_edges_type_target ON edges(edge_type,target_id);
            """)
                self._conn.execute("PRAGMA user_version=1")
                version = 1
            if version < 2:
                self._conn.executescript("""
                CREATE TABLE IF NOT EXISTS snapshots (
                    source TEXT PRIMARY KEY,
                    snapshot_id TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS snapshot_nodes (
                    source TEXT NOT NULL,
                    node_id TEXT NOT NULL,
                    PRIMARY KEY(source,node_id)
                );
                CREATE TABLE IF NOT EXISTS snapshot_edges (
                    source TEXT NOT NULL,
                    edge_type TEXT NOT NULL,
                    source_id TEXT NOT NULL,
                    target_id TEXT NOT NULL,
                    key_parts TEXT NOT NULL,
                    PRIMARY KEY(source,edge_type,source_id,target_id,key_parts)
                );
                CREATE TABLE IF NOT EXISTS graph_checkpoints (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                );
                """)
                self._conn.execute("PRAGMA user_version=2")

    def apply_mutations(self, batch: GraphMutationBatch) -> None:
        if batch.snapshot_scope is not None:
            self.replace_snapshot(batch.snapshot_scope, batch)
            return
        with self._conn:
            self._apply(batch)

    def _apply(self, batch: GraphMutationBatch) -> None:
        for mutation in batch.node_mutations:
            row = self._conn.execute(
                "SELECT labels, properties FROM nodes WHERE node_id=?", (mutation.node.node_id,)
            ).fetchone()
            labels = sorted(
                set(mutation.node.labels) | (set(json.loads(row["labels"])) if row else set())
            )
            properties = dict(
                sorted(
                    {
                        **(json.loads(row["properties"]) if row else {}),
                        **mutation.properties,
                    }.items()
                )
            )
            self._conn.execute(
                "INSERT INTO nodes VALUES(?,?,?,?) ON CONFLICT(node_id) DO UPDATE SET "
                "node_type=excluded.node_type,labels=excluded.labels,"
                "properties=excluded.properties",
                (
                    mutation.node.node_id,
                    mutation.node.node_type,
                    json.dumps(labels),
                    json.dumps(properties),
                ),
            )
        for edge_mutation in batch.edge_mutations:
            key_parts = json.dumps(list(edge_mutation.edge.key_parts))
            values = (
                edge_mutation.edge.edge_type,
                edge_mutation.edge.source.node_id,
                edge_mutation.edge.target.node_id,
                key_parts,
            )
            row = self._conn.execute(
                "SELECT properties FROM edges "
                "WHERE edge_type=? AND source_id=? AND target_id=? AND key_parts=?",
                values,
            ).fetchone()
            properties = dict(
                sorted(
                    {
                        **(json.loads(row["properties"]) if row else {}),
                        **edge_mutation.properties,
                    }.items()
                )
            )
            self._conn.execute(
                "INSERT INTO edges VALUES(?,?,?,?,?) "
                "ON CONFLICT(edge_type,source_id,target_id,key_parts) "
                "DO UPDATE SET properties=excluded.properties",
                (*values, json.dumps(properties)),
            )

    def replace_snapshot(self, scope: SnapshotScope, batch: GraphMutationBatch) -> None:
        self.replace_snapshots(((scope, batch),))

    def replace_snapshots(
        self, replacements: Sequence[tuple[SnapshotScope, GraphMutationBatch]]
    ) -> None:
        """Replace every given source in one transaction.

        Records owned only by the replaced sources are removed before the new batches
        are applied, so stale properties do not survive. Dangling edges are pruned once
        at the end because sources may reference each other's nodes.
        """

        sources = [scope.source for scope, _ in replacements]
        with self._conn:
            for source in sources:
                self._remove_exclusive_records(source, sources)
            for source in sources:
                self._conn.execute("DELETE FROM snapshot_nodes WHERE source=?", (source,))
                self._conn.execute("DELETE FROM snapshot_edges WHERE source=?", (source,))
            for scope, batch in replacements:
                self._apply(batch)
                self._record_ownership(scope, batch)
            self._conn.execute(
                "DELETE FROM edges WHERE source_id NOT IN (SELECT node_id FROM nodes) "
                "OR target_id NOT IN (SELECT node_id FROM nodes)"
            )

    def _remove_exclusive_records(self, source: str, replaced: Sequence[str]) -> None:
        marks = ",".join("?" for _ in replaced)
        self._conn.execute(
            "DELETE FROM edges WHERE EXISTS (SELECT 1 FROM snapshot_edges s WHERE s.source=? "
            "AND s.edge_type=edges.edge_type AND s.source_id=edges.source_id "
            "AND s.target_id=edges.target_id AND s.key_parts=edges.key_parts) "
            f"AND NOT EXISTS (SELECT 1 FROM snapshot_edges o WHERE o.source NOT IN ({marks}) "
            "AND o.edge_type=edges.edge_type AND o.source_id=edges.source_id "
            "AND o.target_id=edges.target_id AND o.key_parts=edges.key_parts)",
            (source, *replaced),
        )
        self._conn.execute(
            "DELETE FROM nodes WHERE node_id IN "
            "(SELECT node_id FROM snapshot_nodes WHERE source=?) AND node_id NOT IN "
            f"(SELECT node_id FROM snapshot_nodes WHERE source NOT IN ({marks}))",
            (source, *replaced),
        )

    def _record_ownership(self, scope: SnapshotScope, batch: GraphMutationBatch) -> None:
        self._conn.executemany(
            "INSERT OR IGNORE INTO snapshot_nodes VALUES(?,?)",
            ((scope.source, item.node.node_id) for item in batch.node_mutations),
        )
        self._conn.executemany(
            "INSERT OR IGNORE INTO snapshot_edges VALUES(?,?,?,?,?)",
            (
                (
                    scope.source,
                    item.edge.edge_type,
                    item.edge.source.node_id,
                    item.edge.target.node_id,
                    json.dumps(list(item.edge.key_parts)),
                )
                for item in batch.edge_mutations
            ),
        )
        self._conn.execute(
            "INSERT INTO snapshots VALUES(?,?) "
            "ON CONFLICT(source) DO UPDATE SET snapshot_id=excluded.snapshot_id",
            (scope.source, scope.snapshot_id),
        )

    def read_snapshot(self, source: str) -> tuple[tuple[GraphNode, ...], tuple[GraphEdge, ...]]:
        nodes = self._conn.execute(
            "SELECT n.* FROM nodes n JOIN snapshot_nodes s ON s.node_id=n.node_id "
            "WHERE s.source=? ORDER BY n.node_id",
            (source,),
        )
        edges = self._conn.execute(
            "SELECT e.* FROM edges e JOIN snapshot_edges s ON s.edge_type=e.edge_type "
            "AND s.source_id=e.source_id AND s.target_id=e.target_id "
            "AND s.key_parts=e.key_parts WHERE s.source=? "
            "ORDER BY e.edge_type,e.source_id,e.target_id,e.key_parts",
            (source,),
        )
        return tuple(map(_node, nodes)), tuple(map(_edge, edges))

    def snapshot_id(self, source: str) -> str | None:
        row = self._conn.execute(
            "SELECT snapshot_id FROM snapshots WHERE source=?", (source,)
        ).fetchone()
        return str(row[0]) if row is not None else None

    def get_node(self, node_id: str) -> GraphNode | None:
        row = self._conn.execute("SELECT * FROM nodes WHERE node_id=?", (node_id,)).fetchone()
        return _node(row) if row else None

    def list_nodes(self, *, node_type: str | None = None) -> list[GraphNode]:
        sql = (
            "SELECT * FROM nodes"
            + (" WHERE node_type=?" if node_type else "")
            + " ORDER BY node_id"
        )
        return [_node(row) for row in self._conn.execute(sql, (node_type,) if node_type else ())]

    def list_edges(self, *, edge_type: str | None = None) -> list[GraphEdge]:
        sql = (
            "SELECT * FROM edges"
            + (" WHERE edge_type=?" if edge_type else "")
            + " ORDER BY edge_type,source_id,target_id,key_parts"
        )
        return [_edge(row) for row in self._conn.execute(sql, (edge_type,) if edge_type else ())]

    def query_nodes(self, query: NodeQuery) -> GraphPage:
        _check_limit(query.limit)
        after = decode_cursor(query.cursor, size=1)
        sql, args = "SELECT * FROM nodes WHERE 1=1", []
        if query.node_type:
            sql += " AND node_type=?"
            args.append(query.node_type)
        for item in query.properties:
            sql += " AND json_extract(properties, ?) = ?"
            args.extend((f"$.{item.key}", item.value))
        if after:
            sql += " AND node_id>?"
            args.append(after[0])
        rows = [
            _node(row)
            for row in self._conn.execute(
                sql + " ORDER BY node_id LIMIT ?", (*args, query.limit + 1)
            )
        ]
        page = rows[: query.limit]
        return GraphPage(
            nodes=tuple(page),
            next_cursor=encode_cursor((page[-1].node_id,)) if len(rows) > len(page) else None,
        )

    def query_edges(self, query: EdgeQuery) -> GraphPage:
        _check_limit(query.limit)
        after = decode_cursor(query.cursor, size=4)
        sql, args = "SELECT * FROM edges WHERE 1=1", []
        for column, value in (
            ("edge_type", query.edge_type),
            ("source_id", query.source_id),
            ("target_id", query.target_id),
        ):
            if value:
                sql += f" AND {column}=?"
                args.append(value)
        for item in query.properties:
            sql += " AND json_extract(properties, ?) = ?"
            args.extend((f"$.{item.key}", item.value))
        if after:
            sql += " AND (edge_type,source_id,target_id,key_parts) > (?,?,?,?)"
            args.extend(after)
        rows = [
            _edge(row)
            for row in self._conn.execute(
                sql + " ORDER BY edge_type,source_id,target_id,key_parts LIMIT ?",
                (*args, query.limit + 1),
            )
        ]
        page = rows[: query.limit]
        return GraphPage(
            edges=tuple(page),
            next_cursor=encode_cursor(
                (
                    page[-1].edge_type,
                    page[-1].source_id,
                    page[-1].target_id,
                    json.dumps(list(page[-1].key_parts)),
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
        results: list[GraphNode] = []
        edge_results: dict[tuple[str, str, str, tuple[str, ...]], GraphEdge] = {}
        queue = [(query.start_node_id, 0)]
        while queue and len(results) < query.max_results:
            current, depth = queue.pop(0)
            if depth == query.max_depth:
                continue
            where = []
            args = []
            if query.direction in (EdgeDirection.OUTGOING, EdgeDirection.BOTH):
                where.append("source_id=?")
                args.append(current)
            if query.direction in (EdgeDirection.INCOMING, EdgeDirection.BOTH):
                where.append("target_id=?")
                args.append(current)
            sql = (
                "SELECT * FROM edges WHERE ("
                + " OR ".join(where)
                + ")"
                + (" AND edge_type=?" if query.edge_type else "")
                + " ORDER BY edge_type,source_id,target_id,key_parts"
            )
            if query.edge_type:
                args.append(query.edge_type)
            for row in self._conn.execute(sql, args):
                edge = _edge(row)
                edge_results[(edge.edge_type, edge.source_id, edge.target_id, edge.key_parts)] = (
                    edge
                )
                target = edge.target_id if edge.source_id == current else edge.source_id
                if target not in seen and (node := self.get_node(target)):
                    seen.add(target)
                    results.append(node)
                    queue.append((target, depth + 1))
                    if len(results) == query.max_results:
                        break
        return TraversalResult(tuple(results), tuple(edge_results.values()))

    def get_checkpoint(self, key: str) -> str | None:
        row = self._conn.execute(
            "SELECT value FROM graph_checkpoints WHERE key=?", (key,)
        ).fetchone()
        return str(row[0]) if row else None

    def set_checkpoint(self, key: str, value: str) -> None:
        with self._conn:
            self._conn.execute(
                "INSERT INTO graph_checkpoints VALUES(?,?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (key, value),
            )

    def graph_stats(self) -> GraphStats:
        nodes = self._conn.execute(
            "SELECT node_type,COUNT(*) count FROM nodes GROUP BY node_type ORDER BY node_type"
        ).fetchall()
        edges = self._conn.execute(
            "SELECT edge_type,COUNT(*) count FROM edges GROUP BY edge_type ORDER BY edge_type"
        ).fetchall()
        return GraphStats(
            sum(r["count"] for r in nodes),
            sum(r["count"] for r in edges),
            {r["node_type"]: r["count"] for r in nodes},
            {r["edge_type"]: r["count"] for r in edges},
        )

    def close(self) -> None:
        self._conn.close()


def _node(row: sqlite3.Row) -> GraphNode:
    return GraphNode(
        row["node_id"],
        row["node_type"],
        tuple(json.loads(row["labels"])),
        json.loads(row["properties"]),
    )


def _edge(row: sqlite3.Row) -> GraphEdge:
    return GraphEdge(
        row["edge_type"],
        row["source_id"],
        row["target_id"],
        tuple(json.loads(row["key_parts"])),
        json.loads(row["properties"]),
    )


def _check_limit(limit: int) -> None:
    if not 1 <= limit <= 1000:
        raise ValueError("Graph query limit must be between 1 and 1000")
