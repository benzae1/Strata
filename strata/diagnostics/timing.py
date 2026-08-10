"""Timing helpers for structured run telemetry."""

from __future__ import annotations

from collections.abc import Callable
from time import perf_counter
from types import TracebackType

from strata.diagnostics.models import RunEvent, RunOutcome
from strata.diagnostics.sinks import (
    NO_OP_DIAGNOSTIC_SINK,
    DiagnosticSink,
)


class RunEventTimer:
    """Measure one execution phase and emit a structured run event."""

    def __init__(
        self,
        *,
        run_id: str,
        component: str,
        sink: DiagnosticSink = NO_OP_DIAGNOSTIC_SINK,
        source: str | None = None,
        repository: str | None = None,
        clock: Callable[[], float] | None = None,
    ) -> None:
        self._run_id = run_id
        self._component = component
        self._sink = sink
        self._source = source
        self._repository = repository
        self._clock = clock or perf_counter
        self._started_at: float | None = None
        self._counts: dict[str, int] = {}
        self._outcome = RunOutcome.COMPLETED

    def __enter__(self) -> RunEventTimer:
        self._started_at = self._clock()
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_value: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        del exc_value, traceback

        if self._started_at is None:
            raise RuntimeError("RunEventTimer was not started")

        finished_at = self._clock()
        duration_ms = (finished_at - self._started_at) * 1000

        outcome = (
            RunOutcome.FAILED
            if exc_type is not None
            else self._outcome
        )

        self._sink.emit(
            RunEvent(
                run_id=self._run_id,
                component=self._component,
                outcome=outcome,
                duration_ms=duration_ms,
                counts=self._counts,
                source=self._source,
                repository=self._repository,
            )
        )

    def increment(self, name: str, amount: int = 1) -> None:
        """Increase a non-negative event counter."""

        if amount < 0:
            raise ValueError(
                "counter increment must be greater than or equal to zero"
            )

        self._counts[name] = self._counts.get(name, 0) + amount

    def mark_skipped(self) -> None:
        """Mark a successfully exited phase as skipped."""

        self._outcome = RunOutcome.SKIPPED
