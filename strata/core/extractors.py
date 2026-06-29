"""Extractor result contracts."""

from __future__ import annotations

from dataclasses import dataclass, field

from strata.core._validation import require_non_empty_text
from strata.core.events import CanonicalEvent


@dataclass(frozen=True, slots=True)
class ExtractorResult:
    """The result of running an extractor over a single source."""

    extractor_name: str
    source_name: str
    events: tuple[CanonicalEvent, ...] = field(default_factory=tuple)
    warnings: tuple[str, ...] = field(default_factory=tuple)

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "extractor_name",
            require_non_empty_text(self.extractor_name, field_name="extractor_name"),
        )
        object.__setattr__(
            self,
            "source_name",
            require_non_empty_text(self.source_name, field_name="source_name"),
        )
        object.__setattr__(
            self,
            "warnings",
            tuple(
                require_non_empty_text(warning, field_name="warnings[]")
                for warning in self.warnings
            ),
        )
