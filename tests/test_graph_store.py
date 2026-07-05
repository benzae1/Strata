"""Tests for the in-memory graph store and config event projection."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

from strata.config import DEFAULT_CONFIG_YAML, load_config
from strata.core.graph import GraphEdgeMutation, GraphMutationBatch, GraphNodeMutation
from strata.core.references import GraphEdgeReference, GraphNodeReference
from strata.extractors import CodeStructureExtractor, ConfigExtractor, ExtractContext
from strata.graph import ConfigEventProjector, InMemoryGraphStore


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
                node_id=source_id,
                node_type=source_type,
                labels=(source_type,),
            ),
            target=GraphNodeReference(
                node_id=target_id,
                node_type=target_type,
                labels=(target_type,),
            ),
        )
    )


def _load_config(tmp_path: Path):
    config_path = tmp_path / "strata.yml"
    config_path.write_text(DEFAULT_CONFIG_YAML, encoding="utf-8")
    return load_config(config_path)


def test_in_memory_store_upserts_nodes() -> None:
    store = InMemoryGraphStore()
    batch = GraphMutationBatch(
        batch_name="nodes",
        node_mutations=(
            _node_mutation("team:payments", "Team", name="Payments Team"),
            _node_mutation("team:payments", "Team", owner="payments@example.com"),
        ),
    )

    store.apply_mutations(batch)

    node = store.get_node("team:payments")
    assert node is not None
    assert node.properties == {
        "name": "Payments Team",
        "owner": "payments@example.com",
    }


def test_in_memory_store_upserts_edges() -> None:
    store = InMemoryGraphStore()
    store.apply_mutations(
        GraphMutationBatch(
            batch_name="nodes",
            node_mutations=(
                _node_mutation("team:payments", "Team"),
                _node_mutation("service:billing", "Service"),
            ),
        )
    )
    store.apply_mutations(
        GraphMutationBatch(
            batch_name="edges",
            edge_mutations=(
                _edge_mutation("OWNS", "team:payments", "Team", "service:billing", "Service"),
                _edge_mutation("OWNS", "team:payments", "Team", "service:billing", "Service"),
            ),
        )
    )

    edges = store.list_edges(edge_type="OWNS")
    assert len(edges) == 1
    assert edges[0].source_id == "team:payments"
    assert edges[0].target_id == "service:billing"


def test_in_memory_store_supports_neighbor_lookup() -> None:
    store = InMemoryGraphStore()
    store.apply_mutations(
        GraphMutationBatch(
            batch_name="graph",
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

    assert [neighbor.node_id for neighbor in neighbors] == [
        "service:billing",
        "service:checkout",
    ]


def test_config_event_projector_emits_expected_mutations(tmp_path: Path) -> None:
    config = _load_config(tmp_path)
    events = ConfigExtractor().extract(
        ExtractContext(config=config, observed_at=datetime(2026, 1, 1, tzinfo=UTC))
    )

    batch = ConfigEventProjector().project(events)
    node_ids = {mutation.node.node_id for mutation in batch.node_mutations}
    edge_types = {mutation.edge.edge_type for mutation in batch.edge_mutations}

    assert "team:payments" in node_ids
    assert "service:billing" in node_ids
    assert "repo:billing-service" in node_ids
    assert "capability:payments" in node_ids
    assert "resource:postgres-billing" in node_ids
    assert edge_types >= {"OWNS", "DEPENDS_ON", "IMPLEMENTS", "SUPPORTS"}


def test_reapplying_same_projection_is_idempotent(tmp_path: Path) -> None:
    config = _load_config(tmp_path)
    events = ConfigExtractor().extract(ExtractContext(config=config))
    projector = ConfigEventProjector()
    batch = projector.project(events)
    store = InMemoryGraphStore()

    store.apply_mutations(batch)
    first_stats = store.graph_stats()
    store.apply_mutations(batch)
    second_stats = store.graph_stats()

    assert first_stats == second_stats
    assert second_stats.node_counts_by_type["Service"] == 1
    assert second_stats.node_counts_by_type["Team"] == 1
    assert second_stats.node_counts_by_type["Repository"] == 1
    assert second_stats.node_counts_by_type["Capability"] == 1
    assert second_stats.edge_counts_by_type["DEPENDS_ON"] == 2


def test_code_relationship_projection_is_idempotent(tmp_path: Path) -> None:
    repo_path = tmp_path / "billing-service"
    source_path = repo_path / "src" / "billing"
    source_path.mkdir(parents=True)
    (source_path / "__init__.py").write_text("", encoding="utf-8")
    (source_path / "service.py").write_text(
        """
class Base:
    def helper(self) -> int:
        return 1


class Child(Base):
    def run(self) -> int:
        return Base.helper(self)
""".strip()
        + "\n",
        encoding="utf-8",
    )

    config_path = tmp_path / "strata.yml"
    config_path.write_text(
        f"""
system:
  name: demo

repositories:
  - name: billing-service
    path: {repo_path.as_posix()}
    service: billing

services:
  - id: billing
    name: Billing
    owns:
      team: payments

teams:
  - id: payments
    name: Payments

capabilities: []
incidents:
  - path: ./incidents.json

agents:
  debt:
    enabled: true
    thresholds:
      high_risk: 0.75
      medium_risk: 0.5
""".strip()
        + "\n",
        encoding="utf-8",
    )
    config = load_config(config_path)
    events = CodeStructureExtractor().extract(
        ExtractContext(config=config, observed_at=datetime(2026, 1, 1, tzinfo=UTC))
    )
    projector = ConfigEventProjector()
    batch = projector.project(events)
    store = InMemoryGraphStore()

    store.apply_mutations(batch)
    first_stats = store.graph_stats()
    store.apply_mutations(batch)
    second_stats = store.graph_stats()

    assert first_stats == second_stats
    assert second_stats.edge_counts_by_type["CALLS"] == 1
    assert second_stats.edge_counts_by_type["INHERITS"] == 1
