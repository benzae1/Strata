"""Indexes linking source files to the tests that exercise them."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import PurePosixPath

from strata.core.languages import is_test_path, name_tokens, subject_tokens
from strata.graph.models import GraphEdge, GraphNode

_EMPTY: frozenset[str] = frozenset()


@dataclass(frozen=True, slots=True)
class RepositoryTests:
    """Tests of one repository, looked up by name, import, or directory."""

    by_name: dict[tuple[str, ...], set[str]] = field(default_factory=lambda: defaultdict(set))
    by_import: dict[str, set[str]] = field(default_factory=lambda: defaultdict(set))
    by_directory: dict[str, set[str]] = field(default_factory=lambda: defaultdict(set))

    def count_for(self, path: str, module_paths: Iterable[str]) -> tuple[int, int]:
        """Return (direct, nearby) test file counts for one source file."""

        pure = PurePosixPath(path)
        direct = set(self.by_name.get(name_tokens(pure.stem), _EMPTY))
        for module_path in module_paths:
            for name in _importable_names(module_path):
                direct |= self.by_import.get(name, _EMPTY)
        same_directory = self.by_directory.get(str(pure.parent), _EMPTY)
        return len(direct), len(same_directory) + len(direct - set(same_directory))


def build_test_index(
    nodes: dict[str, GraphNode],
    outgoing: dict[str, tuple[GraphEdge, ...]],
) -> dict[str, RepositoryTests]:
    """Build one index per repository from the ingested graph."""

    index: dict[str, RepositoryTests] = defaultdict(RepositoryTests)
    for node in nodes.values():
        path = node.properties.get("path", "")
        if node.node_type != "File" or not is_test_path(path):
            continue
        tests = index[node.properties.get("repository_id", "")]
        tests.by_directory[str(PurePosixPath(path).parent)].add(node.node_id)
        tokens = subject_tokens(path)
        for start in range(len(tokens)):
            for end in range(start + 1, len(tokens) + 1):
                tests.by_name[tokens[start:end]].add(node.node_id)
        for contains in outgoing.get(node.node_id, ()):
            for edge in outgoing.get(contains.target_id, ()):
                if edge.edge_type == "IMPORTS":
                    imported = edge.target_id.removeprefix("module-ref:")
                    tests.by_import[imported].add(node.node_id)
    return dict(index)


def _importable_names(module_path: str) -> list[str]:
    # ``src/pkg/mod.py`` is imported as ``pkg.mod``; single names are too ambiguous
    # unless the module really is top level.
    parts = module_path.split(".")
    names = [".".join(parts[start:]) for start in range(len(parts) - 1)]
    return names or [module_path]
