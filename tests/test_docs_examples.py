"""Smoke tests for documentation example files and doc path coverage."""

from __future__ import annotations

from pathlib import Path

import pytest

_DOCS_ROOT = Path(__file__).parent.parent / "docs"
_PROJECT_ROOT = Path(__file__).parent.parent

# ---------------------------------------------------------------------------
# Doc path smoke tests
# ---------------------------------------------------------------------------

_REQUIRED_DOCS = [
    "docs/architecture.md",
    "docs/graph-schema.md",
    "docs/cli.md",
    "docs/config.md",
    "docs/extractors.md",
    "docs/agents.md",
]


@pytest.mark.parametrize("rel_path", _REQUIRED_DOCS)
def test_required_doc_file_exists(rel_path: str) -> None:
    assert (_PROJECT_ROOT / rel_path).is_file(), f"Missing documentation: {rel_path}"


def test_readme_references_docs() -> None:
    readme = (_PROJECT_ROOT / "README.md").read_text(encoding="utf-8")
    for rel_path in _REQUIRED_DOCS:
        doc_name = Path(rel_path).name
        assert doc_name in readme, f"README.md does not reference {doc_name}"


# ---------------------------------------------------------------------------
# Example extractor: compile and interface checks
# ---------------------------------------------------------------------------


def test_example_extractor_is_importable() -> None:
    from strata.examples.example_extractor import ExampleDeploymentExtractor  # noqa: F401


def test_example_extractor_has_name() -> None:
    from strata.examples.example_extractor import ExampleDeploymentExtractor

    assert isinstance(ExampleDeploymentExtractor.name, str)
    assert ExampleDeploymentExtractor.name


def test_example_extractor_implements_protocol(tmp_path: Path) -> None:
    from strata.config import DEFAULT_CONFIG_YAML, load_config
    from strata.examples.example_extractor import ExampleDeploymentExtractor
    from strata.extractors.base import ExtractContext

    config_path = tmp_path / "strata.yml"
    config_path.write_text(DEFAULT_CONFIG_YAML, encoding="utf-8")
    config = load_config(config_path)
    context = ExtractContext(config=config)

    extractor = ExampleDeploymentExtractor()
    events = extractor.extract(context)

    assert isinstance(events, list)
    assert len(events) > 0
    for event in events:
        assert event.source_name == ExampleDeploymentExtractor.name
        assert event.event_type
        assert event.subject_id


def test_example_extractor_warnings_are_tuple() -> None:
    from strata.examples.example_extractor import ExampleDeploymentExtractor

    extractor = ExampleDeploymentExtractor()
    assert isinstance(extractor.warnings, tuple)


# ---------------------------------------------------------------------------
# Example agent: compile and interface checks
# ---------------------------------------------------------------------------


def test_example_agent_is_importable() -> None:
    from strata.examples.example_agent import ExampleHighDependencyAgent  # noqa: F401


def test_example_agent_has_name() -> None:
    from strata.examples.example_agent import ExampleHighDependencyAgent

    assert isinstance(ExampleHighDependencyAgent.name, str)
    assert ExampleHighDependencyAgent.name


def test_example_agent_returns_empty_for_empty_graph() -> None:
    import tempfile

    from strata.config import DEFAULT_CONFIG_YAML, load_config
    from strata.examples.example_agent import ExampleHighDependencyAgent
    from strata.graph.memory import InMemoryGraphStore

    with tempfile.NamedTemporaryFile(suffix=".yml", mode="w", delete=False) as file_obj:
        file_obj.write(DEFAULT_CONFIG_YAML)
        tmp = Path(file_obj.name)

    config = load_config(tmp)
    tmp.unlink()

    store = InMemoryGraphStore()
    findings = ExampleHighDependencyAgent().run(graph_store=store, config=config)
    assert findings == ()


def test_example_agent_emits_finding_for_high_dependency_service(tmp_path: Path) -> None:
    from strata.config import DEFAULT_CONFIG_YAML, load_config
    from strata.core.graph import GraphMutationBatch, GraphNodeMutation
    from strata.core.references import GraphNodeReference
    from strata.examples.example_agent import _DEFAULT_THRESHOLD, ExampleHighDependencyAgent
    from strata.graph.memory import InMemoryGraphStore

    config_path = tmp_path / "strata.yml"
    config_path.write_text(DEFAULT_CONFIG_YAML, encoding="utf-8")
    config = load_config(config_path)

    store = InMemoryGraphStore()

    store.apply_mutations(
        GraphMutationBatch(
            batch_name="test",
            node_mutations=(
                GraphNodeMutation(
                    node=GraphNodeReference(
                        node_id="service:billing",
                        node_type="Service",
                        labels=("Service",),
                    ),
                    properties={"name": "Billing"},
                ),
            ),
        )
    )

    from strata.core.graph import GraphEdgeMutation
    from strata.core.references import GraphEdgeReference

    dep_mutations = tuple(
        GraphEdgeMutation(
            edge=GraphEdgeReference(
                edge_type="DEPENDS_ON",
                source=GraphNodeReference(
                    node_id="service:billing",
                    node_type="Service",
                    labels=("Service",),
                ),
                target=GraphNodeReference(
                    node_id=f"resource:dep-{index}",
                    node_type="Resource",
                    labels=("Resource",),
                ),
            )
        )
        for index in range(_DEFAULT_THRESHOLD + 1)
    )
    store.apply_mutations(
        GraphMutationBatch(batch_name="edges", edge_mutations=dep_mutations)
    )

    findings = ExampleHighDependencyAgent().run(graph_store=store, config=config)

    assert len(findings) == 1
    finding = findings[0]
    assert finding.agent_name == ExampleHighDependencyAgent.name
    assert "service:billing" in {node.node_id for node in finding.affected_nodes}
    assert len(finding.evidence) >= 1
    assert len(finding.recommendations) >= 1


# ---------------------------------------------------------------------------
# Example extractor emits valid event types
# ---------------------------------------------------------------------------


def test_example_extractor_events_have_required_fields(tmp_path: Path) -> None:
    from strata.config import DEFAULT_CONFIG_YAML, load_config
    from strata.examples.example_extractor import ExampleDeploymentExtractor
    from strata.extractors.base import ExtractContext

    config_path = tmp_path / "strata.yml"
    config_path.write_text(DEFAULT_CONFIG_YAML, encoding="utf-8")
    config = load_config(config_path)
    context = ExtractContext(config=config)

    extractor = ExampleDeploymentExtractor()
    events = extractor.extract(context)

    for event in events:
        assert event.event_type, "event_type must be non-empty"
        assert event.subject_id, "subject_id must be non-empty"
        assert event.source_name, "source_name must be non-empty"
        assert isinstance(event.attributes, dict)
        for key, value in event.attributes.items():
            assert isinstance(key, str) and isinstance(value, str), "attributes must be str->str"
