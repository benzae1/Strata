"""Parsers for extractor and graph-store configuration."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Any

from strata.config.models import (
    ExtractorsConfig,
    GitExtractorConfig,
    GraphStoreConfig,
)


def parse_extractors(raw: Any) -> ExtractorsConfig:
    """Parse extractor configuration."""

    if not isinstance(raw, Mapping):
        raise ValueError(
            "extractors must be a mapping if provided."
        )

    _reject_unknown_keys(
        raw,
        {"git"},
        context="extractors",
    )

    git_mapping = raw.get("git", {})

    if not isinstance(git_mapping, Mapping):
        raise ValueError(
            "extractors.git must be a mapping if provided."
        )

    _reject_unknown_keys(
        git_mapping,
        {
            "enabled",
            "churn_window_days",
            "strict_paths",
        },
        context="extractors.git",
    )

    return ExtractorsConfig(
        git=GitExtractorConfig(
            enabled=_optional_bool(
                git_mapping,
                "enabled",
                default=True,
            ),
            churn_window_days=_optional_int(
                git_mapping,
                "churn_window_days",
                default=90,
                context="extractors.git",
            ),
            strict_paths=_optional_bool(
                git_mapping,
                "strict_paths",
                default=False,
            ),
        )
    )


def parse_graph_store(
    raw: Any,
    *,
    config_dir: Path,
) -> GraphStoreConfig:
    """Parse graph-store configuration."""

    if not isinstance(raw, Mapping):
        raise ValueError(
            "graph_store must be a mapping if provided."
        )

    _reject_unknown_keys(
        raw,
        {"adapter", "path"},
        context="graph_store",
    )

    adapter = raw.get("adapter", "memory")

    if not isinstance(adapter, str):
        raise ValueError(
            "graph_store.adapter must be a string."
        )

    raw_path = raw.get("path")
    resolved: Path | None = None

    if raw_path is not None:
        if not isinstance(raw_path, str):
            raise ValueError(
                "graph_store.path must be a string."
            )

        resolved = _resolve_relative_path(
            raw_path,
            config_dir=config_dir,
        )

    return GraphStoreConfig(
        adapter=adapter,
        path=resolved,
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
) -> bool:
    if key not in raw:
        return default

    value = raw[key]

    if not isinstance(value, bool):
        raise ValueError(
            f"extractors.git.{key} must be a boolean."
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


def _resolve_relative_path(
    value: str,
    *,
    config_dir: Path,
) -> Path:
    return (config_dir / value).resolve()
