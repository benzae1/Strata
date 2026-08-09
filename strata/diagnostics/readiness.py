"""Readiness checks for Strata runtime dependencies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path

from strata.config import ConfigError, load_config
from strata.llm.client import LLMClient, LLMRequest
from strata.llm.factory import build_llm_client


class ReadinessStatus(StrEnum):
    """Outcome of one readiness check."""

    READY = "ready"
    SKIPPED = "skipped"
    FAILED = "failed"


@dataclass(frozen=True, slots=True)
class ReadinessCheck:
    """Result of one readiness check."""

    name: str
    status: ReadinessStatus
    message: str

    @property
    def ready(self) -> bool:
        """Return whether this check permits the application to proceed."""

        return self.status is not ReadinessStatus.FAILED


@dataclass(frozen=True, slots=True)
class ReadinessReport:
    """Collection of readiness check results."""

    checks: tuple[ReadinessCheck, ...]

    @property
    def ready(self) -> bool:
        """Return whether all required checks passed."""

        return all(check.ready for check in self.checks)

    def get(self, name: str) -> ReadinessCheck | None:
        """Return a readiness check by name."""

        for check in self.checks:
            if check.name == name:
                return check

        return None


def check_readiness(
    config_path: Path,
    *,
    check_llm: bool = False,
    llm_client: LLMClient | None = None,
) -> ReadinessReport:
    """Check configuration and optionally verify LLM connectivity."""

    try:
        config = load_config(config_path)
    except (ConfigError, OSError):
        return ReadinessReport(
            checks=(
                ReadinessCheck(
                    name="config",
                    status=ReadinessStatus.FAILED,
                    message="Configuration is invalid or unreadable.",
                ),
            )
        )

    checks: list[ReadinessCheck] = [
        ReadinessCheck(
            name="config",
            status=ReadinessStatus.READY,
            message="Configuration loaded successfully.",
        )
    ]

    if not check_llm:
        checks.append(
            ReadinessCheck(
                name="llm",
                status=ReadinessStatus.SKIPPED,
                message="LLM connectivity check was not requested.",
            )
        )
        return ReadinessReport(checks=tuple(checks))

    if not config.llm.enabled:
        checks.append(
            ReadinessCheck(
                name="llm",
                status=ReadinessStatus.SKIPPED,
                message="LLM is disabled in configuration.",
            )
        )
        return ReadinessReport(checks=tuple(checks))

    if config.llm.model is None or config.llm.prompt_version is None:
        checks.append(
            ReadinessCheck(
                name="llm",
                status=ReadinessStatus.FAILED,
                message="LLM configuration is incomplete.",
            )
        )
        return ReadinessReport(checks=tuple(checks))

    try:
        client = llm_client or build_llm_client(config.llm)

        if client is None:
            checks.append(
                ReadinessCheck(
                    name="llm",
                    status=ReadinessStatus.FAILED,
                    message="LLM client could not be created.",
                )
            )
            return ReadinessReport(checks=tuple(checks))

        request = LLMRequest(
            system_prompt="Return a short readiness acknowledgement.",
            user_content="Strata readiness check.",
            model_id=config.llm.model,
            max_tokens=1,
            prompt_version=config.llm.prompt_version,
        )

        client.complete(request)

    except Exception as exc:  # noqa: BLE001
        checks.append(
            ReadinessCheck(
                name="llm",
                status=ReadinessStatus.FAILED,
                message=(
                    "LLM connectivity check failed "
                    f"({type(exc).__name__})."
                ),
            )
        )
    else:
        checks.append(
            ReadinessCheck(
                name="llm",
                status=ReadinessStatus.READY,
                message="LLM connectivity check succeeded.",
            )
        )

    return ReadinessReport(checks=tuple(checks))
