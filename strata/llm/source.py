"""Read-only source resolution helpers for LLM-assisted agents."""

from __future__ import annotations

import ast
import warnings
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Final

from strata.config.models import StrataConfig
from strata.core._validation import require_non_empty_text
from strata.core.ids import repo_id
from strata.core.references import GraphNodeReference
from strata.extractors.files import DEFAULT_IGNORED_DIRECTORIES
from strata.graph.models import GraphNode
from strata.graph.store import GraphStore

_DEFAULT_MAX_BYTES: Final[int] = 64 * 1024


@dataclass(frozen=True, slots=True)
class SourceSlice:
    """A bounded source-text slice resolved from a graph node."""

    repository_id: str
    file_path: Path
    start_line: int
    end_line: int
    text: str

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "repository_id",
            require_non_empty_text(self.repository_id, field_name="repository_id"),
        )
        if self.start_line <= 0:
            raise ValueError("start_line must be greater than zero.")
        if self.end_line < self.start_line:
            raise ValueError("end_line must be greater than or equal to start_line.")
        if not self.text:
            raise ValueError("text must not be empty.")


class SourceLocator:
    """Resolve graph nodes to bounded source slices within declared repositories."""

    def __init__(self, config: StrataConfig, *, max_bytes: int = _DEFAULT_MAX_BYTES) -> None:
        if max_bytes <= 0:
            raise ValueError("max_bytes must be greater than zero.")
        self._repository_paths = {
            repo_id(repository.name): repository.path.resolve()
            for repository in config.repositories
        }
        self._max_bytes = max_bytes

    def locate(
        self, node: GraphNode | GraphNodeReference, graph_store: GraphStore
    ) -> SourceSlice | None:
        """Resolve a file-backed graph node to a bounded source slice."""

        graph_node = _resolve_graph_node(node, graph_store)
        if graph_node is None:
            return None

        if graph_node.node_type == "File":
            return self._locate_file(graph_node)
        if graph_node.node_type in {"Function", "Class"}:
            return self._locate_symbol(graph_node, graph_store)
        return None

    def _locate_file(self, file_node: GraphNode) -> SourceSlice | None:
        repository_id = file_node.properties.get("repository_id")
        relative_path = file_node.properties.get("path")
        if repository_id is None or relative_path is None:
            warnings.warn(
                f"File node {file_node.node_id} is missing repository_id or path metadata.",
                stacklevel=2,
            )
            return None

        file_path = self._resolve_file_path(repository_id, relative_path)
        if file_path is None:
            return None
        text = self._read_bounded_text(file_path)
        if text is None:
            return None
        line_count = max(1, len(text.splitlines()))
        return SourceSlice(
            repository_id=repository_id,
            file_path=file_path,
            start_line=1,
            end_line=line_count,
            text=text,
        )

    def _locate_symbol(self, symbol_node: GraphNode, graph_store: GraphStore) -> SourceSlice | None:
        file_node = self._resolve_symbol_file(symbol_node, graph_store)
        if file_node is None:
            return None

        file_slice = self._locate_file(file_node)
        if file_slice is None:
            return None

        qualified_name = symbol_node.properties.get("qualified_name")
        if qualified_name is None:
            return file_slice

        if "start_line" in symbol_node.properties:
            try:
                start = int(symbol_node.properties["start_line"])
                end = int(symbol_node.properties["end_line"])
            except (ValueError, KeyError):
                return file_slice
            span = (start, end) if 1 <= start <= end <= file_slice.end_line else None
        else:
            span = _derive_symbol_span(
                file_slice.file_path,
                qualified_name=qualified_name,
                symbol_type=symbol_node.node_type,
            )
        if span is None:
            return file_slice

        start_line, end_line = span
        lines = file_slice.text.splitlines()
        bounded_text = "\n".join(lines[start_line - 1 : end_line])
        if file_slice.text.endswith("\n"):
            bounded_text += "\n"
        return SourceSlice(
            repository_id=file_slice.repository_id,
            file_path=file_slice.file_path,
            start_line=start_line,
            end_line=end_line,
            text=bounded_text,
        )

    def _resolve_symbol_file(
        self, symbol_node: GraphNode, graph_store: GraphStore
    ) -> GraphNode | None:
        file_id_value = symbol_node.properties.get("file_id")
        if file_id_value is not None:
            file_node = graph_store.get_node(file_id_value)
            if file_node is not None and file_node.node_type == "File":
                return file_node

        module_id_value = symbol_node.properties.get("module_id")
        if module_id_value is not None:
            module_node = graph_store.get_node(module_id_value)
            if module_node is not None:
                file_id_from_module = module_node.properties.get("file_id")
                if file_id_from_module is not None:
                    file_node = graph_store.get_node(file_id_from_module)
                    if file_node is not None and file_node.node_type == "File":
                        return file_node

        for edge in graph_store.list_edges(edge_type="CONTAINS"):
            if edge.target_id != symbol_node.node_id:
                continue
            parent_node = graph_store.get_node(edge.source_id)
            if parent_node is None:
                continue
            if parent_node.node_type == "File":
                return parent_node
            if parent_node.node_type == "Module":
                file_id_from_module = parent_node.properties.get("file_id")
                if file_id_from_module is None:
                    continue
                file_node = graph_store.get_node(file_id_from_module)
                if file_node is not None and file_node.node_type == "File":
                    return file_node

        warnings.warn(
            f"Could not resolve backing file for {symbol_node.node_type} "
            f"node {symbol_node.node_id}.",
            stacklevel=2,
        )
        return None

    def _resolve_file_path(self, repository_id: str, relative_path: str) -> Path | None:
        repository_root = self._repository_paths.get(repository_id)
        if repository_root is None:
            warnings.warn(f"Unknown repository_id for source lookup: {repository_id}", stacklevel=2)
            return None

        normalized_relative = PurePosixPath(relative_path)
        if any(part in DEFAULT_IGNORED_DIRECTORIES for part in normalized_relative.parts):
            warnings.warn(
                f"Refusing to read ignored path '{relative_path}' for repository {repository_id}.",
                stacklevel=2,
            )
            return None

        candidate_path = (repository_root / Path(*normalized_relative.parts)).resolve()
        try:
            candidate_path.relative_to(repository_root)
        except ValueError:
            warnings.warn(
                f"Refusing to read path outside repository root: {candidate_path}",
                stacklevel=2,
            )
            return None
        return candidate_path

    def _read_bounded_text(self, file_path: Path) -> str | None:
        if not file_path.is_file():
            warnings.warn(f"Source file does not exist: {file_path}", stacklevel=2)
            return None
        size_bytes = file_path.stat().st_size
        if size_bytes > self._max_bytes:
            warnings.warn(
                f"Source file exceeds max_bytes={self._max_bytes}: {file_path}",
                stacklevel=2,
            )
            return None
        return file_path.read_text(encoding="utf-8", errors="replace")


def _resolve_graph_node(
    node: GraphNode | GraphNodeReference, graph_store: GraphStore
) -> GraphNode | None:
    if isinstance(node, GraphNode):
        return node
    return graph_store.get_node(node.node_id)


def _derive_symbol_span(
    file_path: Path,
    *,
    qualified_name: str,
    symbol_type: str,
) -> tuple[int, int] | None:
    try:
        tree = ast.parse(file_path.read_text(encoding="utf-8", errors="replace"))
    except SyntaxError:
        warnings.warn(
            f"Skipping unparsable Python file for source lookup: {file_path}", stacklevel=2
        )
        return None

    return _SymbolSpanVisitor(symbol_type=symbol_type, qualified_name=qualified_name).find(tree)


class _SymbolSpanVisitor:
    def __init__(self, *, symbol_type: str, qualified_name: str) -> None:
        self._symbol_type = symbol_type
        self._qualified_name = qualified_name

    def find(self, tree: ast.AST) -> tuple[int, int] | None:
        return self._visit(tree, ())

    def _visit(self, node: ast.AST, parents: tuple[str, ...]) -> tuple[int, int] | None:
        for child in ast.iter_child_nodes(node):
            if isinstance(child, ast.ClassDef):
                qualified = ".".join((*parents, child.name))
                if self._symbol_type == "Class" and qualified == self._qualified_name:
                    return (child.lineno, getattr(child, "end_lineno", child.lineno))
                nested = self._visit(child, (*parents, child.name))
                if nested is not None:
                    return nested
                continue
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                qualified = ".".join((*parents, child.name))
                if self._symbol_type == "Function" and qualified == self._qualified_name:
                    return (child.lineno, getattr(child, "end_lineno", child.lineno))
                nested = self._visit(child, parents)
                if nested is not None:
                    return nested
                continue
            nested = self._visit(child, parents)
            if nested is not None:
                return nested
        return None
