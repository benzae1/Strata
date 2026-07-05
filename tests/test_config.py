"""Tests for Strata configuration loading and validation."""

from __future__ import annotations

from pathlib import Path

import pytest

from strata.config import DEFAULT_CONFIG_YAML, ConfigError, LLMConfig, load_config
from strata.llm.fake import FakeLLMClient
from strata.llm.factory import build_llm_client
from strata.llm.providers import AnthropicClient, LocalOpenAIClient, OpenAIClient


def test_valid_config_parses_successfully(tmp_path: Path) -> None:
    config_path = tmp_path / "strata.yml"
    config_path.write_text(DEFAULT_CONFIG_YAML, encoding="utf-8")

    loaded = load_config(config_path)

    assert loaded.system.name == "demo-commerce"
    assert loaded.repositories[0].path == (tmp_path / "billing-service").resolve()
    assert loaded.incidents[0].path == (tmp_path / "incidents.json").resolve()
    assert loaded.agents.debt.thresholds.high_risk == 0.75
    assert loaded.extractors.git.churn_window_days == 90
    assert loaded.llm.enabled is False
    assert loaded.agents.debt.llm.enabled is False
    assert loaded.agents.security.enabled is False


def test_invalid_config_produces_clear_validation_error(tmp_path: Path) -> None:
    config_path = tmp_path / "strata.yml"
    config_path.write_text(
        (
            "system: []\n"
            "repositories: []\n"
            "services: []\n"
            "teams: []\n"
            "capabilities: []\n"
            "incidents: []\n"
            "agents: {}\n"
        ),
        encoding="utf-8",
    )

    with pytest.raises(ConfigError, match="system must be a mapping"):
        load_config(config_path)


def test_duplicate_ids_are_rejected(tmp_path: Path) -> None:
    config_path = tmp_path / "strata.yml"
    config_path.write_text(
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

teams:
  - id: payments
    name: Payments Team
  - id: payments
    name: Payments Backup Team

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
""".strip()
        + "\n",
        encoding="utf-8",
    )

    with pytest.raises(ConfigError, match="Duplicate value 'payments' found for teams\\[\\]\\.id"):
        load_config(config_path)


def test_missing_referenced_services_or_teams_are_rejected(tmp_path: Path) -> None:
    config_path = tmp_path / "strata.yml"
    invalid = DEFAULT_CONFIG_YAML.replace("team: payments", "team: platform", 1)
    config_path.write_text(invalid, encoding="utf-8")

    with pytest.raises(ConfigError, match="references unknown team 'platform'"):
        load_config(config_path)


def test_relative_paths_resolve_from_config_location(tmp_path: Path) -> None:
    nested_dir = tmp_path / "config"
    nested_dir.mkdir()
    config_path = nested_dir / "strata.yml"
    config_path.write_text(DEFAULT_CONFIG_YAML, encoding="utf-8")

    loaded = load_config(config_path)

    assert loaded.repositories[0].path == (nested_dir / "billing-service").resolve()
    assert loaded.incidents[0].path == (nested_dir / "incidents.json").resolve()


@pytest.mark.parametrize(
    ("provider", "extra_block"),
    [
        (
            "anthropic",
            "  api_key_env: STRATA_ANTHROPIC_KEY\n",
        ),
        (
            "openai",
            "  api_key_env: STRATA_OPENAI_KEY\n",
        ),
        (
            "local",
            "  base_url: http://localhost:11434/v1\n",
        ),
    ],
)
def test_llm_config_parses_for_each_provider(
    tmp_path: Path,
    provider: str,
    extra_block: str,
) -> None:
    config_path = tmp_path / "strata.yml"
    config_path.write_text(
        DEFAULT_CONFIG_YAML
        + (
            "\nllm:\n"
            "  enabled: true\n"
            f"  provider: {provider}\n"
            "  model: selected-model\n"
            f"{extra_block}"
            "  prompt_version: 2025-07-debt-enrich-v1\n"
        ),
        encoding="utf-8",
    )

    loaded = load_config(config_path)

    assert loaded.llm.enabled is True
    assert loaded.llm.provider == provider
    assert loaded.llm.model == "selected-model"
    assert loaded.llm.prompt_version == "2025-07-debt-enrich-v1"


def test_agent_llm_block_parses_with_overrides(tmp_path: Path) -> None:
    config_path = tmp_path / "strata.yml"
    config_path.write_text(
        _config_with_blocks(
            llm_block=(
                "llm:\n"
                "  enabled: true\n"
                "  provider: anthropic\n"
                "  model: claude-sonnet-4-6\n"
                "  prompt_version: 2025-07-debt-enrich-v1\n"
            ),
            debt_llm_block=(
                "    llm:\n"
                "      enabled: true\n"
                "      provider: openai\n"
                "      model: gpt-5-mini\n"
                "      confidence_cap: 0.55\n"
                "      max_findings: 3\n"
            ),
        ),
        encoding="utf-8",
    )

    loaded = load_config(config_path)

    assert loaded.agents.debt.llm.enabled is True
    assert loaded.agents.debt.llm.provider == "openai"
    assert loaded.agents.debt.llm.model == "gpt-5-mini"
    assert loaded.agents.debt.llm.confidence_cap == pytest.approx(0.55)
    assert loaded.agents.debt.llm.max_findings == 3


def test_security_agent_block_parses_with_thresholds_and_weights(tmp_path: Path) -> None:
    config_path = tmp_path / "strata.yml"
    config_path.write_text(
        DEFAULT_CONFIG_YAML
        + (
            "\nagents:\n"
            "  debt:\n"
            "    enabled: true\n"
            "    thresholds:\n"
            "      high_risk: 0.75\n"
            "      medium_risk: 0.5\n"
            "  security:\n"
            "    enabled: true\n"
            "    thresholds:\n"
            "      high_priority: 0.80\n"
            "      candidate: 0.55\n"
            "    weights:\n"
            "      sensitive_dependency: 0.35\n"
            "      call_path: 0.25\n"
            "      risky_change_surface: 0.15\n"
            "      unsafe_import: 0.15\n"
            "      risky_inheritance: 0.10\n"
        ),
        encoding="utf-8",
    )

    loaded = load_config(config_path)

    assert loaded.agents.security.enabled is True
    assert loaded.agents.security.thresholds.high_priority == pytest.approx(0.80)
    assert loaded.agents.security.thresholds.candidate == pytest.approx(0.55)
    assert loaded.agents.security.weights.sensitive_dependency == pytest.approx(0.35)
    assert loaded.agents.security.weights.call_path == pytest.approx(0.25)


def test_unknown_llm_provider_is_rejected(tmp_path: Path) -> None:
    config_path = tmp_path / "strata.yml"
    config_path.write_text(
        DEFAULT_CONFIG_YAML
        + (
            "\nllm:\n"
            "  enabled: true\n"
            "  provider: mystery\n"
            "  model: unknown-model\n"
            "  prompt_version: 2025-07-test\n"
        ),
        encoding="utf-8",
    )

    with pytest.raises(ConfigError, match="llm.provider must be one of"):
        load_config(config_path)


def test_local_llm_requires_base_url(tmp_path: Path) -> None:
    config_path = tmp_path / "strata.yml"
    config_path.write_text(
        DEFAULT_CONFIG_YAML
        + (
            "\nllm:\n"
            "  enabled: true\n"
            "  provider: local\n"
            "  model: llama3.1:8b\n"
            "  prompt_version: 2025-07-test\n"
        ),
        encoding="utf-8",
    )

    with pytest.raises(ConfigError, match="llm.base_url is required"):
        load_config(config_path)


def test_agent_llm_confidence_cap_must_be_probability(tmp_path: Path) -> None:
    config_path = tmp_path / "strata.yml"
    config_path.write_text(
        _config_with_blocks(
            debt_llm_block=(
                "    llm:\n"
                "      enabled: true\n"
                "      confidence_cap: 1.5\n"
            )
        ),
        encoding="utf-8",
    )

    with pytest.raises(ConfigError, match="agents.debt.llm.confidence_cap must be between 0.0 and 1.0"):
        load_config(config_path)


def test_build_llm_client_returns_none_when_disabled() -> None:
    client = build_llm_client(LLMConfig())

    assert client is None


@pytest.mark.parametrize(
    ("config", "expected_type"),
    [
        (
            LLMConfig(
                enabled=True,
                provider="anthropic",
                model="claude-sonnet-4-6",
                prompt_version="2025-07-test",
            ),
            AnthropicClient,
        ),
        (
            LLMConfig(
                enabled=True,
                provider="openai",
                model="gpt-5-mini",
                prompt_version="2025-07-test",
            ),
            OpenAIClient,
        ),
        (
            LLMConfig(
                enabled=True,
                provider="local",
                model="llama3.1:8b",
                base_url="http://localhost:11434/v1",
                prompt_version="2025-07-test",
            ),
            LocalOpenAIClient,
        ),
    ],
)
def test_build_llm_client_selects_provider(
    config: LLMConfig,
    expected_type: type[object],
) -> None:
    client = build_llm_client(config)

    assert isinstance(client, expected_type)


def test_build_llm_client_returns_injected_client() -> None:
    fake_client = FakeLLMClient()

    client = build_llm_client(LLMConfig(), injected_client=fake_client)

    assert client is fake_client


def _config_with_blocks(*, llm_block: str = "", debt_llm_block: str = "") -> str:
    return (
        "system:\n"
        "  name: demo-commerce\n"
        "\n"
        "repositories:\n"
        "  - name: billing-service\n"
        "    path: ./billing-service\n"
        "    service: billing\n"
        "\n"
        "services:\n"
        "  - id: billing\n"
        "    name: Billing Service\n"
        "    owns:\n"
        "      team: payments\n"
        "    depends_on:\n"
        "      - postgres-billing\n"
        "      - kafka-payments\n"
        "\n"
        "teams:\n"
        "  - id: payments\n"
        "    name: Payments Team\n"
        "    members:\n"
        "      - alice@example.com\n"
        "      - bob@example.com\n"
        "\n"
        "capabilities:\n"
        "  - id: payments\n"
        "    name: Payments\n"
        "    implemented_by:\n"
        "      - billing\n"
        "\n"
        "incidents:\n"
        "  - path: ./incidents.json\n"
        "\n"
        f"{llm_block}"
        "agents:\n"
        "  debt:\n"
        "    enabled: true\n"
        "    thresholds:\n"
        "      high_risk: 0.75\n"
        "      medium_risk: 0.5\n"
        "    weights:\n"
        "      complexity: 0.25\n"
        "      churn: 0.25\n"
        "      ownership_risk: 0.20\n"
        "      test_gap: 0.15\n"
        "      incident: 0.15\n"
        f"{debt_llm_block}"
        "\n"
        "extractors:\n"
        "  git:\n"
        "    enabled: true\n"
        "    churn_window_days: 90\n"
        "    strict_paths: false\n"
    )
