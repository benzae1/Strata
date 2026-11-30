"""Tests for read-only source resolution used by LLM-assisted agents."""

from __future__ import annotations

from pathlib import Path

import pytest

from strata.config.models import (
    AgentsConfig,
    DebtAgentConfig,
    DebtThresholdsConfig,
    DebtWeightsConfig,
    ExtractorsConfig,
    LLMConfig,
    RepositoryConfig,
    StrataConfig,
    SystemConfig,
)
from strata.core.graph import GraphEdgeMutation, GraphMutationBatch, GraphNodeMutation
from strata.core.references import GraphEdgeReference, GraphNodeReference
from strata.graph import InMemoryGraphStore
from strata.llm.source import SourceLocator


def test_file_node_resolves_to_full_file_text(tmp_path: Path) -> None:
    repo_path = _write_fixture_repo(tmp_path)
    store = _build_source_fixture_store()
    locator = SourceLocator(_sample_config(repo_path))

    source_slice = locator.locate(
        GraphNodeReference(
            node_id="file:billing-service:billing/payment_rules.py",
            node_type="File",
        ),
        store,
    )

    assert source_slice is not None
    assert source_slice.repository_id == "repo:billing-service"
    assert source_slice.start_line == 1
    assert source_slice.end_line == 9
    assert "class PaymentRules" in source_slice.text
    assert "return amount * 2" in source_slice.text


def test_function_node_resolves_to_bounded_symbol_span(tmp_path: Path) -> None:
    repo_path = _write_fixture_repo(tmp_path)
    store = _build_source_fixture_store()
    locator = SourceLocator(_sample_config(repo_path))

    source_slice = locator.locate(
        GraphNodeReference(
            node_id="function:billing-service:billing/payment_rules.py:paymentrules.apply",
            node_type="Function",
        ),
        store,
    )

    assert source_slice is not None
    assert source_slice.start_line == 4
    assert source_slice.end_line == 7
    assert source_slice.text.splitlines() == [
        "    def apply(self, amount: int) -> int:",
        "        if amount > 10:",
        "            return amount * 2",
        "        return amount",
    ]


def test_missing_file_warns_and_returns_none(tmp_path: Path) -> None:
    repo_path = tmp_path / "billing-service"
    repo_path.mkdir()
    store = _build_source_fixture_store()
    locator = SourceLocator(_sample_config(repo_path))

    with pytest.warns(UserWarning, match="Source file does not exist"):
        source_slice = locator.locate(
            GraphNodeReference(
                node_id="file:billing-service:billing/payment_rules.py",
                node_type="File",
            ),
            store,
        )

    assert source_slice is None


def test_path_escape_is_refused(tmp_path: Path) -> None:
    repo_path = _write_fixture_repo(tmp_path)
    store = _build_source_fixture_store(file_path="../secrets.py")
    locator = SourceLocator(_sample_config(repo_path))

    with pytest.warns(UserWarning, match="outside repository root"):
        source_slice = locator.locate(
            GraphNodeReference(
                node_id="file:billing-service:billing/payment_rules.py",
                node_type="File",
            ),
            store,
        )

    assert source_slice is None


def test_oversized_file_warns_and_returns_none(tmp_path: Path) -> None:
    repo_path = _write_fixture_repo(tmp_path)
    store = _build_source_fixture_store()
    locator = SourceLocator(_sample_config(repo_path), max_bytes=16)

    with pytest.warns(UserWarning, match="exceeds max_bytes"):
        source_slice = locator.locate(
            GraphNodeReference(
                node_id="file:billing-service:billing/payment_rules.py",
                node_type="File",
            ),
            store,
        )

    assert source_slice is None


def _sample_config(repo_path: Path) -> StrataConfig:
    return StrataConfig(
        system=SystemConfig(name="demo-commerce"),
        repositories=(
            RepositoryConfig(
                name="billing-service",
                path=repo_path,
                service="billing",
            ),
        ),
        services=(),
        teams=(),
        capabilities=(),
        incidents=(),
        agents=AgentsConfig(
            debt=DebtAgentConfig(
                enabled=True,
                thresholds=DebtThresholdsConfig(high_risk=0.75, medium_risk=0.5),
                weights=DebtWeightsConfig(),
            )
        ),
        config_path=repo_path.parent / "strata.yml",
        llm=LLMConfig(),
        extractors=ExtractorsConfig(),
    )


def _write_fixture_repo(tmp_path: Path) -> Path:
    repo_path = tmp_path / "billing-service"
    billing_dir = repo_path / "billing"
    billing_dir.mkdir(parents=True)
    (billing_dir / "payment_rules.py").write_text(
        "\n".join(
            [
                "class PaymentRules:",
                "    threshold = 10",
                "",
                "    def apply(self, amount: int) -> int:",
                "        if amount > 10:",
                "            return amount * 2",
                "        return amount",
                "",
                "VALUE = PaymentRules().apply(5)",
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    return repo_path


def _build_source_fixture_store(
    *, file_path: str = "billing/payment_rules.py"
) -> InMemoryGraphStore:
    store = InMemoryGraphStore()
    store.apply_mutations(
        GraphMutationBatch(
            batch_name="source-fixture",
            node_mutations=(
                _node_mutation(
                    "file:billing-service:billing/payment_rules.py",
                    "File",
                    repository_id="repo:billing-service",
                    path=file_path,
                ),
                _node_mutation(
                    "module:billing-service:billing/payment_rules",
                    "Module",
                    repository_id="repo:billing-service",
                    file_id="file:billing-service:billing/payment_rules.py",
                    module_path="billing.payment_rules",
                ),
                _node_mutation(
                    "class:billing-service:billing/payment_rules.py:paymentrules",
                    "Class",
                    repository_id="repo:billing-service",
                    file_id="file:billing-service:billing/payment_rules.py",
                    module_id="module:billing-service:billing/payment_rules",
                    qualified_name="PaymentRules",
                ),
                _node_mutation(
                    "function:billing-service:billing/payment_rules.py:paymentrules.apply",
                    "Function",
                    repository_id="repo:billing-service",
                    file_id="file:billing-service:billing/payment_rules.py",
                    module_id="module:billing-service:billing/payment_rules",
                    qualified_name="PaymentRules.apply",
                ),
            ),
            edge_mutations=(
                _edge_mutation(
                    "CONTAINS",
                    "file:billing-service:billing/payment_rules.py",
                    "File",
                    "module:billing-service:billing/payment_rules",
                    "Module",
                ),
                _edge_mutation(
                    "CONTAINS",
                    "module:billing-service:billing/payment_rules",
                    "Module",
                    "class:billing-service:billing/payment_rules.py:paymentrules",
                    "Class",
                ),
                _edge_mutation(
                    "CONTAINS",
                    "module:billing-service:billing/payment_rules",
                    "Module",
                    "function:billing-service:billing/payment_rules.py:paymentrules.apply",
                    "Function",
                ),
            ),
        )
    )
    return store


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
