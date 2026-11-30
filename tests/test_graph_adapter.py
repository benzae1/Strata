"""Contract tests for graph adapters, plus SQLite-specific and config tests."""

from __future__ import annotations

from pathlib import Path

import pytest

from strata.config.models import GraphStoreConfig
from strata.core.graph import (
    GraphEdgeMutation,
    GraphMutationBatch,
    GraphNodeMutation,
    SnapshotScope,
)
from strata.core.references import GraphEdgeReference, GraphNodeReference
from strata.graph.factory import build_graph_store
from strata.graph.memory import InMemoryGraphStore
from strata.graph.models import EdgeDirection, NodeQuery, PropertyPredicate, TraversalQuery
from strata.graph.sqlite import SQLiteGraphStore
from strata.graph.store import GraphStore

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _node_mutation(node_id: str, node_type: str, **properties: str) -> GraphNodeMutation:
    return GraphNodeMutation(
        node=GraphNodeReference(node_id=node_id, node_type=node_type, labels=(node_type,)),
        properties=properties,
    )


def _edge_mutation(
    edge_type: str,
    source_id: str,
    source_type: str,
    target_id: str,
    target_type: str,
) -> GraphEdgeMutation:
    return GraphEdgeMutation(
        edge=GraphEdgeReference(
            edge_type=edge_type,
            source=GraphNodeReference(
                node_id=source_id, node_type=source_type, labels=(source_type,)
            ),
            target=GraphNodeReference(
                node_id=target_id, node_type=target_type, labels=(target_type,)
            ),
        )
    )


def _make_batch(
    *,
    node_mutations: tuple[GraphNodeMutation, ...] = (),
    edge_mutations: tuple[GraphEdgeMutation, ...] = (),
) -> GraphMutationBatch:
    return GraphMutationBatch(
        batch_name="test",
        node_mutations=node_mutations,
        edge_mutations=edge_mutations,
    )


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture()
def memory_store() -> InMemoryGraphStore:
    return InMemoryGraphStore()


@pytest.fixture()
def sqlite_store(tmp_path: Path) -> SQLiteGraphStore:
    store = SQLiteGraphStore(tmp_path / "test.db")
    yield store
    store.close()


@pytest.fixture(params=["memory", "sqlite"])
def store(request: pytest.FixtureRequest, tmp_path: Path):
    """Parameterized fixture yielding both adapter implementations."""
    if request.param == "memory":
        yield InMemoryGraphStore()
    else:
        s = SQLiteGraphStore(tmp_path / "test.db")
        yield s
        s.close()


# ---------------------------------------------------------------------------
# Contract tests (run against both adapters)
# ---------------------------------------------------------------------------


def test_contract_upserts_nodes(store: GraphStore) -> None:
    batch = _make_batch(
        node_mutations=(
            _node_mutation("team:payments", "Team", name="Payments Team"),
            _node_mutation("team:payments", "Team", owner="payments@example.com"),
        )
    )
    store.apply_mutations(batch)

    node = store.get_node("team:payments")
    assert node is not None
    assert node.properties == {"name": "Payments Team", "owner": "payments@example.com"}


def test_contract_upserts_edges_idempotently(store: GraphStore) -> None:
    store.apply_mutations(
        _make_batch(
            node_mutations=(
                _node_mutation("team:payments", "Team"),
                _node_mutation("service:billing", "Service"),
            )
        )
    )
    edge_batch = _make_batch(
        edge_mutations=(
            _edge_mutation("OWNS", "team:payments", "Team", "service:billing", "Service"),
            _edge_mutation("OWNS", "team:payments", "Team", "service:billing", "Service"),
        )
    )
    store.apply_mutations(edge_batch)

    edges = store.list_edges(edge_type="OWNS")
    assert len(edges) == 1
    assert edges[0].source_id == "team:payments"
    assert edges[0].target_id == "service:billing"


def test_contract_list_nodes_filtered_by_type(store: GraphStore) -> None:
    store.apply_mutations(
        _make_batch(
            node_mutations=(
                _node_mutation("team:payments", "Team"),
                _node_mutation("service:billing", "Service"),
            )
        )
    )
    teams = store.list_nodes(node_type="Team")
    assert len(teams) == 1
    assert teams[0].node_id == "team:payments"


def test_contract_get_neighbors(store: GraphStore) -> None:
    store.apply_mutations(
        _make_batch(
            node_mutations=(
                _node_mutation("team:payments", "Team"),
                _node_mutation("service:billing", "Service"),
                _node_mutation("service:checkout", "Service"),
            ),
            edge_mutations=(
                _edge_mutation("OWNS", "team:payments", "Team", "service:billing", "Service"),
                _edge_mutation("OWNS", "team:payments", "Team", "service:checkout", "Service"),
            ),
        )
    )

    neighbors = store.get_neighbors("team:payments", edge_type="OWNS")
    assert sorted(n.node_id for n in neighbors) == ["service:billing", "service:checkout"]


def test_contract_graph_stats(store: GraphStore) -> None:
    store.apply_mutations(
        _make_batch(
            node_mutations=(
                _node_mutation("team:payments", "Team"),
                _node_mutation("service:billing", "Service"),
            ),
            edge_mutations=(
                _edge_mutation("OWNS", "team:payments", "Team", "service:billing", "Service"),
            ),
        )
    )

    stats = store.graph_stats()
    assert stats.node_count == 2
    assert stats.edge_count == 1
    assert stats.node_counts_by_type == {"Service": 1, "Team": 1}
    assert stats.edge_counts_by_type == {"OWNS": 1}


def test_contract_reapplying_mutations_is_idempotent(store: GraphStore) -> None:
    batch = _make_batch(
        node_mutations=(
            _node_mutation("team:payments", "Team", name="Payments Team"),
            _node_mutation("service:billing", "Service"),
        ),
        edge_mutations=(
            _edge_mutation("OWNS", "team:payments", "Team", "service:billing", "Service"),
        ),
    )
    store.apply_mutations(batch)
    first = store.graph_stats()
    store.apply_mutations(batch)
    second = store.graph_stats()

    assert first == second


def test_contract_missing_node_returns_none(store: GraphStore) -> None:
    assert store.get_node("nonexistent") is None


def test_contract_replaces_only_one_source_snapshot(store: GraphStore) -> None:
    first = _make_batch(
        node_mutations=(
            _node_mutation("file:old", "File"),
            _node_mutation("file:shared", "File"),
        )
    )
    store.replace_snapshot(SnapshotScope("code", "one"), first)
    store.replace_snapshot(
        SnapshotScope("code", "two"),
        _make_batch(node_mutations=(_node_mutation("file:new", "File"),)),
    )
    assert store.get_node("file:old") is None
    assert store.get_node("file:new") is not None


def test_contract_queries_pages_and_traverses_both_directions(store: GraphStore) -> None:
    store.apply_mutations(
        _make_batch(
            node_mutations=(
                _node_mutation("service:a", "Service", owner="platform"),
                _node_mutation("service:b", "Service", owner="payments"),
                _node_mutation("service:c", "Service", owner="payments"),
            ),
            edge_mutations=(
                _edge_mutation("DEPENDS_ON", "service:a", "Service", "service:b", "Service"),
                _edge_mutation("DEPENDS_ON", "service:c", "Service", "service:a", "Service"),
            ),
        )
    )
    first = store.query_nodes(NodeQuery(node_type="Service", limit=1))
    assert [node.node_id for node in first.nodes] == ["service:a"]
    assert first.next_cursor is not None
    second = store.query_nodes(NodeQuery(node_type="Service", limit=2, cursor=first.next_cursor))
    assert [node.node_id for node in second.nodes] == ["service:b", "service:c"]
    filtered = store.query_nodes(NodeQuery(properties=(PropertyPredicate("owner", "payments"),)))
    assert [node.node_id for node in filtered.nodes] == ["service:b", "service:c"]
    traversal = store.traverse(TraversalQuery("service:a", direction=EdgeDirection.BOTH))
    assert [node.node_id for node in traversal.nodes] == ["service:b", "service:c"]


def test_contract_checkpoints_persist(store: GraphStore) -> None:
    assert store.get_checkpoint("code") is None
    store.set_checkpoint("code", "abc")
    assert store.get_checkpoint("code") == "abc"


# ---------------------------------------------------------------------------
# SQLite-specific: persistence across instances
# ---------------------------------------------------------------------------


def test_sqlite_persists_across_instances(tmp_path: Path) -> None:
    db_path = tmp_path / "persist.db"

    store_a = SQLiteGraphStore(db_path)
    store_a.apply_mutations(
        _make_batch(node_mutations=(_node_mutation("team:payments", "Team", name="Payments"),))
    )
    store_a.close()

    store_b = SQLiteGraphStore(db_path)
    node = store_b.get_node("team:payments")
    store_b.close()

    assert node is not None
    assert node.properties["name"] == "Payments"


def test_sqlite_idempotent_upsert_across_instances(tmp_path: Path) -> None:
    db_path = tmp_path / "persist.db"
    batch = _make_batch(node_mutations=(_node_mutation("team:payments", "Team", name="Payments"),))

    for _ in range(3):
        store = SQLiteGraphStore(db_path)
        store.apply_mutations(batch)
        stats = store.graph_stats()
        store.close()
        assert stats.node_count == 1


# ---------------------------------------------------------------------------
# Adapter config and factory tests
# ---------------------------------------------------------------------------


def test_graph_store_config_defaults() -> None:
    config = GraphStoreConfig()
    assert config.adapter == "memory"
    assert config.path is None


def test_graph_store_config_rejects_unknown_adapter() -> None:
    with pytest.raises(ValueError, match="adapter"):
        GraphStoreConfig(adapter="neo4j")


def test_factory_returns_memory_store() -> None:
    store = build_graph_store(GraphStoreConfig(adapter="memory"))
    assert isinstance(store, InMemoryGraphStore)


def test_factory_returns_sqlite_store(tmp_path: Path) -> None:
    db_path = tmp_path / "graph.db"
    store = build_graph_store(GraphStoreConfig(adapter="sqlite", path=db_path))
    assert isinstance(store, SQLiteGraphStore)
    store.close()  # type: ignore[union-attr]


def test_factory_sqlite_with_config_dir_relative_path(tmp_path: Path) -> None:
    config = GraphStoreConfig(adapter="sqlite", path=Path("my.db"))
    store = build_graph_store(config, config_dir=tmp_path)
    assert isinstance(store, SQLiteGraphStore)
    assert (tmp_path / "my.db").exists()
    store.close()  # type: ignore[union-attr]


def test_factory_env_var_overrides_config(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("STRATA_GRAPH_ADAPTER", "memory")
    store = build_graph_store(GraphStoreConfig(adapter="sqlite", path=tmp_path / "g.db"))
    assert isinstance(store, InMemoryGraphStore)


def test_factory_env_path_overrides_config_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    env_db = tmp_path / "env.db"
    monkeypatch.setenv("STRATA_GRAPH_ADAPTER", "sqlite")
    monkeypatch.setenv("STRATA_GRAPH_PATH", str(env_db))
    store = build_graph_store(GraphStoreConfig(adapter="memory"))
    assert isinstance(store, SQLiteGraphStore)
    assert env_db.exists()
    store.close()  # type: ignore[union-attr]
