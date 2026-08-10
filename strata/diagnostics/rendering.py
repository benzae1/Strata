"""Human-readable and JSON rendering for diagnostic events."""

from __future__ import annotations

import json
from typing import TypeAlias

from strata.diagnostics.models import Diagnostic, DiagnosticValue
from strata.diagnostics.redaction import redact_context
from strata.diagnostics.sinks import DiagnosticEvent

RenderedValue: TypeAlias = (
    DiagnosticValue
    | dict[str, DiagnosticValue]
)


def event_to_dict(event: DiagnosticEvent) -> dict[str, RenderedValue]:
    """Convert a diagnostic event into a safe serializable dictionary."""

    if isinstance(event, Diagnostic):
        payload: dict[str, RenderedValue] = {
            "type": "diagnostic",
            "code": event.code,
            "severity": event.severity.value,
            "component": event.component,
            "message": event.message,
            "context": redact_context(event.context),
        }

        if event.remediation is not None:
            payload["remediation"] = event.remediation

        return payload

    payload = {
        "type": "run_event",
        "run_id": event.run_id,
        "component": event.component,
        "outcome": event.outcome.value,
        "counts": dict(event.counts),
    }

    if event.duration_ms is not None:
        payload["duration_ms"] = event.duration_ms

    if event.source is not None:
        payload["source"] = event.source

    if event.repository is not None:
        payload["repository"] = event.repository

    return payload


def render_json(event: DiagnosticEvent) -> str:
    """Render one event as deterministic JSON."""

    return json.dumps(
        event_to_dict(event),
        sort_keys=True,
        separators=(",", ":"),
    )


def render_human(event: DiagnosticEvent) -> str:
    """Render one event for human-readable CLI output."""

    if isinstance(event, Diagnostic):
        context = redact_context(event.context)
        details = " ".join(
            f"{key}={value}"
            for key, value in sorted(context.items())
        )

        rendered = (
            f"[{event.severity.value}] "
            f"{event.component} "
            f"{event.code}: "
            f"{event.message}"
        )

        if details:
            rendered = f"{rendered} ({details})"

        if event.remediation is not None:
            rendered = (
                f"{rendered} "
                f"Remediation: {event.remediation}"
            )

        return rendered

    rendered = (
        f"[{event.outcome.value}] "
        f"{event.component} "
        f"run_id={event.run_id}"
    )

    if event.duration_ms is not None:
        rendered = f"{rendered} duration_ms={event.duration_ms:.2f}"

    if event.repository is not None:
        rendered = f"{rendered} repository={event.repository}"

    if event.source is not None:
        rendered = f"{rendered} source={event.source}"

    if event.counts:
        counts = " ".join(
            f"{key}={value}"
            for key, value in sorted(event.counts.items())
        )
        rendered = f"{rendered} {counts}"

    return rendered
