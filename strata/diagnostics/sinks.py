"""Diagnostic event sinks."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol, TypeAlias

from strata.diagnostics.models import Diagnostic, RunEvent

DiagnosticEvent: TypeAlias = Diagnostic | RunEvent


class DiagnosticSink(Protocol):
    """Consumer for structured diagnostic and run events."""

    def emit(self, event: DiagnosticEvent) -> None:
        """Receive one diagnostic or run event."""


class NoOpDiagnosticSink:
    """Default sink that intentionally discards all events."""

    __slots__ = ()

    def emit(self, event: DiagnosticEvent) -> None:
        """Discard an event without side effects."""


@dataclass(slots=True)
class CollectingDiagnosticSink:
    """In-memory sink useful for tests and embedded callers."""

    events: list[DiagnosticEvent] = field(default_factory=list)

    def emit(self, event: DiagnosticEvent) -> None:
        """Store an event in emission order."""

        self.events.append(event)


NO_OP_DIAGNOSTIC_SINK: DiagnosticSink = NoOpDiagnosticSink()
