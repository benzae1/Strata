"""Loading and validation for ``strata.yml``."""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from textwrap import dedent
from typing import Any, TypeVar

import yaml

from strata.config.agent_parser import parse_agents
from strata.config.infrastructure_parser import (
    parse_extractors,
    parse_graph_store,
)
from strata.config.llm_parser import parse_llm, parse_llm_cache
from strata.config.models import (
    AgentsConfig,
    CapabilityConfig,
    ExtractorsConfig,
    GraphStoreConfig,
    IncidentSourceConfig,
    LLMCacheConfig,
    LLMConfig,
    RepositoryConfig,
    ServiceConfig,
    StrataConfig,
    SystemConfig,
    TeamConfig,
)
from strata.config.system_parser import parse_system
from strata.config.topology_parser import (
    parse_capabilities,
    parse_incidents,
    parse_repositories,
    parse_services,
    parse_teams,
)
from strata.core._validation import require_non_empty_text

T = TypeVar("T")


@dataclass(frozen=True, slots=True)
class ConfigError(Exception):
    """Raised when ``strata.yml`` cannot be loaded or validated."""

    message: str

    def __str__(self) -> str:
        return self.message


DEFAULT_CONFIG_YAML = dedent(
    """
    system:
      name: demo-commerce

    repositories:
      - name: billing-service
        path: ./billing-service
        service: billing

    services:
      - id: billing
        name: Billing Service
        owns:
          team: payments
        depends_on:
          - postgres-billing
          - kafka-payments

    teams:
      - id: payments
        name: Payments Team
        members:
          - alice@example.com
          - bob@example.com

    capabilities:
      - id: payments
        name: Payments
        implemented_by:
          - billing

    incidents:
      - path: ./incidents.json

    agents:
      debt:
        enabled: true
        thresholds:
          high_risk: 0.75
          medium_risk: 0.5
        weights:
          complexity: 0.25
          churn: 0.25
          ownership_risk: 0.20
          test_gap: 0.15
          incident: 0.15

    extractors:
      git:
        enabled: true
        churn_window_days: 90
        strict_paths: false
    """
).strip() + "\n"


def load_config(config_path: Path) -> StrataConfig:
    """Load, parse, and validate a Strata configuration file."""

    resolved_path = config_path.expanduser().resolve()
    if not resolved_path.is_file():
        raise ConfigError(f"Config file not found: {resolved_path}")

    try:
        raw_data = yaml.safe_load(resolved_path.read_text(encoding="utf-8"))
    except yaml.YAMLError as exc:
        raise ConfigError(
            f"Failed to parse YAML in {resolved_path}: {exc}") from exc

    if not isinstance(raw_data, Mapping):
        raise ConfigError("Config root must be a mapping.")

    expected_root_keys = {
        "system",
        "repositories",
        "services",
        "teams",
        "capabilities",
        "incidents",
        "agents",
        "llm",
        "extractors",
        "graph_store",
    }
    _reject_unknown_keys(raw_data, expected_root_keys, context="root")

    system = _parse_system(
        _require_mapping(raw_data, "system", context="root"),
        config_key="system",
    )
    repositories = _parse_repositories(
        _require_list(raw_data, "repositories"),
        config_dir=resolved_path.parent,
    )
    services = _parse_services(_require_list(raw_data, "services"))
    teams = _parse_teams(_require_list(raw_data, "teams"))
    capabilities = _parse_capabilities(_require_list(raw_data, "capabilities"))
    incidents = _parse_incidents(
        _require_list(raw_data, "incidents"),
        config_dir=resolved_path.parent,
    )
    llm = _parse_llm(raw_data.get("llm", {}), config_dir=resolved_path.parent)
    agents = _parse_agents(_require_mapping(
        raw_data, "agents", context="root"))
    extractors = _parse_extractors(
        raw_data.get("extractors", {}), config_dir=resolved_path.parent
    )
    graph_store = _parse_graph_store(
        raw_data.get("graph_store", {}),
        config_dir=resolved_path.parent,
    )

    _validate_unique_ids(
        repositories, lambda item: item.name, "repositories[].name")
    _validate_unique_ids(
        services, lambda item: item.service_id, "services[].id")
    _validate_unique_ids(teams, lambda item: item.team_id, "teams[].id")
    _validate_unique_ids(
        capabilities, lambda item: item.capability_id, "capabilities[].id")

    known_service_ids = {service.service_id for service in services}
    known_team_ids = {team.team_id for team in teams}

    for repository in repositories:
        if repository.service not in known_service_ids:
            raise ConfigError(
                "repositories[].service references unknown service "
                f"'{repository.service}' for repository '{repository.name}'."
            )

    known_repository_names = {repository.name for repository in repositories}
    for report in extractors.sarif:
        if report.repository not in known_repository_names:
            raise ConfigError(
                f"extractors.sarif[].repository references unknown repository "
                f"'{report.repository}'."
            )

    for service in services:
        if service.owns.team not in known_team_ids:
            raise ConfigError(
                f"services[].owns.team references unknown team '{service.owns.team}' "
                f"for service '{service.service_id}'."
            )

    for capability in capabilities:
        for service_id in capability.implemented_by:
            if service_id not in known_service_ids:
                raise ConfigError(
                    "capabilities[].implemented_by references unknown service "
                    f"'{service_id}' for capability '{capability.capability_id}'."
                )

    return StrataConfig(
        system=system,
        repositories=repositories,
        services=services,
        teams=teams,
        capabilities=capabilities,
        incidents=incidents,
        agents=agents,
        llm=llm,
        extractors=extractors,
        graph_store=graph_store,
        config_path=resolved_path,
    )


def _parse_system(raw: Mapping[str, Any], *, config_key: str) -> SystemConfig:
    try:
        return parse_system(raw, config_key=config_key)
    except ValueError as exc:
        raise ConfigError(str(exc)) from exc


def _parse_repositories(
    raw_items: list[Any],
    *,
    config_dir: Path,
) -> tuple[RepositoryConfig, ...]:
    try:
        return parse_repositories(
            raw_items,
            config_dir=config_dir,
        )
    except ValueError as exc:
        raise ConfigError(str(exc)) from exc


def _parse_services(
    raw_items: list[Any],
) -> tuple[ServiceConfig, ...]:
    try:
        return parse_services(raw_items)
    except ValueError as exc:
        raise ConfigError(str(exc)) from exc


def _parse_teams(
    raw_items: list[Any],
) -> tuple[TeamConfig, ...]:
    try:
        return parse_teams(raw_items)
    except ValueError as exc:
        raise ConfigError(str(exc)) from exc


def _parse_capabilities(
    raw_items: list[Any],
) -> tuple[CapabilityConfig, ...]:
    try:
        return parse_capabilities(raw_items)
    except ValueError as exc:
        raise ConfigError(str(exc)) from exc


def _parse_incidents(
    raw_items: list[Any],
    *,
    config_dir: Path,
) -> tuple[IncidentSourceConfig, ...]:
    try:
        return parse_incidents(
            raw_items,
            config_dir=config_dir,
        )
    except ValueError as exc:
        raise ConfigError(str(exc)) from exc


def _parse_agents(raw: Mapping[str, Any]) -> AgentsConfig:
    try:
        return parse_agents(raw)
    except ValueError as exc:
        raise ConfigError(str(exc)) from exc


def _parse_llm(
    raw: Any,
    *,
    config_dir: Path,
) -> LLMConfig:
    try:
        return parse_llm(
            raw,
            config_dir=config_dir,
        )
    except ValueError as exc:
        raise ConfigError(str(exc)) from exc


def _parse_llm_cache(
    raw: Any,
    *,
    config_dir: Path,
) -> LLMCacheConfig:
    try:
        return parse_llm_cache(
            raw,
            config_dir=config_dir,
        )
    except ValueError as exc:
        raise ConfigError(str(exc)) from exc


def _parse_graph_store(
    raw: Any,
    *,
    config_dir: Path,
) -> GraphStoreConfig:
    try:
        return parse_graph_store(
            raw,
            config_dir=config_dir,
        )
    except ValueError as exc:
        raise ConfigError(str(exc)) from exc


def _parse_extractors(
    raw: Any,
    *,
    config_dir: Path,
) -> ExtractorsConfig:
    try:
        return parse_extractors(raw, config_dir=config_dir)
    except ValueError as exc:
        raise ConfigError(str(exc)) from exc


def _validate_unique_ids(
    items: Iterable[T],
    key_getter: Callable[[T], str],
    field_name: str,
) -> None:
    seen: set[str] = set()
    for item in items:
        value = key_getter(item)
        if value in seen:
            raise ConfigError(
                f"Duplicate value '{value}' found for {field_name}.")
        seen.add(value)


def _resolve_relative_path(value: str, *, config_dir: Path) -> Path:
    return (config_dir / value).resolve()


def _reject_unknown_keys(raw: Mapping[str, Any], expected: set[str], *, context: str) -> None:
    unexpected = sorted(set(raw) - expected)
    if unexpected:
        joined = ", ".join(unexpected)
        raise ConfigError(f"Unknown key(s) in {context}: {joined}.")


def _require_mapping(raw: Mapping[str, Any], key: str, *, context: str) -> Mapping[str, Any]:
    value = raw.get(key)
    if not isinstance(value, Mapping):
        raise ConfigError(f"{context}.{key} must be a mapping.")
    return value


def _require_mapping_value(value: Any, *, context: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise ConfigError(f"{context} must be a mapping.")
    return value


def _require_list(raw: Mapping[str, Any], key: str) -> list[Any]:
    value = raw.get(key)
    if not isinstance(value, list):
        raise ConfigError(f"{key} must be a list.")
    return value


def _require_string(raw: Mapping[str, Any], key: str, *, context: str) -> str:
    value = raw.get(key)
    if not isinstance(value, str):
        raise ConfigError(f"{context}.{key} must be a string.")
    return require_non_empty_text(value, field_name=f"{context}.{key}")


def _optional_string_list(raw: Mapping[str, Any], key: str, *, context: str) -> tuple[str, ...]:
    value = raw.get(key, [])
    if not isinstance(value, list):
        raise ConfigError(f"{context}.{key} must be a list if provided.")
    normalized: list[str] = []
    for index, item in enumerate(value):
        if not isinstance(item, str):
            raise ConfigError(f"{context}.{key}[{index}] must be a string.")
        normalized.append(require_non_empty_text(
            item, field_name=f"{context}.{key}[{index}]"))
    return tuple(normalized)


def _require_bool(raw: Mapping[str, Any], key: str, *, context: str) -> bool:
    value = raw.get(key)
    if not isinstance(value, bool):
        raise ConfigError(f"{context}.{key} must be a boolean.")
    return value


def _require_float(raw: Mapping[str, Any], key: str, *, context: str) -> float:
    value = raw.get(key)
    if not isinstance(value, int | float) or isinstance(value, bool):
        raise ConfigError(f"{context}.{key} must be a number.")
    return float(value)


def _optional_float(raw: Mapping[str, Any], key: str, *, default: float) -> float:
    if key not in raw:
        return default
    value = raw[key]
    if not isinstance(value, int | float) or isinstance(value, bool):
        raise ConfigError(f"agents.debt.weights.{key} must be a number.")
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
        raise ConfigError(f"{context}.{key} must be a number.")
    return float(value)


def _optional_bool(raw: Mapping[str, Any], key: str, *, default: bool) -> bool:
    if key not in raw:
        return default
    value = raw[key]
    if not isinstance(value, bool):
        raise ConfigError(f"extractors.git.{key} must be a boolean.")
    return value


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
        raise ConfigError(f"{context}.{key} must be a boolean.")
    return value


def _optional_int(raw: Mapping[str, Any], key: str, *, default: int, context: str) -> int:
    if key not in raw:
        return default
    value = raw[key]
    if not isinstance(value, int) or isinstance(value, bool):
        raise ConfigError(f"{context}.{key} must be an integer.")
    return value


def _optional_string(raw: Mapping[str, Any], key: str, *, context: str) -> str | None:
    if key not in raw or raw[key] is None:
        return None
    value = raw[key]
    if not isinstance(value, str):
        raise ConfigError(f"{context}.{key} must be a string.")
    return require_non_empty_text(value, field_name=f"{context}.{key}")
