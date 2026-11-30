"""Strict configuration models for Strata."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from strata.core._validation import require_non_empty_text, require_probability
from strata.llm.providers import PROVIDER_REGISTRY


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
    coverage: Path | None = None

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
class SecurityThresholdsConfig:
    """Threshold values for deterministic security candidate generation."""

    high_priority: float = 0.75
    candidate: float = 0.45

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "high_priority",
            require_probability(
                self.high_priority,
                field_name="agents.security.thresholds.high_priority",
            ),
        )
        object.__setattr__(
            self,
            "candidate",
            require_probability(
                self.candidate,
                field_name="agents.security.thresholds.candidate",
            ),
        )
        if self.candidate > self.high_priority:
            raise ValueError(
                "agents.security.thresholds.candidate must be less than or equal to high_priority."
            )


@dataclass(frozen=True, slots=True)
class SecurityWeightsConfig:
    """Transparent signal weights for deterministic security candidates."""

    sensitive_dependency: float = 0.30
    call_path: float = 0.25
    risky_change_surface: float = 0.20
    unsafe_import: float = 0.15
    risky_inheritance: float = 0.10

    def __post_init__(self) -> None:
        for field_name in (
            "sensitive_dependency",
            "call_path",
            "risky_change_surface",
            "unsafe_import",
            "risky_inheritance",
        ):
            value = getattr(self, field_name)
            object.__setattr__(
                self,
                field_name,
                require_probability(
                    value,
                    field_name=f"agents.security.weights.{field_name}",
                ),
            )


@dataclass(frozen=True, slots=True)
class LLMCacheConfig:
    """Content-addressed response cache, token budget, record mode, and audit log settings."""

    enabled: bool = False
    path: Path | None = None
    max_tokens_per_run: int | None = None
    record: bool = False
    record_path: Path | None = None
    audit_log_path: Path | None = None

    def __post_init__(self) -> None:
        if self.max_tokens_per_run is not None and self.max_tokens_per_run <= 0:
            raise ValueError("llm.cache.max_tokens_per_run must be greater than zero.")
        if self.record and self.record_path is None:
            raise ValueError("llm.cache.record_path is required when llm.cache.record is true.")


@dataclass(frozen=True, slots=True)
class LLMConfig:
    """Top-level LLM provider configuration."""

    enabled: bool = False
    provider: str = "anthropic"
    model: str | None = None
    base_url: str | None = None
    api_key_env: str | None = None
    max_output_tokens: int = 1024
    prompt_version: str | None = None
    cache: LLMCacheConfig = field(default_factory=LLMCacheConfig)

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "provider",
            require_non_empty_text(self.provider, field_name="llm.provider"),
        )
        if self.provider not in PROVIDER_REGISTRY:
            supported = ", ".join(sorted(PROVIDER_REGISTRY))
            raise ValueError(
                f"llm.provider must be one of {supported}, got '{self.provider}'."
            )
        if self.model is not None:
            object.__setattr__(
                self,
                "model",
                require_non_empty_text(self.model, field_name="llm.model"),
            )
        if self.base_url is not None:
            object.__setattr__(
                self,
                "base_url",
                require_non_empty_text(self.base_url, field_name="llm.base_url"),
            )
        if self.api_key_env is not None:
            object.__setattr__(
                self,
                "api_key_env",
                require_non_empty_text(self.api_key_env, field_name="llm.api_key_env"),
            )
        if self.prompt_version is not None:
            object.__setattr__(
                self,
                "prompt_version",
                require_non_empty_text(self.prompt_version, field_name="llm.prompt_version"),
            )
        if self.max_output_tokens <= 0:
            raise ValueError("llm.max_output_tokens must be greater than zero.")
        if self.enabled and self.model is None:
            raise ValueError("llm.model is required when llm.enabled is true.")
        if self.enabled and self.prompt_version is None:
            raise ValueError("llm.prompt_version is required when llm.enabled is true.")
        if self.enabled and self.provider == "local" and self.base_url is None:
            raise ValueError("llm.base_url is required when llm.provider is 'local'.")


@dataclass(frozen=True, slots=True)
class AgentLLMConfig:
    """Per-agent LLM enablement and override settings."""

    enabled: bool = False
    provider: str | None = None
    model: str | None = None
    confidence_cap: float = 0.6
    max_findings: int = 5

    def __post_init__(self) -> None:
        if self.provider is not None:
            object.__setattr__(
                self,
                "provider",
                require_non_empty_text(self.provider, field_name="agents.debt.llm.provider"),
            )
            if self.provider not in PROVIDER_REGISTRY:
                supported = ", ".join(sorted(PROVIDER_REGISTRY))
                raise ValueError(
                    "agents.debt.llm.provider must be one of "
                    f"{supported}, got '{self.provider}'."
                )
        if self.model is not None:
            object.__setattr__(
                self,
                "model",
                require_non_empty_text(self.model, field_name="agents.debt.llm.model"),
            )
        object.__setattr__(
            self,
            "confidence_cap",
            require_probability(self.confidence_cap, field_name="agents.debt.llm.confidence_cap"),
        )
        if self.max_findings <= 0:
            raise ValueError("agents.debt.llm.max_findings must be greater than zero.")


@dataclass(frozen=True, slots=True)
class DebtAgentConfig:
    """Configuration for the ownership-weighted debt agent."""

    enabled: bool
    thresholds: DebtThresholdsConfig
    weights: DebtWeightsConfig = field(default_factory=DebtWeightsConfig)
    llm: AgentLLMConfig = field(default_factory=AgentLLMConfig)


@dataclass(frozen=True, slots=True)
class SecurityAgentConfig:
    """Configuration for deterministic security candidate generation."""

    enabled: bool = False
    thresholds: SecurityThresholdsConfig = field(default_factory=SecurityThresholdsConfig)
    weights: SecurityWeightsConfig = field(default_factory=SecurityWeightsConfig)
    llm: AgentLLMConfig = field(default_factory=AgentLLMConfig)


@dataclass(frozen=True, slots=True)
class AgentsConfig:
    """Agent configuration map."""

    debt: DebtAgentConfig
    security: SecurityAgentConfig = field(default_factory=SecurityAgentConfig)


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
class SarifReportConfig:
    """One static-analysis report and the repository it describes."""

    repository: str
    path: Path

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "repository",
            require_non_empty_text(
                self.repository, field_name="extractors.sarif[].repository"
            ),
        )


@dataclass(frozen=True, slots=True)
class ExtractorsConfig:
    """Extractor-specific configuration."""

    git: GitExtractorConfig = field(default_factory=GitExtractorConfig)
    sarif: tuple[SarifReportConfig, ...] = ()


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
    llm: LLMConfig = field(default_factory=LLMConfig)
    extractors: ExtractorsConfig = field(default_factory=ExtractorsConfig)
    graph_store: GraphStoreConfig = field(default_factory=GraphStoreConfig)

    @property
    def config_dir(self) -> Path:
        """Return the directory that relative config paths resolve from."""

        return self.config_path.parent
