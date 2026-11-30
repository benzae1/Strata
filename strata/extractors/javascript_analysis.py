"""Tree-sitter structure and complexity analysis for JavaScript and TypeScript."""

from __future__ import annotations

from dataclasses import dataclass
from functools import cache
from pathlib import PurePosixPath
from posixpath import dirname, join, normpath

from tree_sitter import Language, Node, Parser
from tree_sitter_javascript import language as javascript
from tree_sitter_typescript import language_tsx, language_typescript

from strata.core.languages import JAVASCRIPT_SUFFIXES, TYPESCRIPT_SUFFIXES

_FUNCTIONS = {
    "arrow_function", "function_declaration", "function_expression", "generator_function",
    "generator_function_declaration", "method_definition",
}
_CLASSES = {"class", "class_declaration", "abstract_class_declaration"}
_CONTAINERS = {"object", "internal_module"}
_NAMES = {"identifier", "type_identifier", "property_identifier", "private_property_identifier"}
_BRANCHES = {
    "if_statement", "ternary_expression", "for_statement", "for_in_statement",
    "while_statement", "do_statement", "catch_clause", "switch_case",
}


@dataclass(frozen=True, slots=True)
class JavaScriptSymbol:
    qualified_name: str
    event_type: str
    start_line: int
    end_line: int


@dataclass(frozen=True, slots=True)
class JavaScriptStructure:
    imports: tuple[tuple[str, str], ...]
    symbols: tuple[JavaScriptSymbol, ...]
    max_cyclomatic: int
    total_cyclomatic: int
    max_cognitive: int


@dataclass(slots=True)
class _Complexity:
    cyclomatic: int = 1
    cognitive: int = 0


@cache
def _grammar(suffix: str) -> Language:
    if suffix in JAVASCRIPT_SUFFIXES:
        return Language(javascript())
    return Language(language_tsx() if suffix == ".tsx" else language_typescript())


def analyze_javascript(content: bytes, suffix: str) -> JavaScriptStructure:
    """Read named declarations, literal import dependencies, and control-flow metrics."""
    content.decode("utf-8")
    tree = Parser(_grammar(suffix)).parse(content)
    if tree.root_node.has_error:
        error = tree.root_node
        while not error.is_error and not error.is_missing:
            invalid = next(
                (child for child in error.children if child.has_error or child.is_missing), None
            )
            if invalid is None:
                break
            error = invalid
        raise SyntaxError(f"syntax error at line {error.start_point.row + 1}")

    imports: set[tuple[str, str]] = set()
    symbols: list[JavaScriptSymbol] = []
    scopes = [_Complexity()]
    pending: list[tuple[Node, tuple[str, ...], _Complexity, int]] = [
        (tree.root_node, (), scopes[0], 0)
    ]
    while pending:
        node, parents, complexity, depth = pending.pop()
        kind = node.type
        if kind in _FUNCTIONS:
            complexity = _Complexity()
            scopes.append(complexity)
            depth = 0

        if kind in _FUNCTIONS or kind in _CLASSES or kind in _CONTAINERS:
            name = _declaration_name(node)
            if name:
                parents = (*parents, name)
                if kind not in _CONTAINERS:
                    symbols.append(JavaScriptSymbol(
                        qualified_name=".".join(parents),
                        event_type="ClassDiscovered" if kind in _CLASSES else "FunctionDiscovered",
                        start_line=node.start_point.row + 1,
                        end_line=node.end_point.row + 1,
                    ))
            else:
                row, column = node.start_point
                parents = (*parents, f"<anonymous@{row + 1}:{column + 1}>")

        if imported := _module_specifier(node):
            imports.add(imported)

        if kind in _BRANCHES:
            complexity.cyclomatic += 1
            complexity.cognitive += 1 + depth
            depth += 1
        elif kind == "binary_expression" and (
            operator := node.child_by_field_name("operator")
        ) is not None and operator.type in {"&&", "||", "??"}:
            complexity.cyclomatic += 1
            complexity.cognitive += 1

        pending.extend(
            (child, parents, complexity, depth) for child in reversed(node.named_children)
        )

    return JavaScriptStructure(
        imports=tuple(sorted(imports)),
        symbols=tuple(symbols),
        max_cyclomatic=max(item.cyclomatic for item in scopes),
        total_cyclomatic=sum(item.cyclomatic for item in scopes),
        max_cognitive=max(item.cognitive for item in scopes),
    )


def _declaration_name(node: Node) -> str | None:
    parent = node.parent
    if parent is not None:
        binding_field = {
            "variable_declarator": "name",
            "public_field_definition": "name",
            "field_definition": "property",
            "pair": "key",
        }.get(parent.type)
        if binding_field is not None and parent.child_by_field_name("value") == node:
            binding = parent.child_by_field_name(binding_field)
            if binding is not None and binding.type in _NAMES and binding.text is not None:
                return binding.text.decode("utf-8")
    name = node.child_by_field_name("name")
    if name is not None and name.type in _NAMES and name.text is not None:
        return name.text.decode("utf-8")
    if parent is not None and parent.type == "export_statement":
        if any(child.type == "default" for child in parent.children):
            return "default"
    return None


def _module_specifier(node: Node) -> tuple[str, str] | None:
    kind = node.type
    if kind in {"import_statement", "export_statement", "import_require_clause"}:
        source = node.child_by_field_name("source")
        import_kind = {
            "import_statement": "import", "export_statement": "export",
            "import_require_clause": "require",
        }[kind]
        if any(child.type == "type" for child in node.children):
            import_kind = "type"
    elif kind == "call_expression":
        function = node.child_by_field_name("function")
        args = node.child_by_field_name("arguments")
        if function is None or function.text not in (b"require", b"import") or args is None:
            return None
        source = next((child for child in args.named_children if not child.is_extra), None)
        import_kind = "require" if function.text == b"require" else "dynamic"
    else:
        return None
    if source is None or source.type != "string" or source.text is None:
        return None
    # Only resolve plain string literals. Escaped and computed names need runtime semantics.
    if any(child.type != "string_fragment" for child in source.named_children):
        return None
    specifier = source.text[1:-1].decode("utf-8")
    return (specifier, import_kind) if specifier else None


def resolve_local_import(
    importer: str, specifier: str, repository_files: set[str]
) -> str | None:
    """Resolve unambiguous relative paths from the repository file inventory."""
    if specifier not in {".", ".."} and not specifier.startswith(("./", "../")):
        return None
    path = normpath(join(dirname(importer), specifier))
    if path == ".." or path.startswith("../"):
        return None
    target = PurePosixPath(path)
    suffix = target.suffix
    suffixes = (*TYPESCRIPT_SUFFIXES, *JAVASCRIPT_SUFFIXES)
    if path in repository_files:
        return path if suffix in suffixes else None
    if suffix in JAVASCRIPT_SUFFIXES and PurePosixPath(importer).suffix in TYPESCRIPT_SUFFIXES:
        alternatives = {
            ".js": (".ts", ".tsx"), ".jsx": (".tsx",), ".mjs": (".mts",), ".cjs": (".cts",)
        }[suffix]
        candidates = [target.with_suffix(ext).as_posix() for ext in alternatives]
    else:
        candidates = [f"{path}{ext}" for ext in suffixes if path != "."]
        candidates.extend(join(path, f"index{ext}") for ext in suffixes)
    matches = set(candidates) & repository_files
    return next(iter(matches)) if len(matches) == 1 else None
