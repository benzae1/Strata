"""Stable fingerprints used by incremental extractor checkpoints."""

from __future__ import annotations

from hashlib import sha256
from pathlib import Path

FINGERPRINT_ALGORITHM = "sha256"

CODE_EXTRACTOR_VERSION = "1"
CONFIG_EXTRACTOR_VERSION = "1"
GIT_EXTRACTOR_VERSION = "1"
INCIDENT_EXTRACTOR_VERSION = "1"

PYTHON_AST_PARSER_VERSION = "1"


def fingerprint_bytes(content: bytes) -> str:
    """Return a stable SHA-256 fingerprint for raw content."""

    return sha256(content).hexdigest()


def fingerprint_file(path: Path) -> str:
    """Return a content fingerprint for a file."""

    return fingerprint_bytes(path.read_bytes())


def fingerprint_config(
    path: Path,
    *,
    extractor_version: str = CONFIG_EXTRACTOR_VERSION,
) -> str:
    """Fingerprint a Strata config source and extractor version."""

    return fingerprint_parts(
        "config",
        extractor_version,
        fingerprint_file(path),
    )


def fingerprint_incident_source(
    path: Path,
    *,
    extractor_version: str = INCIDENT_EXTRACTOR_VERSION,
) -> str:
    """Fingerprint incident source content and extractor version."""

    return fingerprint_parts(
        "incident",
        extractor_version,
        fingerprint_file(path),
    )


def fingerprint_git_state(
    *,
    head_sha: str,
    churn_window_days: int,
    extractor_version: str = GIT_EXTRACTOR_VERSION,
) -> str:
    """Fingerprint the Git state relevant to extraction.

    Git incremental ingestion depends on the repository HEAD, configured
    history window, and extractor version.
    """

    return fingerprint_parts(
        "git",
        extractor_version,
        head_sha.strip().lower(),
        str(churn_window_days),
    )


def fingerprint_parser_input(
    path: Path,
    *,
    parser_version: str = PYTHON_AST_PARSER_VERSION,
    extractor_version: str = CODE_EXTRACTOR_VERSION,
) -> str:
    """Fingerprint file content together with parser and extractor versions."""

    return fingerprint_parts(
        "parser",
        extractor_version,
        parser_version,
        fingerprint_file(path),
    )


def fingerprint_parts(*parts: str) -> str:
    """Return an unambiguous fingerprint for ordered string components."""

    digest = sha256()

    for part in parts:
        encoded = part.encode("utf-8")
        digest.update(
            len(encoded).to_bytes(
                8,
                byteorder="big",
            )
        )
        digest.update(encoded)

    return digest.hexdigest()
