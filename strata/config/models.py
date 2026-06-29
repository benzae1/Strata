"""Configuration models for future ingestion and agent execution."""

from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True, slots=True)
class ConfigPath:
    """Represents a user-provided configuration file path."""

    path: Path
