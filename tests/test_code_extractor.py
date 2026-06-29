"""Tests for repository scanning and Python code structure extraction."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

from strata.config import load_config
from strata.extractors import CodeStructureExtractor, ExtractContext
from strata.graph import ConfigEventProjector, InMemoryGraphStore


def _write_repository_fixture(tmp_path: Path) -> Path:
    repo_path = tmp_path / "billing-service"
    package_path = repo_path / "src" / "billing"
    ignored_path = repo_path / "node_modules"
    package_path.mkdir(parents=True)
    ignored_path.mkdir(parents=True)

    (package_path / "__init__.py").write_text(
        "from .service import BillingService\n",
        encoding="utf-8",
    )
    (package_path / "service.py").write_text(
        """
import os
from collections import Counter


class BillingService:
    def charge(self) -> int:
        return helper()


def helper() -> int:
    return 1
""".strip()
        + "\n",
        encoding="utf-8",
    )
    (repo_path / "README.md").write_text("# Billing Service\n", encoding="utf-8")
    (ignored_path / "ignored.js").write_text("console.log('ignore me');\n", encoding="utf-8")
    return repo_path


def _write_config(tmp_path: Path, repo_path: Path) -> Path:
    config_path = tmp_path / "strata.yml"
    config_path.write_text(
        f"""
system:
  name: demo-commerce

repositories:
  - name: billing-service
    path: {repo_path.as_posix()}
    service: billing

services:
  - id: billing
    name: Billing Service
    owns:
      team: payments

teams:
  - id: payments
    name: Payments Team

capabilities:
  - id: payments
    name: Payments
    implemented_by:
      - billing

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
    return config_path


def test_python_fixture_file_discovery_finds_source_files(tmp_path: Path) -> None:
    repo_path = _write_repository_fixture(tmp_path)
    config = load_config(_write_config(tmp_path, repo_path))

    events = CodeStructureExtractor().extract(
        ExtractContext(config=config, observed_at=datetime.now(UTC))
    )
    discovered_paths = {
        event.attributes["path"]
        for event in events
        if event.event_type == "FileDiscovered"
    }

    assert "src/billing/__init__.py" in discovered_paths
    assert "src/billing/service.py" in discovered_paths
    assert "README.md" in discovered_paths


def test_python_import_extraction_uses_ast(tmp_path: Path) -> None:
    repo_path = _write_repository_fixture(tmp_path)
    config = load_config(_write_config(tmp_path, repo_path))

    events = CodeStructureExtractor().extract(
        ExtractContext(config=config, observed_at=datetime.now(UTC))
    )
    imports = {
        event.attributes["imported_module"]
        for event in events
        if event.event_type == "ImportDiscovered"
    }

    assert "os" in imports
    assert "collections" in imports
    assert ".service" in imports


def test_python_function_and_class_extraction_finds_symbols(tmp_path: Path) -> None:
    repo_path = _write_repository_fixture(tmp_path)
    config = load_config(_write_config(tmp_path, repo_path))

    events = CodeStructureExtractor().extract(
        ExtractContext(config=config, observed_at=datetime.now(UTC))
    )
    classes = {
        event.attributes["qualified_name"]
        for event in events
        if event.event_type == "ClassDiscovered"
    }
    functions = {
        event.attributes["qualified_name"]
        for event in events
        if event.event_type == "FunctionDiscovered"
    }

    assert "BillingService" in classes
    assert "BillingService.charge" in functions
    assert "helper" in functions


def test_ignored_directories_are_skipped(tmp_path: Path) -> None:
    repo_path = _write_repository_fixture(tmp_path)
    config = load_config(_write_config(tmp_path, repo_path))

    events = CodeStructureExtractor().extract(
        ExtractContext(config=config, observed_at=datetime.now(UTC))
    )
    discovered_paths = {
        event.attributes["path"]
        for event in events
        if event.event_type == "FileDiscovered"
    }

    assert "node_modules/ignored.js" not in discovered_paths


def test_code_events_project_into_graph(tmp_path: Path) -> None:
    repo_path = _write_repository_fixture(tmp_path)
    config = load_config(_write_config(tmp_path, repo_path))
    events = CodeStructureExtractor().extract(
        ExtractContext(config=config, observed_at=datetime.now(UTC))
    )
    batch = ConfigEventProjector().project(events)
    store = InMemoryGraphStore()

    store.apply_mutations(batch)

    assert store.list_nodes(node_type="File")
    assert store.list_nodes(node_type="Module")
    assert store.list_nodes(node_type="Function")
    assert store.list_nodes(node_type="Class")
    assert store.list_edges(edge_type="IMPORTS")
