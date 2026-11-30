"""Identify unchanged ingestion inputs without reading or parsing source files."""

from __future__ import annotations

import shutil
import subprocess
import sys
from collections.abc import Sequence
from datetime import datetime
from pathlib import Path

from strata.extractors import (
    CodeStructureExtractor,
    ConfigExtractor,
    ExtractContext,
    Extractor,
    GitRepositoryExtractor,
    IncidentMetadataExtractor,
    SarifExtractor,
)
from strata.extractors.files import list_repository_files
from strata.extractors.fingerprints import fingerprint_parts

CHECKPOINT_SOURCE = "strata:ingestion-inputs:v1"
_BUILTIN_EXTRACTORS = (
    ConfigExtractor, GitRepositoryExtractor, CodeStructureExtractor,
    IncidentMetadataExtractor, SarifExtractor,
)


def input_fingerprint(context: ExtractContext, extractors: Sequence[Extractor]) -> str | None:
    # Custom extractors may depend on inputs the built-in inventory cannot see.
    if not all(type(extractor) in _BUILTIN_EXTRACTORS for extractor in extractors):
        return None

    config = context.config
    parts = [sys.version, repr(config)]
    parts.extend(f"{item.name}:{getattr(item, 'version', '1')}" for item in extractors)
    git_enabled = config.extractors.git.enabled and any(
        isinstance(item, GitRepositoryExtractor) for item in extractors
    )
    git = shutil.which("git")
    parts.append(git or "")
    try:
        for repository in config.repositories:
            path = repository.path
            if not path.is_dir():
                return None
            manifest = [
                _file_metadata(path / name) for name in list_repository_files(path)
            ]
            parts.append(fingerprint_parts(*manifest))
            if repository.coverage is not None:
                parts.append(_file_metadata(repository.coverage))
            if git_enabled:
                if git is None or (state := _git_input(git, path)) is None:
                    return None
                parts.append(state)
        parts.extend(_file_metadata(item.path) for item in config.incidents)
        parts.extend(_file_metadata(item.path) for item in config.extractors.sarif)
    except OSError:
        return None
    return fingerprint_parts(*parts)


def checkpoint_value(
    fingerprint: str | None, observed_at: datetime, extractors: Sequence[Extractor]
) -> str:
    if fingerprint is None:
        return "uncacheable"
    expiry = min(
        (
            item.history_expires_at.timestamp()
            for item in extractors
            if isinstance(item, GitRepositoryExtractor) and item.history_expires_at is not None
        ),
        default=float("inf"),
    )
    return f"{fingerprint}|{observed_at.timestamp()}|{expiry}"


def matches_checkpoint(
    checkpoint: str | None, fingerprint: str | None, observed_at: datetime
) -> bool:
    if checkpoint is None or fingerprint is None:
        return False
    previous, _, validity = checkpoint.partition("|")
    return (
        previous == fingerprint
        and bool(validity)
        and _is_current(validity, observed_at.timestamp())
    )


def _is_current(validity: str, timestamp: float) -> bool:
    try:
        start, expires = map(float, validity.split("|"))
        return start <= timestamp < expires
    except ValueError:
        return False


def _file_metadata(path: Path) -> str:
    stat = path.stat()
    return repr((path, stat.st_dev, stat.st_ino, stat.st_mode, stat.st_size,
                 stat.st_mtime_ns, stat.st_ctime_ns))


def _git_input(git: str, path: Path) -> str | None:
    head = subprocess.run(
        [git, "-C", str(path), "rev-parse", "--verify", "--quiet", "HEAD"],
        capture_output=True, check=False, text=True,
    )
    if head.returncode not in (0, 1):
        return None
    state = subprocess.run(
        [git, "-C", str(path), "rev-parse", "--path-format=absolute",
         "--show-toplevel", "--git-path", "shallow", "--git-path", "info/grafts",
         "--git-path", "config", "--git-path", "packed-refs", "--git-path", "refs/replace"],
        capture_output=True, check=False, text=True,
    )
    if state.returncode != 0:
        return None
    lines = state.stdout.splitlines()
    if len(lines) != 6:
        return None
    root, *metadata = lines
    paths = [Path(root) / ".mailmap", *(Path(item) for item in metadata)]
    # Replacing an object's commit can alter history without changing HEAD.
    if paths[-1].is_dir():
        return None
    return fingerprint_parts(
        head.stdout.strip(),
        *(_file_metadata(item) if item.exists() else str(item) for item in paths),
    )
