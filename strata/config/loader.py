"""Loading and validation for ``strata.yml``."""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from textwrap import dedent
from typing import Any, TypeVar

import yaml

from strata.config.models import (
    AgentLLMConfig,
    AgentsConfig,
    CapabilityConfig,
    DebtAgentConfig,
    DebtThresholdsConfig,
    DebtWeightsConfig,
    ExtractorsConfig,
    GitExtractorConfig,
    GraphStoreConfig,
    IncidentSourceConfig,
    LLMCacheConfig,
    LLMConfig,
    RepositoryConfig,
    SecurityAgentConfig,
    SecurityThresholdsConfig,
    SecurityWeightsConfig,
    ServiceConfig,
    ServiceOwnershipConfig,
    StrataConfig,
    SystemConfig,
    TeamConfig,
)
from strata.config.system_parser import parse_system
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
    extractors = _parse_extractors(raw_data.get("extractors", {}))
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
    repositories: list[RepositoryConfig] = []
    for index, raw_item in enumerate(raw_items):
        context = f"repositories[{index}]"
        item = _require_mapping_value(raw_item, context=context)
        _reject_unknown_keys(
            item, {"name", "path", "service"}, context=context)
        repositories.append(
            RepositoryConfig(
                name=_require_string(item, "name", context=context),
                path=_resolve_relative_path(
                    _require_string(item, "path", context=context),
                    config_dir=config_dir,
                ),
                service=_require_string(item, "service", context=context),
            )
        )
    return tuple(repositories)


def _parse_services(raw_items: list[Any]) -> tuple[ServiceConfig, ...]:
    services: list[ServiceConfig] = []
    for index, raw_item in enumerate(raw_items):
        context = f"services[{index}]"
        item = _require_mapping_value(raw_item, context=context)
        _reject_unknown_keys(
            item, {"id", "name", "owns", "depends_on"}, context=context)
        owns_mapping = _require_mapping(item, "owns", context=context)
        _reject_unknown_keys(owns_mapping, {"team"}, context=f"{context}.owns")
        services.append(
            ServiceConfig(
                service_id=_require_string(item, "id", context=context),
                name=_require_string(item, "name", context=context),
                owns=ServiceOwnershipConfig(
                    team=_require_string(
                        owns_mapping, "team", context=f"{context}.owns")
                ),
                depends_on=_optional_string_list(
                    item, "depends_on", context=context),
            )
        )
    return tuple(services)


def _parse_teams(raw_items: list[Any]) -> tuple[TeamConfig, ...]:
    teams: list[TeamConfig] = []
    for index, raw_item in enumerate(raw_items):
        context = f"teams[{index}]"
        item = _require_mapping_value(raw_item, context=context)
        _reject_unknown_keys(item, {"id", "name", "members"}, context=context)
        teams.append(
            TeamConfig(
                team_id=_require_string(item, "id", context=context),
                name=_require_string(item, "name", context=context),
                members=_optional_string_list(
                    item, "members", context=context),
            )
        )
    return tuple(teams)


def _parse_capabilities(raw_items: list[Any]) -> tuple[CapabilityConfig, ...]:
    capabilities: list[CapabilityConfig] = []
    for index, raw_item in enumerate(raw_items):
        context = f"capabilities[{index}]"
        item = _require_mapping_value(raw_item, context=context)
        _reject_unknown_keys(
            item, {"id", "name", "implemented_by"}, context=context)
        capabilities.append(
            CapabilityConfig(
                capability_id=_require_string(item, "id", context=context),
                name=_require_string(item, "name", context=context),
                implemented_by=_optional_string_list(
                    item, "implemented_by", context=context),
            )
        )
    return tuple(capabilities)


def _parse_incidents(
    raw_items: list[Any],
    *,
    config_dir: Path,
) -> tuple[IncidentSourceConfig, ...]:
    incidents: list[IncidentSourceConfig] = []
    for index, raw_item in enumerate(raw_items):
        context = f"incidents[{index}]"
        item = _require_mapping_value(raw_item, context=context)
        _reject_unknown_keys(item, {"path"}, context=context)
        incidents.append(
            IncidentSourceConfig(
                path=_resolve_relative_path(
                    _require_string(item, "path", context=context),
                    config_dir=config_dir,
                )
            )
        )
    return tuple(incidents)


def _parse_agents(raw: Mapping[str, Any]) -> AgentsConfig:
    _reject_unknown_keys(raw, {"debt", "security"}, context="agents")
    debt_mapping = _require_mapping(raw, "debt", context="agents")
    _reject_unknown_keys(
        debt_mapping,
        {"enabled", "thresholds", "weights", "llm"},
        context="agents.debt",
    )
    thresholds_mapping = _require_mapping(
        debt_mapping, "thresholds", context="agents.debt")
    _reject_unknown_keys(
        thresholds_mapping,
        {"high_risk", "medium_risk"},
        context="agents.debt.thresholds",
    )

    weights_mapping = debt_mapping.get("weights", {})
    if not isinstance(weights_mapping, Mapping):
        raise ConfigError("agents.debt.weights must be a mapping if provided.")
    _reject_unknown_keys(
        weights_mapping,
        {"complexity", "churn", "ownership_risk", "test_gap", "incident"},
        context="agents.debt.weights",
    )
    llm_mapping = debt_mapping.get("llm", {})
    if not isinstance(llm_mapping, Mapping):
        raise ConfigError("agents.debt.llm must be a mapping if provided.")
    _reject_unknown_keys(
        llm_mapping,
        {"enabled", "provider", "model", "confidence_cap", "max_findings"},
        context="agents.debt.llm",
    )
    security_mapping = raw.get("security", {})
    if not isinstance(security_mapping, Mapping):
        raise ConfigError("agents.security must be a mapping if provided.")
    _reject_unknown_keys(
        security_mapping,
        {"enabled", "thresholds", "weights", "llm"},
        context="agents.security",
    )
    security_thresholds_mapping = security_mapping.get("thresholds", {})
    if not isinstance(security_thresholds_mapping, Mapping):
        raise ConfigError(
            "agents.security.thresholds must be a mapping if provided.")
    _reject_unknown_keys(
        security_thresholds_mapping,
        {"high_priority", "candidate"},
        context="agents.security.thresholds",
    )
    security_weights_mapping = security_mapping.get("weights", {})
    if not isinstance(security_weights_mapping, Mapping):
        raise ConfigError(
            "agents.security.weights must be a mapping if provided.")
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
        raise ConfigError("agents.security.llm must be a mapping if provided.")
    _reject_unknown_keys(
        security_llm_mapping,
        {"enabled", "provider", "model", "confidence_cap", "max_findings"},
        context="agents.security.llm",
    )

    try:
        return AgentsConfig(
            debt=DebtAgentConfig(
                enabled=_require_bool(
                    debt_mapping, "enabled", context="agents.debt"),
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
                        weights_mapping, "complexity", default=0.25),
                    churn=_optional_float(
                        weights_mapping, "churn", default=0.25),
                    ownership_risk=_optional_float(
                        weights_mapping,
                        "ownership_risk",
                        default=0.20,
                    ),
                    test_gap=_optional_float(
                        weights_mapping, "test_gap", default=0.15),
                    incident=_optional_float(
                        weights_mapping, "incident", default=0.15),
                ),
                llm=AgentLLMConfig(
                    enabled=_optional_bool_in_context(
                        llm_mapping,
                        "enabled",
                        default=False,
                        context="agents.debt.llm",
                    ),
                    provider=_optional_string(
                        llm_mapping, "provider", context="agents.debt.llm"),
                    model=_optional_string(
                        llm_mapping, "model", context="agents.debt.llm"),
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
    except ValueError as exc:
        raise ConfigError(str(exc)) from exc


def _parse_llm(raw: Any, *, config_dir: Path) -> LLMConfig:
    if not isinstance(raw, Mapping):
        raise ConfigError("llm must be a mapping if provided.")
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
    cache = _parse_llm_cache(raw.get("cache", {}), config_dir=config_dir)
    try:
        return LLMConfig(
            enabled=_optional_bool_in_context(
                raw, "enabled", default=False, context="llm"),
            provider=_optional_string(
                raw, "provider", context="llm") or "anthropic",
            model=_optional_string(raw, "model", context="llm"),
            base_url=_optional_string(raw, "base_url", context="llm"),
            api_key_env=_optional_string(raw, "api_key_env", context="llm"),
            max_output_tokens=_optional_int(
                raw,
                "max_output_tokens",
                default=1024,
                context="llm",
            ),
            prompt_version=_optional_string(
                raw, "prompt_version", context="llm"),
            cache=cache,
        )
    except ValueError as exc:
        raise ConfigError(str(exc)) from exc


def _parse_llm_cache(raw: Any, *, config_dir: Path) -> LLMCacheConfig:
    if not isinstance(raw, Mapping):
        raise ConfigError("llm.cache must be a mapping if provided.")
    _reject_unknown_keys(
        raw,
        {"enabled", "path", "max_tokens_per_run",
            "record", "record_path", "audit_log_path"},
        context="llm.cache",
    )
    raw_path = raw.get("path")
    resolved_path: Path | None = None
    if raw_path is not None:
        if not isinstance(raw_path, str):
            raise ConfigError("llm.cache.path must be a string.")
        resolved_path = _resolve_relative_path(raw_path, config_dir=config_dir)

    raw_record_path = raw.get("record_path")
    resolved_record_path: Path | None = None
    if raw_record_path is not None:
        if not isinstance(raw_record_path, str):
            raise ConfigError("llm.cache.record_path must be a string.")
        resolved_record_path = _resolve_relative_path(
            raw_record_path, config_dir=config_dir)

    raw_audit_path = raw.get("audit_log_path")
    resolved_audit_path: Path | None = None
    if raw_audit_path is not None:
        if not isinstance(raw_audit_path, str):
            raise ConfigError("llm.cache.audit_log_path must be a string.")
        resolved_audit_path = _resolve_relative_path(
            raw_audit_path, config_dir=config_dir)

    raw_max_tokens = raw.get("max_tokens_per_run")
    max_tokens: int | None = None
    if raw_max_tokens is not None:
        if not isinstance(raw_max_tokens, int) or isinstance(raw_max_tokens, bool):
            raise ConfigError(
                "llm.cache.max_tokens_per_run must be an integer.")
        max_tokens = raw_max_tokens

    try:
        return LLMCacheConfig(
            enabled=_optional_bool_in_context(
                raw, "enabled", default=False, context="llm.cache"),
            path=resolved_path,
            max_tokens_per_run=max_tokens,
            record=_optional_bool_in_context(
                raw, "record", default=False, context="llm.cache"),
            record_path=resolved_record_path,
            audit_log_path=resolved_audit_path,
        )
    except ValueError as exc:
        raise ConfigError(str(exc)) from exc


def _parse_graph_store(raw: Any, *, config_dir: Path) -> GraphStoreConfig:
    if not isinstance(raw, Mapping):
        raise ConfigError("graph_store must be a mapping if provided.")
    _reject_unknown_keys(raw, {"adapter", "path"}, context="graph_store")
    adapter = raw.get("adapter", "memory")
    if not isinstance(adapter, str):
        raise ConfigError("graph_store.adapter must be a string.")
    raw_path = raw.get("path")
    resolved: Path | None = None
    if raw_path is not None:
        if not isinstance(raw_path, str):
            raise ConfigError("graph_store.path must be a string.")
        resolved = _resolve_relative_path(raw_path, config_dir=config_dir)
    try:
        return GraphStoreConfig(adapter=adapter, path=resolved)
    except ValueError as exc:
        raise ConfigError(str(exc)) from exc


def _parse_extractors(raw: Any) -> ExtractorsConfig:
    if not isinstance(raw, Mapping):
        raise ConfigError("extractors must be a mapping if provided.")
    _reject_unknown_keys(raw, {"git"}, context="extractors")
    git_mapping = raw.get("git", {})
    if not isinstance(git_mapping, Mapping):
        raise ConfigError("extractors.git must be a mapping if provided.")
    _reject_unknown_keys(
        git_mapping,
        {"enabled", "churn_window_days", "strict_paths"},
        context="extractors.git",
    )
    return ExtractorsConfig(
        git=GitExtractorConfig(
            enabled=_optional_bool(git_mapping, "enabled", default=True),
            churn_window_days=_optional_int(
                git_mapping,
                "churn_window_days",
                default=90,
                context="extractors.git",
            ),
            strict_paths=_optional_bool(
                git_mapping, "strict_paths", default=False),
        )
    )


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
