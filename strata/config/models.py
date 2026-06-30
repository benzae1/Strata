"""Strict configuration models for Strata."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from strata.core._validation import require_non_empty_text, require_probability


@dataclass(frozen=True, slots=True)
class SystemConfig:
    """Top-level system metadata."""

    name: str

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "name",
            require_non_empty_text(self.name, field_name="system.name"),
        )


@dataclass(frozen=True, slots=True)
class RepositoryConfig:
    """Repository configuration for extraction and ownership mapping."""

    name: str
    path: Path
    service: str

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "name",
            require_non_empty_text(self.name, field_name="repositories[].name"),
        )
        object.__setattr__(
            self,
            "service",
            require_non_empty_text(self.service, field_name="repositories[].service"),
        )


@dataclass(frozen=True, slots=True)
class ServiceOwnershipConfig:
    """Ownership configuration for a service."""

    team: str

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "team",
            require_non_empty_text(self.team, field_name="services[].owns.team"),
        )


@dataclass(frozen=True, slots=True)
class ServiceConfig:
    """Service-level configuration."""

    service_id: str
    name: str
    owns: ServiceOwnershipConfig
    depends_on: tuple[str, ...] = field(default_factory=tuple)

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "service_id",
            require_non_empty_text(self.service_id, field_name="services[].id"),
        )
        object.__setattr__(
            self,
            "name",
            require_non_empty_text(self.name, field_name="services[].name"),
        )
        object.__setattr__(
            self,
            "depends_on",
            tuple(
                require_non_empty_text(dependency, field_name="services[].depends_on[]")
                for dependency in self.depends_on
            ),
        )


@dataclass(frozen=True, slots=True)
class TeamConfig:
    """Team-level configuration."""

    team_id: str
    name: str
    members: tuple[str, ...] = field(default_factory=tuple)

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "team_id",
            require_non_empty_text(self.team_id, field_name="teams[].id"),
        )
        object.__setattr__(
            self,
            "name",
            require_non_empty_text(self.name, field_name="teams[].name"),
        )
        object.__setattr__(
            self,
            "members",
            tuple(
                require_non_empty_text(member, field_name="teams[].members[]")
                for member in self.members
            ),
        )


@dataclass(frozen=True, slots=True)
class CapabilityConfig:
    """Business capability configuration."""

    capability_id: str
    name: str
    implemented_by: tuple[str, ...] = field(default_factory=tuple)

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "capability_id",
            require_non_empty_text(self.capability_id, field_name="capabilities[].id"),
        )
        object.__setattr__(
            self,
            "name",
            require_non_empty_text(self.name, field_name="capabilities[].name"),
        )
        object.__setattr__(
            self,
            "implemented_by",
            tuple(
                require_non_empty_text(service_id, field_name="capabilities[].implemented_by[]")
                for service_id in self.implemented_by
            ),
        )


@dataclass(frozen=True, slots=True)
class IncidentSourceConfig:
    """Incident metadata source configuration."""

    path: Path


@dataclass(frozen=True, slots=True)
class DebtThresholdsConfig:
    """Threshold values for the debt agent."""

    high_risk: float
    medium_risk: float

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "high_risk",
            require_probability(self.high_risk, field_name="agents.debt.thresholds.high_risk"),
        )
        object.__setattr__(
            self,
            "medium_risk",
            require_probability(
                self.medium_risk,
                field_name="agents.debt.thresholds.medium_risk",
            ),
        )
        if self.medium_risk > self.high_risk:
            raise ValueError(
                "agents.debt.thresholds.medium_risk must be less than or equal to high_risk."
            )


@dataclass(frozen=True, slots=True)
class DebtWeightsConfig:
    """Transparent debt scoring weights."""

    complexity: float = 0.25
    churn: float = 0.25
    ownership_risk: float = 0.20
    test_gap: float = 0.15
    incident: float = 0.15

    def __post_init__(self) -> None:
        for field_name in (
            "complexity",
            "churn",
            "ownership_risk",
            "test_gap",
            "incident",
        ):
            value = getattr(self, field_name)
            object.__setattr__(
                self,
                field_name,
                require_probability(
                    value,
                    field_name=f"agents.debt.weights.{field_name}",
                ),
            )


@dataclass(frozen=True, slots=True)
class DebtAgentConfig:
    """Configuration for the ownership-weighted debt agent."""

    enabled: bool
    thresholds: DebtThresholdsConfig
    weights: DebtWeightsConfig = field(default_factory=DebtWeightsConfig)


@dataclass(frozen=True, slots=True)
class AgentsConfig:
    """Agent configuration map."""

    debt: DebtAgentConfig


@dataclass(frozen=True, slots=True)
class GitExtractorConfig:
    """Configuration for the local Git repository extractor."""

    enabled: bool = True
    churn_window_days: int = 90
    strict_paths: bool = False

    def __post_init__(self) -> None:
        if self.churn_window_days <= 0:
            raise ValueError("extractors.git.churn_window_days must be greater than zero.")


@dataclass(frozen=True, slots=True)
class ExtractorsConfig:
    """Extractor-specific configuration."""

    git: GitExtractorConfig = field(default_factory=GitExtractorConfig)


@dataclass(frozen=True, slots=True)
class GraphStoreConfig:
    """Configuration for the graph storage adapter."""

    adapter: str = "memory"
    path: Path | None = None

    def __post_init__(self) -> None:
        valid_adapters = {"memory", "sqlite"}
        if self.adapter not in valid_adapters:
            joined = ", ".join(sorted(valid_adapters))
            raise ValueError(
                f"graph_store.adapter must be one of {joined}, got '{self.adapter}'."
            )


@dataclass(frozen=True, slots=True)
class StrataConfig:
    """Fully validated Strata configuration."""

    system: SystemConfig
    repositories: tuple[RepositoryConfig, ...]
    services: tuple[ServiceConfig, ...]
    teams: tuple[TeamConfig, ...]
    capabilities: tuple[CapabilityConfig, ...]
    incidents: tuple[IncidentSourceConfig, ...]
    agents: AgentsConfig
    config_path: Path
    extractors: ExtractorsConfig = field(default_factory=ExtractorsConfig)
    graph_store: GraphStoreConfig = field(default_factory=GraphStoreConfig)

    @property
    def config_dir(self) -> Path:
        """Return the directory that relative config paths resolve from."""

        return self.config_path.parent
