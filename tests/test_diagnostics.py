"""Tests for structured diagnostics and telemetry contracts."""

from __future__ import annotations

import json

import pytest

from strata.diagnostics import (
    NO_OP_DIAGNOSTIC_SINK,
    REDACTED_VALUE,
    CollectingDiagnosticSink,
    Diagnostic,
    DiagnosticSeverity,
    RunEvent,
    RunEventTimer,
    RunOutcome,
    redact_context,
    render_human,
    render_json,
)


def test_diagnostic_preserves_structured_information() -> None:
    diagnostic = Diagnostic(
        code="extractor.repository_missing",
        severity=DiagnosticSeverity.WARNING,
        component="git_extractor",
        message="Repository path does not exist.",
        context={
            "repository": "billing-service",
            "attempt": 1,
        },
        remediation="Check the configured repository path.",
    )

    assert diagnostic.code == "extractor.repository_missing"
    assert diagnostic.severity is DiagnosticSeverity.WARNING
    assert diagnostic.component == "git_extractor"
    assert diagnostic.message == "Repository path does not exist."
    assert dict(diagnostic.context) == {
        "repository": "billing-service",
        "attempt": 1,
    }
    assert (
        diagnostic.remediation
        == "Check the configured repository path."
    )


def test_diagnostic_rejects_empty_required_fields() -> None:
    with pytest.raises(ValueError, match="code must be a non-empty string"):
        Diagnostic(
            code=" ",
            severity=DiagnosticSeverity.WARNING,
            component="git_extractor",
            message="Repository path does not exist.",
        )


def test_run_event_records_timing_and_counts() -> None:
    event = RunEvent(
        run_id="run-123",
        component="code_extractor",
        outcome=RunOutcome.COMPLETED,
        duration_ms=42.5,
        counts={
            "scanned": 10,
            "changed": 2,
            "skipped": 8,
        },
        repository="billing-service",
    )

    assert event.run_id == "run-123"
    assert event.outcome is RunOutcome.COMPLETED
    assert event.duration_ms == 42.5
    assert dict(event.counts) == {
        "scanned": 10,
        "changed": 2,
        "skipped": 8,
    }


def test_run_event_rejects_negative_counts() -> None:
    with pytest.raises(
        ValueError,
        match="must be greater than or equal to zero",
    ):
        RunEvent(
            run_id="run-123",
            component="code_extractor",
            outcome=RunOutcome.COMPLETED,
            counts={"scanned": -1},
        )


def test_collecting_sink_keeps_events_in_order() -> None:
    sink = CollectingDiagnosticSink()

    diagnostic = Diagnostic(
        code="extractor.repository_missing",
        severity=DiagnosticSeverity.WARNING,
        component="git_extractor",
        message="Repository path does not exist.",
    )

    event = RunEvent(
        run_id="run-123",
        component="git_extractor",
        outcome=RunOutcome.COMPLETED,
    )

    sink.emit(diagnostic)
    sink.emit(event)

    assert sink.events == [diagnostic, event]


def test_no_op_sink_accepts_events() -> None:
    diagnostic = Diagnostic(
        code="extractor.repository_missing",
        severity=DiagnosticSeverity.WARNING,
        component="git_extractor",
        message="Repository path does not exist.",
    )

    NO_OP_DIAGNOSTIC_SINK.emit(diagnostic)


def test_redaction_removes_sensitive_context_values() -> None:
    context = {
        "repository": "billing-service",
        "api_key": "super-secret-value",
        "openai_access_token": "token-value",
        "prompt": "private prompt text",
        "token_count": 42,
    }

    redacted = redact_context(context)

    assert redacted["repository"] == "billing-service"
    assert redacted["api_key"] == REDACTED_VALUE
    assert redacted["openai_access_token"] == REDACTED_VALUE
    assert redacted["prompt"] == REDACTED_VALUE
    assert redacted["token_count"] == 42


def test_json_renderer_redacts_sensitive_context() -> None:
    diagnostic = Diagnostic(
        code="llm.request_failed",
        severity=DiagnosticSeverity.ERROR,
        component="security_agent",
        message="LLM verification failed.",
        context={
            "api_key": "must-not-appear",
            "repository": "billing-service",
        },
    )

    rendered = render_json(diagnostic)
    payload = json.loads(rendered)

    assert "must-not-appear" not in rendered
    assert payload["context"]["api_key"] == REDACTED_VALUE
    assert payload["context"]["repository"] == "billing-service"


def test_human_renderer_redacts_sensitive_context() -> None:
    diagnostic = Diagnostic(
        code="llm.request_failed",
        severity=DiagnosticSeverity.WARNING,
        component="security_agent",
        message="LLM verification failed.",
        context={
            "source_content": "private source code",
            "repository": "billing-service",
        },
        remediation="Run deterministic analysis instead.",
    )

    rendered = render_human(diagnostic)

    assert "private source code" not in rendered
    assert REDACTED_VALUE in rendered
    assert "billing-service" in rendered
    assert "Run deterministic analysis instead." in rendered


def test_run_event_timer_emits_duration_and_counts() -> None:
    sink = CollectingDiagnosticSink()
    ticks = iter((10.0, 10.125))

    with RunEventTimer(
        run_id="run-123",
        component="code_extractor",
        sink=sink,
        repository="billing-service",
        clock=lambda: next(ticks),
    ) as timer:
        timer.increment("scanned", 10)
        timer.increment("changed", 2)

    assert len(sink.events) == 1

    event = sink.events[0]

    assert isinstance(event, RunEvent)
    assert event.run_id == "run-123"
    assert event.outcome is RunOutcome.COMPLETED
    assert event.duration_ms == 125.0
    assert dict(event.counts) == {
        "scanned": 10,
        "changed": 2,
    }


def test_run_event_timer_marks_exception_as_failed() -> None:
    sink = CollectingDiagnosticSink()
    ticks = iter((20.0, 20.05))

    with pytest.raises(RuntimeError, match="boom"):
        with RunEventTimer(
            run_id="run-456",
            component="git_extractor",
            sink=sink,
            clock=lambda: next(ticks),
        ):
            raise RuntimeError("boom")

    assert len(sink.events) == 1

    event = sink.events[0]

    assert isinstance(event, RunEvent)
    assert event.outcome is RunOutcome.FAILED


def test_run_event_timer_can_mark_phase_skipped() -> None:
    sink = CollectingDiagnosticSink()
    ticks = iter((30.0, 30.01))

    with RunEventTimer(
        run_id="run-789",
        component="incident_extractor",
        sink=sink,
        clock=lambda: next(ticks),
    ) as timer:
        timer.mark_skipped()

    event = sink.events[0]

    assert isinstance(event, RunEvent)
    assert event.outcome is RunOutcome.SKIPPED
