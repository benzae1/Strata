"""Extractor for repository file discovery and Python code structure."""

from __future__ import annotations

import ast
import os
from datetime import datetime
from pathlib import Path, PurePosixPath

from strata.core.events import CanonicalEvent
from strata.core.ids import class_id, file_id, function_id, module_id, repo_id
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

    @property
    def warnings(self) -> tuple[str, ...]:
        """Return non-fatal warnings collected during the last extraction."""

        return self._warnings

    def extract(self, context: ExtractContext) -> list[CanonicalEvent]:
        warnings: list[str] = []
        events: list[CanonicalEvent] = []

        for repository in context.config.repositories:
            repository_ref = repo_id(repository.name)
            repo_path = repository.path
            if not repo_path.is_dir():
                warnings.append(f"Repository path does not exist for code scan: {repo_path}")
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

                module_ref = module_id(repository.name, _python_module_path(relative_path))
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
                    warnings.append(f"Skipping unparsable Python file {file_path}: {exc.msg}")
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
                class_ref = class_id(repository_name, relative_path, class_name)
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
                function_ref = function_id(repository_name, relative_path, function_name)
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
