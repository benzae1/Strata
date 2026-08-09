"""Extractor for repository file discovery and Python code structure."""

from __future__ import annotations

import ast
import os
from collections import defaultdict
from datetime import datetime
from pathlib import Path, PurePosixPath

from strata.core.events import CanonicalEvent
from strata.core.ids import class_id, file_id, function_id, module_id, repo_id
from strata.diagnostics.models import Diagnostic, DiagnosticSeverity
from strata.extractors.base import ExtractContext

DEFAULT_IGNORED_DIRECTORIES = {
    ".git",
    "node_modules",
    "dist",
    "build",
    "target",
    "vendor",
    ".venv",
    "venv",
    "__pycache__",
    "coverage",
}


class CodeStructureExtractor:
    """Scan configured repositories and emit basic code structure events."""

    name = "code-structure"

    def __init__(self) -> None:
        self._warnings: tuple[str, ...] = ()
        self._diagnostics: tuple[Diagnostic, ...] = ()

    @property
    def warnings(self) -> tuple[str, ...]:
        """Return non-fatal warnings collected during the last extraction."""

        return self._warnings

    @property
    def diagnostics(self) -> tuple[Diagnostic, ...]:
        """Return structured diagnostics collected during the last extraction."""

        return self._diagnostics

    def extract(self, context: ExtractContext) -> list[CanonicalEvent]:
        warnings: list[str] = []
        diagnostics: list[Diagnostic] = []
        events: list[CanonicalEvent] = []

        for repository in context.config.repositories:
            repository_ref = repo_id(repository.name)
            repo_path = repository.path
            if not repo_path.is_dir():
                message = f"Repository path does not exist for code scan: {repo_path}"
                warnings.append(message)
                diagnostics.append(
                    Diagnostic(
                        code="extractor.code.repository_missing",
                        severity=DiagnosticSeverity.WARNING,
                        component=self.name,
                        message=message,
                        context={
                            "repository": repository.name,
                            "path": str(repo_path),
                        },
                        remediation=(
                            "Verify the configured repository path exists and is accessible."
                        ),
                    )
                )
                continue

            for file_path in self._iter_repository_files(repo_path):
                relative_path = file_path.relative_to(repo_path).as_posix()
                file_ref = file_id(repository.name, relative_path)
                metrics = self._read_file_metrics(file_path)
                events.extend(
                    [
                        CanonicalEvent(
                            event_type="FileDiscovered",
                            source_name=self.name,
                            subject_id=file_ref,
                            observed_at=context.observed_at,
                            attributes={
                                "repository_id": repository_ref,
                                "path": relative_path,
                            },
                        ),
                        CanonicalEvent(
                            event_type="FileMetricsMeasured",
                            source_name=self.name,
                            subject_id=file_ref,
                            observed_at=context.observed_at,
                            attributes={
                                "repository_id": repository_ref,
                                "line_count": str(metrics["line_count"]),
                                "size_bytes": str(metrics["size_bytes"]),
                            },
                        ),
                    ]
                )

                if file_path.suffix != ".py":
                    continue

                module_ref = module_id(
                    repository.name, _python_module_path(relative_path))
                events.append(
                    CanonicalEvent(
                        event_type="ModuleDiscovered",
                        source_name=self.name,
                        subject_id=module_ref,
                        observed_at=context.observed_at,
                        attributes={
                            "repository_id": repository_ref,
                            "file_id": file_ref,
                            "module_path": _python_module_path(relative_path),
                        },
                    )
                )
                try:
                    tree = ast.parse(file_path.read_text(encoding="utf-8"))
                except SyntaxError as exc:
                    message = (
                        f"Skipping unparsable Python file {file_path}: {exc.msg}"
                    )
                    warnings.append(message)
                    diagnostics.append(
                        Diagnostic(
                            code="extractor.code.python_parse_failed",
                            severity=DiagnosticSeverity.WARNING,
                            component=self.name,
                            message=message,
                            context={
                                "repository": repository.name,
                                "path": relative_path,
                                "error": exc.msg,
                            },
                            remediation=(
                                "Fix the Python syntax error or exclude the file from extraction."
                            ),
                        )
                    )
                    continue

                events.extend(
                    self._extract_python_events(
                        repository_name=repository.name,
                        repository_id=repository_ref,
                        relative_path=relative_path,
                        file_ref=file_ref,
                        module_ref=module_ref,
                        tree=tree,
                        observed_at=context.observed_at,
                    )
                )

        self._warnings = tuple(warnings)
        self._diagnostics = tuple(diagnostics)
        return sorted(
            events,
            key=lambda event: (
                event.event_type,
                event.subject_id,
                tuple(sorted(event.attributes.items())),
            ),
        )

    def _iter_repository_files(self, repo_path: Path) -> list[Path]:
        files: list[Path] = []
        for root, dirs, filenames in os.walk(repo_path):
            dirs[:] = sorted(
                directory
                for directory in dirs
                if directory not in DEFAULT_IGNORED_DIRECTORIES
            )
            for filename in sorted(filenames):
                files.append(Path(root) / filename)
        return files

    def _read_file_metrics(self, file_path: Path) -> dict[str, int]:
        content = file_path.read_text(encoding="utf-8", errors="replace")
        return {
            "line_count": len(content.splitlines()),
            "size_bytes": file_path.stat().st_size,
        }

    def _extract_python_events(
        self,
        *,
        repository_name: str,
        repository_id: str,
        relative_path: str,
        file_ref: str,
        module_ref: str,
        tree: ast.AST,
        observed_at: datetime,
    ) -> list[CanonicalEvent]:
        events: list[CanonicalEvent] = []
        symbols = _collect_symbol_index(tree)

        for import_event in _extract_import_events(
            tree=tree,
            repository_id=repository_id,
            module_id_value=module_ref,
            observed_at=observed_at,
            source_name=self.name,
        ):
            events.append(import_event)

        for class_name, function_name in _extract_symbol_names(tree):
            if class_name is not None:
                class_ref = class_id(
                    repository_name, relative_path, class_name)
                events.append(
                    CanonicalEvent(
                        event_type="ClassDiscovered",
                        source_name=self.name,
                        subject_id=class_ref,
                        observed_at=observed_at,
                        attributes={
                            "repository_id": repository_id,
                            "file_id": file_ref,
                            "module_id": module_ref,
                            "qualified_name": class_name,
                        },
                    )
                )
            if function_name is not None:
                function_ref = function_id(
                    repository_name, relative_path, function_name)
                events.append(
                    CanonicalEvent(
                        event_type="FunctionDiscovered",
                        source_name=self.name,
                        subject_id=function_ref,
                        observed_at=observed_at,
                        attributes={
                            "repository_id": repository_id,
                            "file_id": file_ref,
                            "module_id": module_ref,
                            "qualified_name": function_name,
                        },
                    )
                )

        for caller_name, callee_name in _extract_function_calls(tree, symbols):
            caller_ref = function_id(
                repository_name, relative_path, caller_name)
            callee_ref = function_id(
                repository_name, relative_path, callee_name)
            events.append(
                CanonicalEvent(
                    event_type="FunctionCallDiscovered",
                    source_name=self.name,
                    subject_id=caller_ref,
                    observed_at=observed_at,
                    attributes={
                        "repository_id": repository_id,
                        "file_id": file_ref,
                        "module_id": module_ref,
                        "callee_function_id": callee_ref,
                    },
                )
            )

        for child_name, base_name in _extract_class_inheritances(tree, symbols):
            child_ref = class_id(repository_name, relative_path, child_name)
            base_ref = class_id(repository_name, relative_path, base_name)
            events.append(
                CanonicalEvent(
                    event_type="ClassInheritanceDiscovered",
                    source_name=self.name,
                    subject_id=child_ref,
                    observed_at=observed_at,
                    attributes={
                        "repository_id": repository_id,
                        "file_id": file_ref,
                        "module_id": module_ref,
                        "base_class_id": base_ref,
                    },
                )
            )

        return events


def _python_module_path(relative_path: str) -> str:
    path = PurePosixPath(relative_path)
    module_path = path.with_suffix("")
    if module_path.name == "__init__":
        module_path = module_path.parent
    normalized = module_path.as_posix().replace("/", ".").strip(".")
    return normalized or path.parent.as_posix().replace("/", ".").strip(".")


def _extract_import_events(
    *,
    tree: ast.AST,
    repository_id: str,
    module_id_value: str,
    observed_at: datetime,
    source_name: str,
) -> list[CanonicalEvent]:
    events: list[CanonicalEvent] = []
    seen: set[str] = set()

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                imported = alias.name
                if imported in seen:
                    continue
                seen.add(imported)
                events.append(
                    CanonicalEvent(
                        event_type="ImportDiscovered",
                        source_name=source_name,
                        subject_id=module_id_value,
                        observed_at=observed_at,
                        attributes={
                            "repository_id": repository_id,
                            "imported_module": imported,
                            "import_kind": "import",
                        },
                    )
                )
        if isinstance(node, ast.ImportFrom):
            module_name = "." * node.level + (node.module or "")
            if module_name in seen:
                continue
            seen.add(module_name)
            events.append(
                CanonicalEvent(
                    event_type="ImportDiscovered",
                    source_name=source_name,
                    subject_id=module_id_value,
                    observed_at=observed_at,
                    attributes={
                        "repository_id": repository_id,
                        "imported_module": module_name,
                        "import_kind": "from",
                    },
                )
            )

    return events


def _extract_symbol_names(tree: ast.AST) -> list[tuple[str | None, str | None]]:
    symbols: list[tuple[str | None, str | None]] = []

    def visit(node: ast.AST, parents: tuple[str, ...]) -> None:
        for child in ast.iter_child_nodes(node):
            if isinstance(child, ast.ClassDef):
                qualified_class = ".".join((*parents, child.name))
                symbols.append((qualified_class, None))
                visit(child, (*parents, child.name))
                continue
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                qualified_function = ".".join((*parents, child.name))
                symbols.append((None, qualified_function))
                visit(child, parents)
                continue
            visit(child, parents)

    visit(tree, ())
    return symbols


class _SymbolIndex:
    def __init__(self) -> None:
        self.function_names: set[str] = set()
        self.class_names: set[str] = set()
        self.functions_by_simple_name: dict[str, set[str]] = defaultdict(set)
        self.classes_by_simple_name: dict[str, set[str]] = defaultdict(set)
        self.methods_by_class_name: dict[str, set[str]] = defaultdict(set)

    def add_class(self, qualified_name: str) -> None:
        self.class_names.add(qualified_name)
        self.classes_by_simple_name[_simple_name(
            qualified_name)].add(qualified_name)

    def add_function(self, qualified_name: str, *, class_name: str | None) -> None:
        self.function_names.add(qualified_name)
        self.functions_by_simple_name[_simple_name(
            qualified_name)].add(qualified_name)
        if class_name is not None:
            self.methods_by_class_name[class_name].add(
                _simple_name(qualified_name))


def _collect_symbol_index(tree: ast.AST) -> _SymbolIndex:
    index = _SymbolIndex()

    def visit(node: ast.AST, parents: tuple[str, ...]) -> None:
        for child in ast.iter_child_nodes(node):
            if isinstance(child, ast.ClassDef):
                qualified_class = ".".join((*parents, child.name))
                index.add_class(qualified_class)
                visit(child, (*parents, child.name))
                continue
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                qualified_function = ".".join((*parents, child.name))
                parent_class = ".".join(parents) if parents else None
                index.add_function(qualified_function, class_name=parent_class)
                visit(child, parents)
                continue
            visit(child, parents)

    visit(tree, ())
    return index


def _extract_function_calls(
    tree: ast.AST,
    symbols: _SymbolIndex,
) -> tuple[tuple[str, str], ...]:
    relationships: set[tuple[str, str]] = set()

    def visit(
        node: ast.AST,
        *,
        class_stack: tuple[str, ...],
        current_function_name: str | None,
    ) -> None:
        for child in ast.iter_child_nodes(node):
            if isinstance(child, ast.ClassDef):
                visit(
                    child,
                    class_stack=(*class_stack, child.name),
                    current_function_name=current_function_name,
                )
                continue
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                function_name = ".".join((*class_stack, child.name))
                visit(
                    child,
                    class_stack=class_stack,
                    current_function_name=function_name,
                )
                continue
            if isinstance(child, ast.Call) and current_function_name is not None:
                callee_name = _resolve_called_function_name(
                    child.func,
                    current_class_name=".".join(class_stack) or None,
                    symbols=symbols,
                )
                if callee_name is not None:
                    relationships.add((current_function_name, callee_name))
            visit(child, class_stack=class_stack,
                  current_function_name=current_function_name)

    visit(tree, class_stack=(), current_function_name=None)
    return tuple(sorted(relationships))


def _extract_class_inheritances(
    tree: ast.AST,
    symbols: _SymbolIndex,
) -> tuple[tuple[str, str], ...]:
    relationships: set[tuple[str, str]] = set()

    def visit(node: ast.AST, parents: tuple[str, ...]) -> None:
        for child in ast.iter_child_nodes(node):
            if isinstance(child, ast.ClassDef):
                child_name = ".".join((*parents, child.name))
                for base in child.bases:
                    base_name = _resolve_class_name(base, symbols)
                    if base_name is not None:
                        relationships.add((child_name, base_name))
                visit(child, (*parents, child.name))
                continue
            visit(child, parents)

    visit(tree, ())
    return tuple(sorted(relationships))


def _resolve_called_function_name(
    node: ast.AST,
    *,
    current_class_name: str | None,
    symbols: _SymbolIndex,
) -> str | None:
    if isinstance(node, ast.Name):
        return _resolve_unique_name(symbols.functions_by_simple_name, node.id)

    if not isinstance(node, ast.Attribute):
        return None

    if isinstance(node.value, ast.Name) and node.value.id in {"self", "cls"}:
        if current_class_name is None:
            return None
        if node.attr not in symbols.methods_by_class_name.get(current_class_name, set()):
            return None
        candidate = f"{current_class_name}.{node.attr}"
        return candidate if candidate in symbols.function_names else None

    if isinstance(node.value, ast.Name):
        class_name = _resolve_unique_name(
            symbols.classes_by_simple_name, node.value.id)
        if class_name is None:
            return None
        candidate = f"{class_name}.{node.attr}"
        return candidate if candidate in symbols.function_names else None

    return None


def _resolve_class_name(node: ast.AST, symbols: _SymbolIndex) -> str | None:
    if isinstance(node, ast.Name):
        return _resolve_unique_name(symbols.classes_by_simple_name, node.id)

    if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name):
        parent_name = _resolve_unique_name(
            symbols.classes_by_simple_name, node.value.id)
        if parent_name is None:
            return None
        candidate = f"{parent_name}.{node.attr}"
        return candidate if candidate in symbols.class_names else None

    return None


def _resolve_unique_name(index: dict[str, set[str]], name: str) -> str | None:
    matches = sorted(index.get(name, ()))
    if len(matches) != 1:
        return None
    return matches[0]


def _simple_name(qualified_name: str) -> str:
    return qualified_name.rsplit(".", maxsplit=1)[-1]
