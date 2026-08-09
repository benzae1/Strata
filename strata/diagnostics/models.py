"""Structured diagnostic and run-event models for Strata."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from enum import StrEnum
from types import MappingProxyType
from typing import TypeAlias

DiagnosticValue: TypeAlias = str | int | float | bool | None


class DiagnosticSeverity(StrEnum):
    """Severity levels for diagnostic information."""

    INFO = "info"
    WARNING = "warning"
    ERROR = "error"


class RunOutcome(StrEnum):
    """Outcome of an instrumented execution phase."""

    COMPLETED = "completed"
    SKIPPED = "skipped"
    FAILED = "failed"


@dataclass(frozen=True, slots=True)
class Diagnostic:
    """A structured diagnostic emitted by a Strata component."""

    code: str
    severity: DiagnosticSeverity
    component: str
    message: str
    context: Mapping[str, DiagnosticValue] = field(default_factory=dict)
    remediation: str | None = None

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "code",
            _require_non_empty(self.code, field_name="code"),
        )
        object.__setattr__(
            self,
            "component",
            _require_non_empty(self.component, field_name="component"),
        )
        object.__setattr__(
            self,
            "message",
            _require_non_empty(self.message, field_name="message"),
        )

        if self.remediation is not None:
            object.__setattr__(
                self,
                "remediation",
                _require_non_empty(
                    self.remediation,
                    field_name="remediation",
                ),
            )

        normalized_context = {
            _require_non_empty(key, field_name="context key"): value
            for key, value in self.context.items()
        }
        object.__setattr__(
            self,
            "context",
            MappingProxyType(normalized_context),
        )


@dataclass(frozen=True, slots=True)
class RunEvent:
    """Timing and count information for one execution phase."""

    run_id: str
    component: str
    outcome: RunOutcome
    duration_ms: float | None = None
    counts: Mapping[str, int] = field(default_factory=dict)
    source: str | None = None
    repository: str | None = None

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "run_id",
            _require_non_empty(self.run_id, field_name="run_id"),
        )
        object.__setattr__(
            self,
            "component",
            _require_non_empty(self.component, field_name="component"),
        )

        if self.duration_ms is not None and self.duration_ms < 0:
            raise ValueError(
                "duration_ms must be greater than or equal to zero"
            )

        if self.source is not None:
            object.__setattr__(
                self,
                "source",
                _require_non_empty(self.source, field_name="source"),
            )

        if self.repository is not None:
            object.__setattr__(
                self,
                "repository",
                _require_non_empty(
                    self.repository,
                    field_name="repository",
                ),
            )

        normalized_counts: dict[str, int] = {}

        for key, value in self.counts.items():
            normalized_key = _require_non_empty(
                key,
                field_name="count key",
            )

            if value < 0:
                raise ValueError(
                    f"count {normalized_key!r} must be "
                    "greater than or equal to zero"
                )

            normalized_counts[normalized_key] = value

        object.__setattr__(
            self,
            "counts",
            MappingProxyType(normalized_counts),
        )


def _require_non_empty(value: str, *, field_name: str) -> str:
    normalized = value.strip()

    if not normalized:
        raise ValueError(f"{field_name} must be a non-empty string")

    return normalized
