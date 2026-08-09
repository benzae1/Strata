"""Parser for agent configuration sections."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from strata.config.models import (
    AgentLLMConfig,
    AgentsConfig,
    DebtAgentConfig,
    DebtThresholdsConfig,
    DebtWeightsConfig,
    SecurityAgentConfig,
    SecurityThresholdsConfig,
    SecurityWeightsConfig,
)
from strata.core._validation import require_non_empty_text


def parse_agents(raw: Mapping[str, Any]) -> AgentsConfig:
    """Parse debt and security agent configuration."""

    _reject_unknown_keys(
        raw,
        {"debt", "security"},
        context="agents",
    )

    debt_mapping = _require_mapping(
        raw,
        "debt",
        context="agents",
    )

    _reject_unknown_keys(
        debt_mapping,
        {"enabled", "thresholds", "weights", "llm"},
        context="agents.debt",
    )

    thresholds_mapping = _require_mapping(
        debt_mapping,
        "thresholds",
        context="agents.debt",
    )

    _reject_unknown_keys(
        thresholds_mapping,
        {"high_risk", "medium_risk"},
        context="agents.debt.thresholds",
    )

    weights_mapping = debt_mapping.get("weights", {})

    if not isinstance(weights_mapping, Mapping):
        raise ValueError(
            "agents.debt.weights must be a mapping if provided."
        )

    _reject_unknown_keys(
        weights_mapping,
        {
            "complexity",
            "churn",
            "ownership_risk",
            "test_gap",
            "incident",
        },
        context="agents.debt.weights",
    )

    llm_mapping = debt_mapping.get("llm", {})

    if not isinstance(llm_mapping, Mapping):
        raise ValueError(
            "agents.debt.llm must be a mapping if provided."
        )

    _reject_unknown_keys(
        llm_mapping,
        {
            "enabled",
            "provider",
            "model",
            "confidence_cap",
            "max_findings",
        },
        context="agents.debt.llm",
    )

    security_mapping = raw.get("security", {})

    if not isinstance(security_mapping, Mapping):
        raise ValueError(
            "agents.security must be a mapping if provided."
        )

    _reject_unknown_keys(
        security_mapping,
        {"enabled", "thresholds", "weights", "llm"},
        context="agents.security",
    )

    security_thresholds_mapping = security_mapping.get(
        "thresholds",
        {},
    )

    if not isinstance(security_thresholds_mapping, Mapping):
        raise ValueError(
            "agents.security.thresholds must be a mapping if provided."
        )

    _reject_unknown_keys(
        security_thresholds_mapping,
        {"high_priority", "candidate"},
        context="agents.security.thresholds",
    )

    security_weights_mapping = security_mapping.get(
        "weights",
        {},
    )

    if not isinstance(security_weights_mapping, Mapping):
        raise ValueError(
            "agents.security.weights must be a mapping if provided."
        )

    _reject_unknown_keys(
        security_weights_mapping,
        {
            "sensitive_dependency",
            "call_path",
            "risky_change_surface",
            "unsafe_import",
            "risky_inheritance",
        },
        context="agents.security.weights",
    )

    security_llm_mapping = security_mapping.get("llm", {})

    if not isinstance(security_llm_mapping, Mapping):
        raise ValueError(
            "agents.security.llm must be a mapping if provided."
        )

    _reject_unknown_keys(
        security_llm_mapping,
        {
            "enabled",
            "provider",
            "model",
            "confidence_cap",
            "max_findings",
        },
        context="agents.security.llm",
    )

    return AgentsConfig(
        debt=DebtAgentConfig(
            enabled=_require_bool(
                debt_mapping,
                "enabled",
                context="agents.debt",
            ),
            thresholds=DebtThresholdsConfig(
                high_risk=_require_float(
                    thresholds_mapping,
                    "high_risk",
                    context="agents.debt.thresholds",
                ),
                medium_risk=_require_float(
                    thresholds_mapping,
                    "medium_risk",
                    context="agents.debt.thresholds",
                ),
            ),
            weights=DebtWeightsConfig(
                complexity=_optional_float(
                    weights_mapping,
                    "complexity",
                    default=0.25,
                ),
                churn=_optional_float(
                    weights_mapping,
                    "churn",
                    default=0.25,
                ),
                ownership_risk=_optional_float(
                    weights_mapping,
                    "ownership_risk",
                    default=0.20,
                ),
                test_gap=_optional_float(
                    weights_mapping,
                    "test_gap",
                    default=0.15,
                ),
                incident=_optional_float(
                    weights_mapping,
                    "incident",
                    default=0.15,
                ),
            ),
            llm=AgentLLMConfig(
                enabled=_optional_bool_in_context(
                    llm_mapping,
                    "enabled",
                    default=False,
                    context="agents.debt.llm",
                ),
                provider=_optional_string(
                    llm_mapping,
                    "provider",
                    context="agents.debt.llm",
                ),
                model=_optional_string(
                    llm_mapping,
                    "model",
                    context="agents.debt.llm",
                ),
                confidence_cap=_optional_float_in_context(
                    llm_mapping,
                    "confidence_cap",
                    default=0.6,
                    context="agents.debt.llm",
                ),
                max_findings=_optional_int(
                    llm_mapping,
                    "max_findings",
                    default=5,
                    context="agents.debt.llm",
                ),
            ),
        ),
        security=SecurityAgentConfig(
            enabled=_optional_bool_in_context(
                security_mapping,
                "enabled",
                default=False,
                context="agents.security",
            ),
            thresholds=SecurityThresholdsConfig(
                high_priority=_optional_float_in_context(
                    security_thresholds_mapping,
                    "high_priority",
                    default=0.75,
                    context="agents.security.thresholds",
                ),
                candidate=_optional_float_in_context(
                    security_thresholds_mapping,
                    "candidate",
                    default=0.45,
                    context="agents.security.thresholds",
                ),
            ),
            weights=SecurityWeightsConfig(
                sensitive_dependency=_optional_float_in_context(
                    security_weights_mapping,
                    "sensitive_dependency",
                    default=0.30,
                    context="agents.security.weights",
                ),
                call_path=_optional_float_in_context(
                    security_weights_mapping,
                    "call_path",
                    default=0.25,
                    context="agents.security.weights",
                ),
                risky_change_surface=_optional_float_in_context(
                    security_weights_mapping,
                    "risky_change_surface",
                    default=0.20,
                    context="agents.security.weights",
                ),
                unsafe_import=_optional_float_in_context(
                    security_weights_mapping,
                    "unsafe_import",
                    default=0.15,
                    context="agents.security.weights",
                ),
                risky_inheritance=_optional_float_in_context(
                    security_weights_mapping,
                    "risky_inheritance",
                    default=0.10,
                    context="agents.security.weights",
                ),
            ),
            llm=AgentLLMConfig(
                enabled=_optional_bool_in_context(
                    security_llm_mapping,
                    "enabled",
                    default=False,
                    context="agents.security.llm",
                ),
                provider=_optional_string(
                    security_llm_mapping,
                    "provider",
                    context="agents.security.llm",
                ),
                model=_optional_string(
                    security_llm_mapping,
                    "model",
                    context="agents.security.llm",
                ),
                confidence_cap=_optional_float_in_context(
                    security_llm_mapping,
                    "confidence_cap",
                    default=0.6,
                    context="agents.security.llm",
                ),
                max_findings=_optional_int(
                    security_llm_mapping,
                    "max_findings",
                    default=5,
                    context="agents.security.llm",
                ),
            ),
        ),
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


def _require_mapping(
    raw: Mapping[str, Any],
    key: str,
    *,
    context: str,
) -> Mapping[str, Any]:
    value = raw.get(key)

    if not isinstance(value, Mapping):
        raise ValueError(
            f"{context}.{key} must be a mapping."
        )

    return value


def _require_bool(
    raw: Mapping[str, Any],
    key: str,
    *,
    context: str,
) -> bool:
    value = raw.get(key)

    if not isinstance(value, bool):
        raise ValueError(
            f"{context}.{key} must be a boolean."
        )

    return value


def _require_float(
    raw: Mapping[str, Any],
    key: str,
    *,
    context: str,
) -> float:
    value = raw.get(key)

    if not isinstance(value, int | float) or isinstance(value, bool):
        raise ValueError(
            f"{context}.{key} must be a number."
        )

    return float(value)


def _optional_float(
    raw: Mapping[str, Any],
    key: str,
    *,
    default: float,
) -> float:
    if key not in raw:
        return default

    value = raw[key]

    if not isinstance(value, int | float) or isinstance(value, bool):
        raise ValueError(
            f"agents.debt.weights.{key} must be a number."
        )

    return float(value)


def _optional_float_in_context(
    raw: Mapping[str, Any],
    key: str,
    *,
    default: float,
    context: str,
) -> float:
    if key not in raw:
        return default

    value = raw[key]

    if not isinstance(value, int | float) or isinstance(value, bool):
        raise ValueError(
            f"{context}.{key} must be a number."
        )

    return float(value)


def _optional_bool_in_context(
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
