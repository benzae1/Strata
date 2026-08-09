"""Structured diagnostics and telemetry contracts for Strata."""

from strata.diagnostics.models import (
    Diagnostic,
    DiagnosticSeverity,
    DiagnosticValue,
    RunEvent,
    RunOutcome,
)
from strata.diagnostics.readiness import (
    ReadinessCheck,
    ReadinessReport,
    ReadinessStatus,
    check_readiness,
)
from strata.diagnostics.redaction import (
    REDACTED_VALUE,
    is_sensitive_context_key,
    redact_context,
)
from strata.diagnostics.rendering import (
    event_to_dict,
    render_human,
    render_json,
)
from strata.diagnostics.sinks import (
    NO_OP_DIAGNOSTIC_SINK,
    CollectingDiagnosticSink,
    DiagnosticEvent,
    DiagnosticSink,
    NoOpDiagnosticSink,
)
from strata.diagnostics.timing import RunEventTimer

__all__ = [
    "CollectingDiagnosticSink",
    "Diagnostic",
    "DiagnosticEvent",
    "DiagnosticSeverity",
    "DiagnosticSink",
    "DiagnosticValue",
    "NO_OP_DIAGNOSTIC_SINK",
    "NoOpDiagnosticSink",
    "REDACTED_VALUE",
    "ReadinessCheck",
    "ReadinessReport",
    "ReadinessStatus",
    "RunEvent",
    "RunEventTimer",
    "RunOutcome",
    "check_readiness",
    "event_to_dict",
    "is_sensitive_context_key",
    "redact_context",
    "render_human",
    "render_json",
]
