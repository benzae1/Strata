"""Parser for global LLM and LLM-cache configuration."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Any

from strata.config.models import LLMCacheConfig, LLMConfig
from strata.core._validation import require_non_empty_text


def parse_llm(raw: Any, *, config_dir: Path) -> LLMConfig:
    """Parse global LLM configuration."""

    if not isinstance(raw, Mapping):
        raise ValueError("llm must be a mapping if provided.")

    _reject_unknown_keys(
        raw,
        {
            "enabled",
            "provider",
            "model",
            "base_url",
            "api_key_env",
            "max_output_tokens",
            "prompt_version",
            "cache",
        },
        context="llm",
    )

    cache = parse_llm_cache(
        raw.get("cache", {}),
        config_dir=config_dir,
    )

    return LLMConfig(
        enabled=_optional_bool(
            raw,
            "enabled",
            default=False,
            context="llm",
        ),
        provider=_optional_string(
            raw,
            "provider",
            context="llm",
        )
        or "anthropic",
        model=_optional_string(
            raw,
            "model",
            context="llm",
        ),
        base_url=_optional_string(
            raw,
            "base_url",
            context="llm",
        ),
        api_key_env=_optional_string(
            raw,
            "api_key_env",
            context="llm",
        ),
        max_output_tokens=_optional_int(
            raw,
            "max_output_tokens",
            default=1024,
            context="llm",
        ),
        prompt_version=_optional_string(
            raw,
            "prompt_version",
            context="llm",
        ),
        cache=cache,
    )


def parse_llm_cache(
    raw: Any,
    *,
    config_dir: Path,
) -> LLMCacheConfig:
    """Parse LLM cache, recording, and audit settings."""

    if not isinstance(raw, Mapping):
        raise ValueError(
            "llm.cache must be a mapping if provided."
        )

    _reject_unknown_keys(
        raw,
        {
            "enabled",
            "path",
            "max_tokens_per_run",
            "record",
            "record_path",
            "audit_log_path",
        },
        context="llm.cache",
    )

    raw_path = raw.get("path")
    resolved_path: Path | None = None

    if raw_path is not None:
        if not isinstance(raw_path, str):
            raise ValueError(
                "llm.cache.path must be a string."
            )

        resolved_path = _resolve_relative_path(
            raw_path,
            config_dir=config_dir,
        )

    raw_record_path = raw.get("record_path")
    resolved_record_path: Path | None = None

    if raw_record_path is not None:
        if not isinstance(raw_record_path, str):
            raise ValueError(
                "llm.cache.record_path must be a string."
            )

        resolved_record_path = _resolve_relative_path(
            raw_record_path,
            config_dir=config_dir,
        )

    raw_audit_path = raw.get("audit_log_path")
    resolved_audit_path: Path | None = None

    if raw_audit_path is not None:
        if not isinstance(raw_audit_path, str):
            raise ValueError(
                "llm.cache.audit_log_path must be a string."
            )

        resolved_audit_path = _resolve_relative_path(
            raw_audit_path,
            config_dir=config_dir,
        )

    raw_max_tokens = raw.get("max_tokens_per_run")
    max_tokens: int | None = None

    if raw_max_tokens is not None:
        if not isinstance(raw_max_tokens, int) or isinstance(
            raw_max_tokens,
            bool,
        ):
            raise ValueError(
                "llm.cache.max_tokens_per_run must be an integer."
            )

        max_tokens = raw_max_tokens

    return LLMCacheConfig(
        enabled=_optional_bool(
            raw,
            "enabled",
            default=False,
            context="llm.cache",
        ),
        path=resolved_path,
        max_tokens_per_run=max_tokens,
        record=_optional_bool(
            raw,
            "record",
            default=False,
            context="llm.cache",
        ),
        record_path=resolved_record_path,
        audit_log_path=resolved_audit_path,
    )


def _reject_unknown_keys(
    raw: Mapping[str, Any],
    expected: set[str],
    *,
    context: str,
) -> None:
    unexpected = sorted(set(raw) - expected)

    if unexpected:
        joined = ", ".join(unexpected)
        raise ValueError(
            f"Unknown key(s) in {context}: {joined}."
        )


def _optional_bool(
    raw: Mapping[str, Any],
    key: str,
    *,
    default: bool,
    context: str,
) -> bool:
    if key not in raw:
        return default

    value = raw[key]

    if not isinstance(value, bool):
        raise ValueError(
            f"{context}.{key} must be a boolean."
        )

    return value


def _optional_int(
    raw: Mapping[str, Any],
    key: str,
    *,
    default: int,
    context: str,
) -> int:
    if key not in raw:
        return default

    value = raw[key]

    if not isinstance(value, int) or isinstance(value, bool):
        raise ValueError(
            f"{context}.{key} must be an integer."
        )

    return value


def _optional_string(
    raw: Mapping[str, Any],
    key: str,
    *,
    context: str,
) -> str | None:
    if key not in raw or raw[key] is None:
        return None

    value = raw[key]

    if not isinstance(value, str):
        raise ValueError(
            f"{context}.{key} must be a string."
        )

    return require_non_empty_text(
        value,
        field_name=f"{context}.{key}",
    )


def _resolve_relative_path(
    value: str,
    *,
    config_dir: Path,
) -> Path:
    return (config_dir / value).resolve()
