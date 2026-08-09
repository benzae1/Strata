"""Common extractor interfaces for Strata."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Protocol

from strata.config.models import StrataConfig
from strata.core._validation import require_non_empty_text
from strata.core.events import CanonicalEvent
from strata.diagnostics.models import Diagnostic


@dataclass(frozen=True, slots=True)
class ExtractContext:
    """Context shared by extractors during a single extraction pass."""

    config: StrataConfig
    observed_at: datetime = field(
        default_factory=lambda: datetime.fromtimestamp(0, UTC))
    source_name: str = "config"

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "source_name",
            require_non_empty_text(self.source_name, field_name="source_name"),
        )


class Extractor(Protocol):
    """Shared protocol for extractors that emit canonical events."""

    name: str

    def extract(self, context: ExtractContext) -> list[CanonicalEvent]:
        """Extract canonical events from the provided context."""


class DiagnosticCollectingExtractor(Extractor, Protocol):
    """Extension for extractors that expose structured diagnostics."""

    @property
    def diagnostics(self) -> tuple[Diagnostic, ...]:
        """Return structured diagnostics from the last extraction run."""


class WarningCollectingExtractor(DiagnosticCollectingExtractor, Protocol):
    """Optional extension for extractors that accumulate warnings."""

    @property
    def warnings(self) -> tuple[str, ...]:
        """Return non-fatal extraction warnings from the last run."""
