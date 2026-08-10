"""Parser for the system configuration section."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from strata.config.models import SystemConfig
from strata.core._validation import require_non_empty_text


def parse_system(
    raw: Mapping[str, Any],
    *,
    config_key: str,
) -> SystemConfig:
    """Parse the top-level system configuration section."""

    unexpected = sorted(set(raw) - {"name"})

    if unexpected:
        joined = ", ".join(unexpected)
        raise ValueError(
            f"Unknown key(s) in {config_key}: {joined}."
        )

    value = raw.get("name")

    if not isinstance(value, str):
        raise ValueError(f"{config_key}.name must be a string.")

    return SystemConfig(
        name=require_non_empty_text(
            value,
            field_name=f"{config_key}.name",
        )
    )
