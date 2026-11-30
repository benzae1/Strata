"""Parsers for extractor and graph-store configuration."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Any

from strata.config.models import (
    ExtractorsConfig,
    GitExtractorConfig,
    GraphStoreConfig,
    SarifReportConfig,
)


def parse_extractors(raw: Any, *, config_dir: Path) -> ExtractorsConfig:
    """Parse extractor configuration."""

    if not isinstance(raw, Mapping):
        raise ValueError(
            "extractors must be a mapping if provided."
        )

    _reject_unknown_keys(
        raw,
        {"git", "sarif"},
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
        ),
        sarif=_parse_sarif(raw.get("sarif", []), config_dir=config_dir),
    )


def _parse_sarif(raw: Any, *, config_dir: Path) -> tuple[SarifReportConfig, ...]:
    if not isinstance(raw, list):
        raise ValueError("extractors.sarif must be a list if provided.")
    reports: list[SarifReportConfig] = []
    for item in raw:
        if not isinstance(item, Mapping):
            raise ValueError("extractors.sarif[] must be a mapping.")
        _reject_unknown_keys(item, {"repository", "path"}, context="extractors.sarif[]")
        repository, path = item.get("repository"), item.get("path")
        if not isinstance(repository, str) or not isinstance(path, str):
            raise ValueError("extractors.sarif[] requires string 'repository' and 'path'.")
        reports.append(
            SarifReportConfig(
                repository=repository,
                path=_resolve_relative_path(path, config_dir=config_dir),
            )
        )
    return tuple(reports)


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
