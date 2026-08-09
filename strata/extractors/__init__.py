"""Extractor interfaces and implementations."""

from strata.extractors.base import (
    DiagnosticCollectingExtractor,
    ExtractContext,
    Extractor,
    WarningCollectingExtractor,
)
from strata.extractors.code import CodeStructureExtractor
from strata.extractors.config import ConfigExtractor
from strata.extractors.fingerprints import (
    FINGERPRINT_ALGORITHM,
    fingerprint_bytes,
    fingerprint_config,
    fingerprint_file,
    fingerprint_git_state,
    fingerprint_incident_source,
    fingerprint_parser_input,
    fingerprint_parts,
)
from strata.extractors.git import GitRepositoryExtractor
from strata.extractors.incidents import IncidentMetadataExtractor

__all__ = [
    "CodeStructureExtractor",
    "ConfigExtractor",
    "DiagnosticCollectingExtractor",
    "ExtractContext",
    "Extractor",
    "FINGERPRINT_ALGORITHM",
    "GitRepositoryExtractor",
    "IncidentMetadataExtractor",
    "WarningCollectingExtractor",
    "fingerprint_bytes",
    "fingerprint_config",
    "fingerprint_file",
    "fingerprint_git_state",
    "fingerprint_incident_source",
    "fingerprint_parser_input",
    "fingerprint_parts",
]
