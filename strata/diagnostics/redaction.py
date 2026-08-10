"""Redaction helpers for safe diagnostic output."""

from __future__ import annotations

from collections.abc import Mapping

from strata.diagnostics.models import DiagnosticValue

REDACTED_VALUE = "[REDACTED]"

_SENSITIVE_KEYS = frozenset(
    {
        "api_key",
        "authorization",
        "password",
        "prompt",
        "refresh_token",
        "secret",
        "source_content",
        "source_slice",
        "source_text",
    }
)

_SENSITIVE_SUFFIXES = (
    "_api_key",
    "_password",
    "_secret",
    "_token",
    "_prompt",
    "_source_content",
    "_source_slice",
    "_source_text",
)


def is_sensitive_context_key(key: str) -> bool:
    """Return whether a diagnostic context key must be redacted."""

    normalized = key.strip().lower().replace("-", "_")

    return normalized in _SENSITIVE_KEYS or normalized.endswith(
        _SENSITIVE_SUFFIXES
    )


def redact_context(
    context: Mapping[str, DiagnosticValue],
) -> dict[str, DiagnosticValue]:
    """Return context with sensitive values replaced."""

    return {
        key: REDACTED_VALUE if is_sensitive_context_key(key) else value
        for key, value in context.items()
    }
