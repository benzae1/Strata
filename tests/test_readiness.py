"""Tests for D-owned readiness primitives."""

from __future__ import annotations

from pathlib import Path

from strata.diagnostics.readiness import (
    ReadinessStatus,
    check_readiness,
)
from strata.llm.client import (
    LLMRequest,
    LLMResponse,
    LLMTokenUsage,
)


class _RecordingLLMClient:
    def __init__(self) -> None:
        self.calls = 0

    def complete(
        self,
        request: LLMRequest,
    ) -> LLMResponse:
        self.calls += 1

        return LLMResponse(
            text="OK",
            model_id=request.model_id,
            token_usage=LLMTokenUsage(
                input_tokens=0,
                output_tokens=0,
                total_tokens=0,
            ),
        )


class _FailingLLMClient:
    def complete(
        self,
        request: LLMRequest,
    ) -> LLMResponse:
        raise RuntimeError(
            f"secret-provider-value-for-{request.model_id}"
        )


def _write_config(
    tmp_path: Path,
    *,
    llm_enabled: bool = False,
) -> Path:
    config_path = tmp_path / "strata.yml"

    llm_block = ""

    if llm_enabled:
        llm_block = """
llm:
  enabled: true
  provider: openai
  model: gpt-5-mini
  prompt_version: readiness-v1
  max_output_tokens: 32
"""

    config_path.write_text(
        f"""
system:
  name: readiness-test

repositories:
  - name: example-repository
    path: {tmp_path.as_posix()}
    service: example-service

services:
  - id: example-service
    name: Example Service
    owns:
      team: example-team

teams:
  - id: example-team
    name: Example Team

capabilities:
  - id: example-capability
    name: Example Capability
    implemented_by:
      - example-service

incidents:
  - path: {tmp_path.joinpath("incidents.json").as_posix()}

agents:
  debt:
    enabled: true
    thresholds:
      high_risk: 0.75
      medium_risk: 0.5
{llm_block}
""".strip()
        + "\n",
        encoding="utf-8",
    )

    return config_path


def test_valid_config_is_ready(
    tmp_path: Path,
) -> None:
    report = check_readiness(
        _write_config(tmp_path)
    )

    assert report.ready is True

    config_check = report.get("config")

    assert config_check is not None
    assert config_check.status is ReadinessStatus.READY


def test_invalid_config_fails_readiness(
    tmp_path: Path,
) -> None:
    config_path = tmp_path / "invalid.yml"
    config_path.write_text(
        "system: []\n",
        encoding="utf-8",
    )

    report = check_readiness(config_path)

    assert report.ready is False

    config_check = report.get("config")

    assert config_check is not None
    assert config_check.status is ReadinessStatus.FAILED


def test_llm_is_not_contacted_unless_requested(
    tmp_path: Path,
) -> None:
    client = _RecordingLLMClient()

    report = check_readiness(
        _write_config(
            tmp_path,
            llm_enabled=True,
        ),
        llm_client=client,
    )

    assert report.ready is True
    assert client.calls == 0

    llm_check = report.get("llm")

    assert llm_check is not None
    assert llm_check.status is ReadinessStatus.SKIPPED


def test_disabled_llm_does_not_fail_readiness(
    tmp_path: Path,
) -> None:
    client = _RecordingLLMClient()

    report = check_readiness(
        _write_config(tmp_path),
        check_llm=True,
        llm_client=client,
    )

    assert report.ready is True
    assert client.calls == 0

    llm_check = report.get("llm")

    assert llm_check is not None
    assert llm_check.status is ReadinessStatus.SKIPPED


def test_enabled_llm_can_be_checked_explicitly(
    tmp_path: Path,
) -> None:
    client = _RecordingLLMClient()

    report = check_readiness(
        _write_config(
            tmp_path,
            llm_enabled=True,
        ),
        check_llm=True,
        llm_client=client,
    )

    assert report.ready is True
    assert client.calls == 1

    llm_check = report.get("llm")

    assert llm_check is not None
    assert llm_check.status is ReadinessStatus.READY


def test_llm_failure_becomes_safe_failed_result(
    tmp_path: Path,
) -> None:
    report = check_readiness(
        _write_config(
            tmp_path,
            llm_enabled=True,
        ),
        check_llm=True,
        llm_client=_FailingLLMClient(),
    )

    assert report.ready is False

    llm_check = report.get("llm")

    assert llm_check is not None
    assert llm_check.status is ReadinessStatus.FAILED
    assert "secret-provider-value" not in llm_check.message
    assert "RuntimeError" in llm_check.message
