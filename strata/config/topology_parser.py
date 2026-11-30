"""Parsers for repository, service, and team configuration sections."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Any

from strata.config.models import (
    CapabilityConfig,
    IncidentSourceConfig,
    RepositoryConfig,
    ServiceConfig,
    ServiceOwnershipConfig,
    TeamConfig,
)
from strata.core._validation import require_non_empty_text


def parse_repositories(
    raw_items: list[Any],
    *,
    config_dir: Path,
) -> tuple[RepositoryConfig, ...]:
    """Parse repository configuration entries."""

    repositories: list[RepositoryConfig] = []

    for index, raw_item in enumerate(raw_items):
        context = f"repositories[{index}]"
        item = _require_mapping_value(raw_item, context=context)

        _reject_unknown_keys(
            item,
            {"name", "path", "service", "coverage"},
            context=context,
        )

        repositories.append(
            RepositoryConfig(
                name=_require_string(item, "name", context=context),
                path=_resolve_relative_path(
                    _require_string(item, "path", context=context),
                    config_dir=config_dir,
                ),
                service=_require_string(
                    item,
                    "service",
                    context=context,
                ),
                coverage=_resolve_relative_path(
                    _require_string(item, "coverage", context=context), config_dir=config_dir
                ) if "coverage" in item else None,
            )
        )

    return tuple(repositories)


def parse_services(raw_items: list[Any]) -> tuple[ServiceConfig, ...]:
    """Parse service configuration entries."""

    services: list[ServiceConfig] = []

    for index, raw_item in enumerate(raw_items):
        context = f"services[{index}]"
        item = _require_mapping_value(raw_item, context=context)

        _reject_unknown_keys(
            item,
            {"id", "name", "owns", "depends_on"},
            context=context,
        )

        owns_mapping = _require_mapping(
            item,
            "owns",
            context=context,
        )

        _reject_unknown_keys(
            owns_mapping,
            {"team"},
            context=f"{context}.owns",
        )

        services.append(
            ServiceConfig(
                service_id=_require_string(
                    item,
                    "id",
                    context=context,
                ),
                name=_require_string(
                    item,
                    "name",
                    context=context,
                ),
                owns=ServiceOwnershipConfig(
                    team=_require_string(
                        owns_mapping,
                        "team",
                        context=f"{context}.owns",
                    )
                ),
                depends_on=_optional_string_list(
                    item,
                    "depends_on",
                    context=context,
                ),
            )
        )

    return tuple(services)


def parse_teams(raw_items: list[Any]) -> tuple[TeamConfig, ...]:
    """Parse team configuration entries."""

    teams: list[TeamConfig] = []

    for index, raw_item in enumerate(raw_items):
        context = f"teams[{index}]"
        item = _require_mapping_value(raw_item, context=context)

        _reject_unknown_keys(
            item,
            {"id", "name", "members"},
            context=context,
        )

        teams.append(
            TeamConfig(
                team_id=_require_string(
                    item,
                    "id",
                    context=context,
                ),
                name=_require_string(
                    item,
                    "name",
                    context=context,
                ),
                members=_optional_string_list(
                    item,
                    "members",
                    context=context,
                ),
            )
        )

    return tuple(teams)


def parse_capabilities(
    raw_items: list[Any],
) -> tuple[CapabilityConfig, ...]:
    capabilities: list[CapabilityConfig] = []

    for index, raw_item in enumerate(raw_items):
        context = f"capabilities[{index}]"
        item = _require_mapping_value(raw_item, context=context)

        _reject_unknown_keys(
            item,
            {"id", "name", "implemented_by"},
            context=context,
        )

        capabilities.append(
            CapabilityConfig(
                capability_id=_require_string(
                    item,
                    "id",
                    context=context,
                ),
                name=_require_string(
                    item,
                    "name",
                    context=context,
                ),
                implemented_by=_optional_string_list(
                    item,
                    "implemented_by",
                    context=context,
                ),
            )
        )

    return tuple(capabilities)


def parse_incidents(
    raw_items: list[Any],
    *,
    config_dir: Path,
) -> tuple[IncidentSourceConfig, ...]:
    incidents: list[IncidentSourceConfig] = []

    for index, raw_item in enumerate(raw_items):
        context = f"incidents[{index}]"
        item = _require_mapping_value(raw_item, context=context)

        _reject_unknown_keys(
            item,
            {"path"},
            context=context,
        )

        incidents.append(
            IncidentSourceConfig(
                path=_resolve_relative_path(
                    _require_string(
                        item,
                        "path",
                        context=context,
                    ),
                    config_dir=config_dir,
                )
            )
        )

    return tuple(incidents)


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
        raise ValueError(f"{context}.{key} must be a mapping.")

    return value


def _require_mapping_value(
    value: Any,
    *,
    context: str,
) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise ValueError(f"{context} must be a mapping.")

    return value


def _require_string(
    raw: Mapping[str, Any],
    key: str,
    *,
    context: str,
) -> str:
    value = raw.get(key)

    if not isinstance(value, str):
        raise ValueError(f"{context}.{key} must be a string.")

    return require_non_empty_text(
        value,
        field_name=f"{context}.{key}",
    )


def _optional_string_list(
    raw: Mapping[str, Any],
    key: str,
    *,
    context: str,
) -> tuple[str, ...]:
    value = raw.get(key, [])

    if not isinstance(value, list):
        raise ValueError(
            f"{context}.{key} must be a list if provided."
        )

    normalized: list[str] = []

    for index, item in enumerate(value):
        if not isinstance(item, str):
            raise ValueError(
                f"{context}.{key}[{index}] must be a string."
            )

        normalized.append(
            require_non_empty_text(
                item,
                field_name=f"{context}.{key}[{index}]",
            )
        )

    return tuple(normalized)


def _resolve_relative_path(
    value: str,
    *,
    config_dir: Path,
) -> Path:
    return (config_dir / value).resolve()
