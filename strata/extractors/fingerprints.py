"""Stable fingerprints used by incremental extractor checkpoints."""

from __future__ import annotations

from hashlib import sha256
from pathlib import Path

FINGERPRINT_ALGORITHM = "sha256"


def fingerprint_bytes(content: bytes) -> str:
    """Return a stable SHA-256 fingerprint for raw content."""

    return sha256(content).hexdigest()


def fingerprint_file(path: Path) -> str:
    """Return a content fingerprint for a file."""

    return fingerprint_bytes(path.read_bytes())


def fingerprint_config(path: Path) -> str:
    """Return the content fingerprint for a Strata config source."""

    return fingerprint_file(path)


def fingerprint_incident_source(path: Path) -> str:
    """Return the content fingerprint for an incident metadata source."""

    return fingerprint_file(path)


def fingerprint_git_state(
    *,
    head_sha: str,
    churn_window_days: int,
) -> str:
    """Fingerprint the Git state relevant to extraction.

    Git incremental ingestion depends on both the repository HEAD and the
    configured history window.
    """

    return fingerprint_parts(
        "git",
        head_sha.strip().lower(),
        str(churn_window_days),
    )


def fingerprint_parser_input(
    path: Path,
    *,
    parser_version: str,
) -> str:
    """Fingerprint file content together with the parser version."""

    return fingerprint_parts(
        "parser",
        parser_version,
        fingerprint_file(path),
    )


def fingerprint_parts(*parts: str) -> str:
    """Return an unambiguous fingerprint for ordered string components."""

    digest = sha256()

    for part in parts:
        encoded = part.encode("utf-8")
        digest.update(len(encoded).to_bytes(8, byteorder="big"))
        digest.update(encoded)

    return digest.hexdigest()
