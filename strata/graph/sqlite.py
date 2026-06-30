"""SQLite-backed persistent graph adapter."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

from strata.core.graph import GraphMutationBatch
from strata.graph.models import GraphEdge, GraphNode, GraphStats


class SQLiteGraphStore:
    """Persistent graph adapter backed by SQLite with idempotent upserts."""

    def __init__(self, db_path: Path) -> None:
        self._db_path = db_path
        self._conn = sqlite3.connect(str(db_path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._init_schema()

    def _init_schema(self) -> None:
        with self._conn:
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
                    PRIMARY KEY (edge_type, source_id, target_id, key_parts)
                );
                CREATE INDEX IF NOT EXISTS idx_edges_source ON edges (source_id);
                CREATE INDEX IF NOT EXISTS idx_edges_type ON edges (edge_type);
                CREATE INDEX IF NOT EXISTS idx_nodes_type ON nodes (node_type);
            """)

    def apply_mutations(self, batch: GraphMutationBatch) -> None:
        with self._conn:
            for node_mutation in batch.node_mutations:
                node_id = node_mutation.node.node_id
                new_labels = set(node_mutation.node.labels)
                new_props = dict(node_mutation.properties)

                row = self._conn.execute(
                    "SELECT labels, properties FROM nodes WHERE node_id = ?",
                    (node_id,),
                ).fetchone()

                if row is not None:
                    merged_labels = tuple(
                        sorted(set(json.loads(row["labels"])) | new_labels)
                    )
                    merged_props = dict(
                        sorted({**json.loads(row["properties"]), **new_props}.items())
                    )
                else:
                    merged_labels = tuple(sorted(new_labels))
                    merged_props = dict(sorted(new_props.items()))

                self._conn.execute(
                    """
                    INSERT INTO nodes (node_id, node_type, labels, properties)
                    VALUES (?, ?, ?, ?)
                    ON CONFLICT (node_id) DO UPDATE SET
                        labels = excluded.labels,
                        properties = excluded.properties
                    """,
                    (
                        node_id,
                        node_mutation.node.node_type,
                        json.dumps(list(merged_labels)),
                        json.dumps(merged_props),
                    ),
                )

            for edge_mutation in batch.edge_mutations:
                edge_type = edge_mutation.edge.edge_type
                source_id = edge_mutation.edge.source.node_id
                target_id = edge_mutation.edge.target.node_id
                key_parts = json.dumps(list(edge_mutation.edge.key_parts))
                new_props = dict(edge_mutation.properties)

                row = self._conn.execute(
                    """SELECT properties FROM edges
                       WHERE edge_type=? AND source_id=? AND target_id=? AND key_parts=?""",
                    (edge_type, source_id, target_id, key_parts),
                ).fetchone()

                merged_props = dict(
                    sorted(
                        ({**json.loads(row["properties"]), **new_props} if row else new_props).items()
                    )
                )

                self._conn.execute(
                    """
                    INSERT INTO edges (edge_type, source_id, target_id, key_parts, properties)
                    VALUES (?, ?, ?, ?, ?)
                    ON CONFLICT (edge_type, source_id, target_id, key_parts) DO UPDATE SET
                        properties = excluded.properties
                    """,
                    (edge_type, source_id, target_id, key_parts, json.dumps(merged_props)),
                )

    def get_node(self, node_id: str) -> GraphNode | None:
        row = self._conn.execute(
            "SELECT node_id, node_type, labels, properties FROM nodes WHERE node_id = ?",
            (node_id,),
        ).fetchone()
        if row is None:
            return None
        return _row_to_node(row)

    def list_nodes(self, *, node_type: str | None = None) -> list[GraphNode]:
        if node_type is not None:
            rows = self._conn.execute(
                "SELECT node_id, node_type, labels, properties FROM nodes"
                " WHERE node_type = ? ORDER BY node_id",
                (node_type,),
            ).fetchall()
        else:
            rows = self._conn.execute(
                "SELECT node_id, node_type, labels, properties FROM nodes ORDER BY node_id"
            ).fetchall()
        return [_row_to_node(row) for row in rows]

    def list_edges(self, *, edge_type: str | None = None) -> list[GraphEdge]:
        if edge_type is not None:
            rows = self._conn.execute(
                "SELECT edge_type, source_id, target_id, key_parts, properties FROM edges"
                " WHERE edge_type = ? ORDER BY edge_type, source_id, target_id",
                (edge_type,),
            ).fetchall()
        else:
            rows = self._conn.execute(
                "SELECT edge_type, source_id, target_id, key_parts, properties FROM edges"
                " ORDER BY edge_type, source_id, target_id"
            ).fetchall()
        return [_row_to_edge(row) for row in rows]

    def get_neighbors(self, node_id: str, *, edge_type: str | None = None) -> list[GraphNode]:
        if edge_type is not None:
            rows = self._conn.execute(
                """SELECT n.node_id, n.node_type, n.labels, n.properties
                   FROM edges e JOIN nodes n ON n.node_id = e.target_id
                   WHERE e.source_id = ? AND e.edge_type = ?
                   ORDER BY n.node_id""",
                (node_id, edge_type),
            ).fetchall()
        else:
            rows = self._conn.execute(
                """SELECT n.node_id, n.node_type, n.labels, n.properties
                   FROM edges e JOIN nodes n ON n.node_id = e.target_id
                   WHERE e.source_id = ?
                   ORDER BY n.node_id""",
                (node_id,),
            ).fetchall()
        return [_row_to_node(row) for row in rows]

    def graph_stats(self) -> GraphStats:
        node_count: int = self._conn.execute("SELECT COUNT(*) FROM nodes").fetchone()[0]
        edge_count: int = self._conn.execute("SELECT COUNT(*) FROM edges").fetchone()[0]
        node_type_rows = self._conn.execute(
            "SELECT node_type, COUNT(*) AS cnt FROM nodes GROUP BY node_type ORDER BY node_type"
        ).fetchall()
        edge_type_rows = self._conn.execute(
            "SELECT edge_type, COUNT(*) AS cnt FROM edges GROUP BY edge_type ORDER BY edge_type"
        ).fetchall()
        return GraphStats(
            node_count=node_count,
            edge_count=edge_count,
            node_counts_by_type={row["node_type"]: row["cnt"] for row in node_type_rows},
            edge_counts_by_type={row["edge_type"]: row["cnt"] for row in edge_type_rows},
        )

    def close(self) -> None:
        self._conn.close()


def _row_to_node(row: sqlite3.Row) -> GraphNode:
    return GraphNode(
        node_id=row["node_id"],
        node_type=row["node_type"],
        labels=tuple(json.loads(row["labels"])),
        properties=json.loads(row["properties"]),
    )


def _row_to_edge(row: sqlite3.Row) -> GraphEdge:
    return GraphEdge(
        edge_type=row["edge_type"],
        source_id=row["source_id"],
        target_id=row["target_id"],
        key_parts=tuple(json.loads(row["key_parts"])),
        properties=json.loads(row["properties"]),
    )
