"""Extractor interfaces and implementations."""

from strata.extractors.base import (
    DiagnosticCollectingExtractor,
    ExtractContext,
    Extractor,
    WarningCollectingExtractor,
)
from strata.extractors.code import CodeStructureExtractor
from strata.extractors.config import ConfigExtractor
from strata.extractors.git import GitRepositoryExtractor
from strata.extractors.incidents import IncidentMetadataExtractor

__all__ = [
    "CodeStructureExtractor",
    "ConfigExtractor",
    "DiagnosticCollectingExtractor",
    "ExtractContext",
    "Extractor",
    "GitRepositoryExtractor",
    "IncidentMetadataExtractor",
    "WarningCollectingExtractor",
]
