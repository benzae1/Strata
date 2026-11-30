"""Indexes linking source files to the tests that exercise them."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import PurePosixPath

from strata.core.languages import (
    JS_TS_SUFFIXES,
    is_source_path,
    is_test_path,
    name_tokens,
    subject_tokens,
    test_scope,
)
from strata.graph.models import GraphEdge, GraphNode

_EMPTY: frozenset[str] = frozenset()
_FIXTURE_DIRS = {"fixtures", "testdata", "snapshots", "__snapshots__", "__fixtures__", "__mocks__"}
_TestScope = tuple[tuple[str, ...], str]


@dataclass(frozen=True, slots=True)
class RepositoryTests:
    """Tests of one repository, looked up by name, import, or directory."""

    by_name: dict[tuple[_TestScope, tuple[str, ...]], set[str]] = field(
        default_factory=lambda: defaultdict(set)
    )
    by_import: dict[str, set[str]] = field(default_factory=lambda: defaultdict(set))
    by_module: dict[str, set[str]] = field(default_factory=lambda: defaultdict(set))
    by_directory: dict[_TestScope, set[str]] = field(default_factory=lambda: defaultdict(set))

    def count_for(
        self, path: str, module_paths: Iterable[str], module_ids: Iterable[str]
    ) -> tuple[int, int]:
        """Return (direct, nearby) test file counts for one source file."""

        pure = PurePosixPath(path)
        scope = _scope(pure)
        direct = set(self.by_name.get((scope, name_tokens(pure.stem)), _EMPTY))
        for module_path in module_paths:
            for name in _importable_names(module_path):
                direct |= self.by_import.get(name, _EMPTY)
        for module_id in module_ids:
            direct |= self.by_module.get(module_id, _EMPTY)
        nearby = direct | self.by_directory.get(scope, _EMPTY)
        return len(direct), len(nearby)


def build_test_index(
    nodes: dict[str, GraphNode],
    outgoing: dict[str, tuple[GraphEdge, ...]],
) -> dict[str, RepositoryTests]:
    """Build one index per repository from the ingested graph."""

    index: dict[str, RepositoryTests] = defaultdict(RepositoryTests)
    for node in nodes.values():
        path = node.properties.get("path", "")
        if node.node_type != "File" or not is_source_path(path) or not is_test_path(path):
            continue
        pure = PurePosixPath(path)
        if pure.stem in {"__init__", "conftest"} or _FIXTURE_DIRS.intersection(
            part.lower() for part in pure.parts[:-1]
        ):
            continue
        tests = index[node.properties.get("repository_id", "")]
        scope = _scope(pure)
        tests.by_directory[scope].add(node.node_id)
        tokens = subject_tokens(path)
        tests.by_name[(scope, tokens)].add(node.node_id)
        for contains in outgoing.get(node.node_id, ()):
            for edge in outgoing.get(contains.target_id, ()):
                if edge.edge_type == "IMPORTS" and edge.properties.get("import_kind") != "type":
                    target = nodes.get(edge.target_id)
                    if target is not None and target.node_type == "Module":
                        tests.by_module[edge.target_id].add(node.node_id)
                    elif edge.target_id.startswith("module-ref:"):
                        module = nodes.get(contains.target_id)
                        if module is None or "language" not in module.properties:
                            imported = edge.target_id.removeprefix("module-ref:")
                            tests.by_import[imported].add(node.node_id)
    return dict(index)


def _scope(path: PurePosixPath) -> _TestScope:
    suffix = path.suffix.lower()
    return test_scope(path), ".js" if suffix in JS_TS_SUFFIXES else suffix


def _importable_names(module_path: str) -> list[str]:
    # ``src/pkg/mod.py`` is imported as ``pkg.mod``; single names are too ambiguous
    # unless the module really is top level.
    if module_path.startswith("src."):
        return [module_path, module_path.removeprefix("src.")]
    return [module_path] if module_path else []
