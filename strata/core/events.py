"""Canonical event contracts shared between extractors and graph projectors."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime

from strata.core._validation import require_non_empty_text


@dataclass(frozen=True, slots=True)
class CanonicalEvent:
    """A normalized event emitted by an extractor."""

    event_type: str
    source_name: str
    subject_id: str
    observed_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    attributes: dict[str, str] = field(default_factory=dict)

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "event_type",
            require_non_empty_text(self.event_type, field_name="event_type"),
        )
        object.__setattr__(
            self,
            "source_name",
            require_non_empty_text(self.source_name, field_name="source_name"),
        )
        object.__setattr__(
            self,
            "subject_id",
            require_non_empty_text(self.subject_id, field_name="subject_id"),
        )
