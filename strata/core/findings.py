"""Shared finding identifiers and request models for CLI/API boundaries."""

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class FindingReference:
    """A stable reference to a finding."""

    finding_id: str
