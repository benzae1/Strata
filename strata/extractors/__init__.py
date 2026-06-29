"""Extractor interfaces and implementations."""

from strata.extractors.base import ExtractContext, Extractor, WarningCollectingExtractor
from strata.extractors.config import ConfigExtractor
from strata.extractors.git import GitRepositoryExtractor

__all__ = [
    "ConfigExtractor",
    "ExtractContext",
    "Extractor",
    "GitRepositoryExtractor",
    "WarningCollectingExtractor",
]
