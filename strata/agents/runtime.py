"""Shared helpers for constructing and running named Strata agents."""

from __future__ import annotations

from dataclasses import dataclass, replace

from strata.agents.debt import OwnershipWeightedDebtAgent
from strata.agents.hybrid import HybridAgent
from strata.agents.security import DeterministicSecurityCandidateAgent
from strata.config.models import AgentsConfig, DebtAgentConfig, SecurityAgentConfig, StrataConfig
from strata.core.findings import Finding
from strata.diagnostics.models import Diagnostic, DiagnosticSeverity
from strata.graph.store import GraphStore
from strata.llm.factory import build_llm_client

_HYBRID_AGENT_CLASSES: dict[str, type[HybridAgent]] = {
    OwnershipWeightedDebtAgent.name: OwnershipWeightedDebtAgent,
    DeterministicSecurityCandidateAgent.name: DeterministicSecurityCandidateAgent,
}


def supported_agent_names() -> tuple[str, ...]:
    """Return the stable registered agent names."""

    return tuple(sorted(_HYBRID_AGENT_CLASSES))


def get_agent_class(agent_name: str) -> type[HybridAgent]:
    """Return the registered agent class or raise a clear error."""

    try:
        return _HYBRID_AGENT_CLASSES[agent_name]
    except KeyError as exc:
        supported = ", ".join(supported_agent_names())
        raise ValueError(
            f"Unsupported agent: {agent_name}. Supported agents: {supported}."
        ) from exc


@dataclass(frozen=True, slots=True)
class AgentOutcome:
    """Findings plus the diagnostics that explain how they were produced."""

    findings: tuple[Finding, ...]
    diagnostics: tuple[Diagnostic, ...] = ()

    @property
    def degraded(self) -> bool:
        """Return whether a requested phase failed and deterministic output was used."""

        return any(item.severity is DiagnosticSeverity.ERROR for item in self.diagnostics)


def run_named_agent(
    agent_name: str,
    *,
    graph_store: GraphStore,
    config: StrataConfig,
    use_llm: bool | None = None,
) -> tuple[Finding, ...]:
    """Run a registered agent and return only its findings."""

    return run_agent_with_diagnostics(
        agent_name, graph_store=graph_store, config=config, use_llm=use_llm
    ).findings


def run_agent_with_diagnostics(
    agent_name: str,
    *,
    graph_store: GraphStore,
    config: StrataConfig,
    use_llm: bool | None = None,
) -> AgentOutcome:
    """Instantiate and run a registered hybrid agent with optional LLM override."""

    agent_class = get_agent_class(agent_name)
    effective_config = _effective_config_for_agent(config, agent_name=agent_name, use_llm=use_llm)
    llm_client = (
        build_llm_client(effective_config.llm)
        if _should_build_llm(use_llm, effective_config, agent_name)
        else None
    )
    agent = agent_class(llm=llm_client)
    findings = agent.run(graph_store=graph_store, config=effective_config)
    return AgentOutcome(findings=findings, diagnostics=agent.diagnostics)


def _should_build_llm(use_llm: bool | None, config: StrataConfig, agent_name: str) -> bool:
    if use_llm is False:
        return False
    if use_llm is True:
        return True
    return getattr(config.agents, agent_name).llm.enabled and config.llm.enabled


def _effective_config_for_agent(
    config: StrataConfig,
    *,
    agent_name: str,
    use_llm: bool | None,
) -> StrataConfig:
    if use_llm is None:
        return config
    if use_llm is False:
        return _replace_agent_llm_enabled(config, agent_name=agent_name, enabled=False)
    return _replace_agent_llm_enabled(
        replace(config, llm=replace(config.llm, enabled=True)),
        agent_name=agent_name,
        enabled=True,
    )


def _replace_agent_llm_enabled(
    config: StrataConfig,
    *,
    agent_name: str,
    enabled: bool,
) -> StrataConfig:
    debt = config.agents.debt
    security = config.agents.security
    if agent_name == OwnershipWeightedDebtAgent.name:
        debt = _replace_agent_llm_config(debt, enabled=enabled)
    elif agent_name == DeterministicSecurityCandidateAgent.name:
        security = _replace_security_llm_config(security, enabled=enabled)
    return replace(
        config,
        agents=AgentsConfig(
            debt=debt,
            security=security,
        ),
    )


def _replace_agent_llm_config(config: DebtAgentConfig, *, enabled: bool) -> DebtAgentConfig:
    return replace(config, llm=replace(config.llm, enabled=enabled))


def _replace_security_llm_config(
    config: SecurityAgentConfig, *, enabled: bool
) -> SecurityAgentConfig:
    return replace(config, llm=replace(config.llm, enabled=enabled))
