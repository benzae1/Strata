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
    CODE_EXTRACTOR_VERSION,
    CONFIG_EXTRACTOR_VERSION,
    FINGERPRINT_ALGORITHM,
    GIT_EXTRACTOR_VERSION,
    INCIDENT_EXTRACTOR_VERSION,
    PYTHON_AST_PARSER_VERSION,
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
from strata.extractors.sarif import SarifExtractor

__all__ = [
    "CODE_EXTRACTOR_VERSION",
    "CONFIG_EXTRACTOR_VERSION",
    "CodeStructureExtractor",
    "ConfigExtractor",
    "DiagnosticCollectingExtractor",
    "ExtractContext",
    "Extractor",
    "FINGERPRINT_ALGORITHM",
    "GIT_EXTRACTOR_VERSION",
    "GitRepositoryExtractor",
    "INCIDENT_EXTRACTOR_VERSION",
    "IncidentMetadataExtractor",
    "PYTHON_AST_PARSER_VERSION",
    "SarifExtractor",
    "WarningCollectingExtractor",
    "fingerprint_bytes",
    "fingerprint_config",
    "fingerprint_file",
    "fingerprint_git_state",
    "fingerprint_incident_source",
    "fingerprint_parser_input",
    "fingerprint_parts",
]
