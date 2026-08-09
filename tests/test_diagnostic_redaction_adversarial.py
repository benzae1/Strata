"""Adversarial tests for safe diagnostic redaction."""

from __future__ import annotations

from strata.diagnostics import (
    REDACTED_VALUE,
    Diagnostic,
    DiagnosticSeverity,
    is_sensitive_context_key,
    redact_context,
    render_human,
    render_json,
)


def test_sensitive_key_variants_are_detected() -> None:
    sensitive_keys = (
        "api_key",
        "openai_api_key",
        "password",
        "database_password",
        "secret",
        "client_secret",
        "access_token",
        "openai_access_token",
        "refresh_token",
        "session_token",
        "prompt",
        "system_prompt",
        "user_prompt",
        "verification_prompt",
        "source_content",
        "llm_source_content",
        "source_slice",
        "verification_source_slice",
        "source_text",
        "raw_source_text",
        "Authorization",
        "system-prompt",
    )

    for key in sensitive_keys:
        assert is_sensitive_context_key(key), key


def test_safe_metadata_keys_are_not_redacted() -> None:
    safe_keys = (
        "repository",
        "path",
        "component",
        "model",
        "prompt_version",
        "token_count",
        "record_index",
        "source",
    )

    for key in safe_keys:
        assert not is_sensitive_context_key(key), key


def test_redact_context_removes_sensitive_values() -> None:
    context = {
        "repository": "billing-service",
        "path": "src/billing/service.py",
        "token_count": 42,
        "system_prompt": "SECRET SYSTEM PROMPT",
        "user_prompt": "SECRET USER PROMPT",
        "source_slice": "SECRET SOURCE CODE",
        "source_content": "SECRET FILE CONTENT",
        "openai_api_key": "sk-super-secret",
        "access_token": "secret-access-token",
        "database_password": "secret-password",
        "client_secret": "secret-client-value",
    }

    redacted = redact_context(context)

    assert redacted["repository"] == "billing-service"
    assert redacted["path"] == "src/billing/service.py"
    assert redacted["token_count"] == 42

    assert redacted["system_prompt"] == REDACTED_VALUE
    assert redacted["user_prompt"] == REDACTED_VALUE
    assert redacted["source_slice"] == REDACTED_VALUE
    assert redacted["source_content"] == REDACTED_VALUE
    assert redacted["openai_api_key"] == REDACTED_VALUE
    assert redacted["access_token"] == REDACTED_VALUE
    assert redacted["database_password"] == REDACTED_VALUE
    assert redacted["client_secret"] == REDACTED_VALUE


def _adversarial_diagnostic() -> Diagnostic:
    return Diagnostic(
        code="llm.verification_failed",
        severity=DiagnosticSeverity.WARNING,
        component="security",
        message="LLM verification failed safely.",
        context={
            "repository": "billing-service",
            "path": "src/billing/service.py",
            "token_count": 42,
            "system_prompt": "DO NOT LEAK SYSTEM PROMPT",
            "user_prompt": "DO NOT LEAK USER PROMPT",
            "source_slice": "DO NOT LEAK SOURCE SLICE",
            "source_content": "DO NOT LEAK SOURCE CONTENT",
            "openai_api_key": "sk-do-not-leak",
            "access_token": "do-not-leak-access-token",
            "database_password": "do-not-leak-password",
            "client_secret": "do-not-leak-client-secret",
        },
        remediation="Retry using safe diagnostic metadata.",
    )


def test_json_renderer_does_not_leak_sensitive_context() -> None:
    rendered = render_json(
        _adversarial_diagnostic()
    )

    forbidden_values = (
        "DO NOT LEAK SYSTEM PROMPT",
        "DO NOT LEAK USER PROMPT",
        "DO NOT LEAK SOURCE SLICE",
        "DO NOT LEAK SOURCE CONTENT",
        "sk-do-not-leak",
        "do-not-leak-access-token",
        "do-not-leak-password",
        "do-not-leak-client-secret",
    )

    for value in forbidden_values:
        assert value not in rendered

    assert REDACTED_VALUE in rendered
    assert "billing-service" in rendered
    assert "src/billing/service.py" in rendered
    assert "42" in rendered


def test_human_renderer_does_not_leak_sensitive_context() -> None:
    rendered = render_human(
        _adversarial_diagnostic()
    )

    forbidden_values = (
        "DO NOT LEAK SYSTEM PROMPT",
        "DO NOT LEAK USER PROMPT",
        "DO NOT LEAK SOURCE SLICE",
        "DO NOT LEAK SOURCE CONTENT",
        "sk-do-not-leak",
        "do-not-leak-access-token",
        "do-not-leak-password",
        "do-not-leak-client-secret",
    )

    for value in forbidden_values:
        assert value not in rendered

    assert REDACTED_VALUE in rendered
    assert "billing-service" in rendered
    assert "src/billing/service.py" in rendered
    assert "token_count=42" in rendered
