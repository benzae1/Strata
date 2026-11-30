"""Path-based classification of source and test files."""

from __future__ import annotations

import re
from pathlib import PurePosixPath

JAVASCRIPT_SUFFIXES = (".js", ".jsx", ".mjs", ".cjs")
TYPESCRIPT_SUFFIXES = (".ts", ".tsx", ".mts", ".cts")
JS_TS_SUFFIXES = JAVASCRIPT_SUFFIXES + TYPESCRIPT_SUFFIXES

SOURCE_SUFFIXES = frozenset(
    {
        ".c", ".cc", ".cpp", ".cs", ".go", ".h", ".hpp", ".java", ".kt",
        ".kts", ".m", ".mm", ".php", ".pl", ".ps1", ".py", ".pyi", ".rb", ".rs",
        ".scala", ".sh", ".sql", ".swift", ".vue", *JS_TS_SUFFIXES,
    }
)  # fmt: skip

_TEST_DIRECTORIES = frozenset({"test", "tests", "__tests__", "spec", "specs"})
_TEST_TOKENS = frozenset({"test", "tests", "spec"})
_CAMEL_BOUNDARY = re.compile(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])")
_NON_ALNUM = re.compile(r"[^A-Za-z0-9]+")


def name_tokens(value: str) -> tuple[str, ...]:
    """Split an identifier, path, or name into lowercase word tokens."""

    spaced = _CAMEL_BOUNDARY.sub(" ", value)
    return tuple(token.lower() for token in _NON_ALNUM.split(spaced) if token)


def is_source_path(path: str) -> bool:
    """Return whether a path looks like program source rather than data or docs."""

    return PurePosixPath(path).suffix.lower() in SOURCE_SUFFIXES


def is_test_path(path: str) -> bool:
    """Return whether a path looks like test code in a common convention."""

    pure = PurePosixPath(path)
    if any(part.lower() in _TEST_DIRECTORIES for part in pure.parts[:-1]):
        return True
    if not is_source_path(path):
        return False
    tokens = name_tokens(pure.stem)
    return len(tokens) > 1 and (tokens[0] in _TEST_TOKENS or tokens[-1] in _TEST_TOKENS)


def subject_tokens(test_path: str) -> tuple[str, ...]:
    """Return a test file's name tokens without its test marker."""

    tokens = name_tokens(PurePosixPath(test_path).stem)
    if tokens and tokens[0] in _TEST_TOKENS:
        tokens = tokens[1:]
    if tokens and tokens[-1] in _TEST_TOKENS:
        tokens = tokens[:-1]
    return tokens


def test_scope(path: PurePosixPath) -> tuple[str, ...]:
    """Match mirrored test directories to the corresponding source directory."""
    parts = path.parent.parts
    if parts and parts[0] == "src":
        parts = parts[1:]
    return tuple(part for part in parts if part.lower() not in _TEST_DIRECTORIES)
