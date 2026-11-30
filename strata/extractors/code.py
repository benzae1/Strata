"""Extract repository files and Python, JavaScript, and TypeScript structure."""

from __future__ import annotations

import ast
import warnings as python_warnings
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import PurePosixPath

from strata.core.events import CanonicalEvent
from strata.core.ids import (
    class_id,
    file_id,
    function_id,
    module_id,
    repo_id,
    script_symbol_id,
    security_signal_id,
)
from strata.core.languages import JS_TS_SUFFIXES, TYPESCRIPT_SUFFIXES
from strata.diagnostics.models import Diagnostic, DiagnosticSeverity
from strata.extractors.base import ExtractContext
from strata.extractors.coverage import read_coverage
from strata.extractors.files import DEFAULT_IGNORED_DIRECTORIES, list_repository_files
from strata.extractors.javascript_analysis import analyze_javascript, resolve_local_import
from strata.extractors.python_analysis import (
    find_security_signals,
    measure_module,
)

__all__ = ["DEFAULT_IGNORED_DIRECTORIES", "CodeStructureExtractor"]

_MAX_TEXT_BYTES = 5 * 1024 * 1024
_BINARY_PROBE_BYTES = 8192


class CodeStructureExtractor:
    """Scan configured repositories and emit basic code structure events."""

    name = "code-structure"
    version = "4"

    def __init__(self) -> None:
        self._warnings: tuple[str, ...] = ()
        self._diagnostics: tuple[Diagnostic, ...] = ()
        self._failed_repository_ids: frozenset[str] = frozenset()

    @property
    def failed_repository_ids(self) -> frozenset[str]:
        """Return repositories that could not be read during the last extraction."""

        return self._failed_repository_ids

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
        failed_repository_ids: set[str] = set()

        for repository in context.config.repositories:
            repository_ref = repo_id(repository.name)
            repo_path = repository.path
            if not repo_path.is_dir():
                failed_repository_ids.add(repository_ref)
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

            coverage: dict[str, float] = {}
            if repository.coverage is not None:
                try:
                    coverage = read_coverage(repository.coverage, repo_path)
                except (OSError, ValueError) as exc:
                    failed_repository_ids.add(repository_ref)
                    message = f"Cannot read coverage report {repository.coverage}: {exc}"
                    warnings.append(message)
                    diagnostics.append(Diagnostic(
                        code="extractor.code.coverage_unreadable",
                        severity=DiagnosticSeverity.WARNING,
                        component=self.name,
                        message=message,
                        context={"repository": repository.name},
                    ))

            repository_files = list_repository_files(repo_path)
            files = set(repository_files)
            for relative_path in repository_files:
                file_path = repo_path / relative_path
                file_ref = file_id(repository.name, relative_path)
                events.append(
                    CanonicalEvent(
                        event_type="FileDiscovered",
                        source_name=self.name,
                        subject_id=file_ref,
                        observed_at=context.observed_at,
                        attributes={
                            "repository_id": repository_ref,
                            "path": relative_path,
                        },
                    )
                )
                try:
                    content = file_path.read_bytes()
                except OSError as exc:
                    failed_repository_ids.add(repository_ref)
                    error = exc.strerror or type(exc).__name__
                    message = f"Skipping unreadable file {file_path}: {error}"
                    warnings.append(message)
                    diagnostics.append(
                        Diagnostic(
                            code="extractor.code.file_unreadable",
                            severity=DiagnosticSeverity.WARNING,
                            component=self.name,
                            message=message,
                            context={
                                "repository": repository.name,
                                "path": relative_path,
                                "error": error,
                            },
                            remediation="Check the file's permissions.",
                        )
                    )
                    continue

                metrics = _file_metrics(content)
                if relative_path in coverage:
                    metrics["coverage_ratio"] = str(coverage[relative_path])
                events.append(
                    CanonicalEvent(
                        event_type="FileMetricsMeasured",
                        source_name=self.name,
                        subject_id=file_ref,
                        observed_at=context.observed_at,
                        attributes={
                            "repository_id": repository_ref,
                            **metrics,
                        },
                    )
                )

                suffix = file_path.suffix
                if suffix != ".py" and suffix not in JS_TS_SUFFIXES:
                    continue

                module_path = (
                    _python_module_path(relative_path) if suffix == ".py" else relative_path
                )
                module_ref = module_id(
                    repository.name, module_path if suffix == ".py" else f"js/{module_path}"
                )
                language = (
                    "Python" if suffix == ".py"
                    else "TypeScript" if suffix in TYPESCRIPT_SUFFIXES
                    else "JavaScript"
                )
                module_attributes = {
                    "repository_id": repository_ref,
                    "file_id": file_ref,
                    "module_path": module_path,
                }
                if suffix != ".py":
                    module_attributes["language"] = language
                events.append(
                    CanonicalEvent(
                        event_type="ModuleDiscovered",
                        source_name=self.name,
                        subject_id=module_ref,
                        observed_at=context.observed_at,
                        attributes=module_attributes,
                    )
                )
                try:
                    if suffix == ".py":
                        structure_events = self._extract_python_events(
                            repository_name=repository.name,
                            repository_id=repository_ref,
                            relative_path=relative_path,
                            file_ref=file_ref,
                            module_ref=module_ref,
                            tree=_parse_python(content),
                            observed_at=context.observed_at,
                        )
                    else:
                        structure_events = self._extract_javascript_events(
                            repository_name=repository.name,
                            repository_id=repository_ref,
                            relative_path=relative_path,
                            file_ref=file_ref,
                            module_ref=module_ref,
                            content=content,
                            repository_files=files,
                            observed_at=context.observed_at,
                        )
                except (SyntaxError, ValueError, RecursionError, MemoryError) as exc:
                    failed_repository_ids.add(repository_ref)
                    error = str(exc) if isinstance(exc, (SyntaxError, UnicodeError)) else (
                        type(exc).__name__
                    )
                    if suffix == ".py" and isinstance(exc, SyntaxError):
                        error = exc.msg
                    message = f"Skipping unparsable {language} file {file_path}: {error}"
                    code_suffix = "python" if suffix == ".py" else "javascript"
                    warnings.append(message)
                    diagnostics.append(
                        Diagnostic(
                            code=f"extractor.code.{code_suffix}_parse_failed",
                            severity=DiagnosticSeverity.WARNING,
                            component=self.name,
                            message=message,
                            context={
                                "repository": repository.name,
                                "path": relative_path,
                                "error": error,
                            },
                            remediation="Fix the syntax or verify the source file's encoding.",
                        )
                    )
                    continue
                events.extend(structure_events)

        self._failed_repository_ids = frozenset(failed_repository_ids)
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

    def _extract_javascript_events(
        self,
        *,
        repository_name: str,
        repository_id: str,
        relative_path: str,
        file_ref: str,
        module_ref: str,
        content: bytes,
        repository_files: set[str],
        observed_at: datetime,
    ) -> list[CanonicalEvent]:
        structure = analyze_javascript(content, PurePosixPath(relative_path).suffix)

        def event(kind: str, subject: str, **attributes: str) -> CanonicalEvent:
            return CanonicalEvent(
                event_type=kind,
                source_name=self.name,
                subject_id=subject,
                observed_at=observed_at,
                attributes={"repository_id": repository_id, **attributes},
            )

        events = [event(
            "FileComplexityMeasured", file_ref,
            max_cyclomatic=str(structure.max_cyclomatic),
            total_cyclomatic=str(structure.total_cyclomatic),
            max_cognitive=str(structure.max_cognitive),
        )]
        for specifier, import_kind in structure.imports:
            target = resolve_local_import(relative_path, specifier, repository_files)
            resolution = (
                {"resolved_module_id": module_id(repository_name, f"js/{target}")}
                if target else {}
            )
            events.append(event(
                "ImportDiscovered", module_ref, imported_module=specifier,
                import_kind=import_kind, **resolution,
            ))
        for symbol in structure.symbols:
            events.append(event(
                symbol.event_type,
                script_symbol_id(
                    repository_name, relative_path, symbol.qualified_name,
                    is_class=symbol.event_type == "ClassDiscovered",
                ),
                file_id=file_ref,
                module_id=module_ref,
                qualified_name=symbol.qualified_name,
                start_line=str(symbol.start_line),
                end_line=str(symbol.end_line),
            ))
        return events

    def _extract_python_events(
        self,
        *,
        repository_name: str,
        repository_id: str,
        relative_path: str,
        file_ref: str,
        module_ref: str,
        tree: ast.Module,
        observed_at: datetime,
    ) -> list[CanonicalEvent]:
        events: list[CanonicalEvent] = [
            CanonicalEvent(
                event_type="FileComplexityMeasured",
                source_name=self.name,
                subject_id=file_ref,
                observed_at=observed_at,
                attributes={"repository_id": repository_id, **_complexity_attributes(tree)},
            )
        ]
        ordinals: Counter[tuple[str, str]] = Counter()
        for signal in find_security_signals(tree):
            key = (signal.rule_id, signal.symbol)
            ordinals[key] += 1
            events.append(
                CanonicalEvent(
                    event_type="SecuritySignalDetected",
                    source_name=self.name,
                    subject_id=security_signal_id(
                        file_ref, "strata", signal.rule_id, signal.symbol, str(ordinals[key])
                    ),
                    observed_at=observed_at,
                    attributes={
                        "repository_id": repository_id,
                        "file_id": file_ref,
                        "tool": "strata",
                        "rule_id": signal.rule_id,
                        "severity": signal.severity,
                        "line": str(signal.line),
                        "message": signal.message,
                        "symbol": signal.symbol,
                    },
                )
            )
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


def _parse_python(content: bytes) -> ast.Module:
    # Parsing bytes lets ast honour PEP 263 encoding declarations.
    with python_warnings.catch_warnings():
        python_warnings.simplefilter("ignore")
        return ast.parse(content)


def _file_metrics(content: bytes) -> dict[str, str]:
    metrics = {"size_bytes": str(len(content))}
    is_binary = b"\0" in content[:_BINARY_PROBE_BYTES]
    if not is_binary and len(content) <= _MAX_TEXT_BYTES:
        metrics["line_count"] = str(len(content.decode("utf-8", "replace").splitlines()))
    return metrics


def _complexity_attributes(tree: ast.Module) -> dict[str, str]:
    measured = measure_module(tree)
    return {
        "max_cyclomatic": str(max(item.cyclomatic for item in measured)),
        "total_cyclomatic": str(sum(item.cyclomatic for item in measured)),
        "max_cognitive": str(max(item.cognitive for item in measured)),
    }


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
