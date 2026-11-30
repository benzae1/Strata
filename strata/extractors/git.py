"""Extractor for local Git repositories declared in Strata config."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
from collections import Counter
from datetime import datetime, timedelta
from pathlib import Path

from strata.core.events import CanonicalEvent
from strata.core.ids import commit_id, engineer_id, file_id, repo_id
from strata.diagnostics.models import Diagnostic, DiagnosticSeverity
from strata.extractors.base import ExtractContext
from strata.extractors.files import list_repository_files

_RECORD = "\x1e"
_FIELD = "\x1f"
_HEADER_END = "\x1d"


class GitRepositoryExtractor:
    """Emit canonical Git events from configured local repositories."""

    name = "git"
    version = "2"

    def __init__(self) -> None:
        self._warnings: tuple[str, ...] = ()
        self._diagnostics: tuple[Diagnostic, ...] = ()
        self._failed_repository_ids: frozenset[str] = frozenset()
        self.history_expires_at: datetime | None = None

    @property
    def failed_repository_ids(self) -> frozenset[str]:
        """Return repositories that could not be read during the last extraction."""

        return self._failed_repository_ids

    @property
    def warnings(self) -> tuple[str, ...]:
        """Return non-fatal warnings collected during the last extraction."""

        return self._warnings

    @property
    def diagnostics(self) -> tuple[Diagnostic, ...]:
        """Return structured diagnostics collected during the last extraction."""

        return self._diagnostics

    def extract(self, context: ExtractContext) -> list[CanonicalEvent]:
        self.history_expires_at = None
        if not context.config.extractors.git.enabled:
            self._warnings = ()
            self._diagnostics = ()
            self._failed_repository_ids = frozenset()
            return []

        if shutil.which("git") is None:
            raise RuntimeError(
                "Git CLI is required for GitRepositoryExtractor but was not found."
            )

        warnings: list[str] = []
        diagnostics: list[Diagnostic] = []
        events: list[CanonicalEvent] = []
        failed_repository_ids: set[str] = set()

        strict_paths = context.config.extractors.git.strict_paths
        since_cutoff = context.observed_at - timedelta(
            days=context.config.extractors.git.churn_window_days
        )

        for repository in context.config.repositories:
            repo_path = repository.path
            repository_ref = repo_id(repository.name)

            if not repo_path.is_dir():
                message = f"Repository path does not exist: {repo_path}"

                if strict_paths:
                    raise FileNotFoundError(message)

                failed_repository_ids.add(repository_ref)
                warnings.append(message)
                diagnostics.append(
                    Diagnostic(
                        code="extractor.git.repository_missing",
                        severity=DiagnosticSeverity.WARNING,
                        component=self.name,
                        message=message,
                        context={
                            "repository": repository.name,
                            "path": str(repo_path),
                        },
                        remediation=(
                            "Verify the configured repository path exists "
                            "and is accessible."
                        ),
                    )
                )
                continue

            if not self._is_git_repository(repo_path):
                message = f"Repository path is not a Git repository: {repo_path}"

                if strict_paths:
                    raise ValueError(message)

                failed_repository_ids.add(repository_ref)
                warnings.append(message)
                diagnostics.append(
                    Diagnostic(
                        code="extractor.git.repository_invalid",
                        severity=DiagnosticSeverity.WARNING,
                        component=self.name,
                        message=message,
                        context={
                            "repository": repository.name,
                            "path": str(repo_path),
                        },
                        remediation=(
                            "Verify the configured path points to a valid "
                            "Git repository."
                        ),
                    )
                )
                continue

            try:
                history = self._read_git_history(repo_path, since_cutoff=since_cutoff)
            except RuntimeError as exc:
                if strict_paths:
                    raise
                message = str(exc)
                failed_repository_ids.add(repository_ref)
                warnings.append(message)
                diagnostics.append(
                    Diagnostic(
                        code="extractor.git.history_failed",
                        severity=DiagnosticSeverity.WARNING,
                        component=self.name,
                        message=message,
                        context={"repository": repository.name, "path": str(repo_path)},
                        remediation="Run 'git log' in the repository to see the failure.",
                    )
                )
                continue

            # Only files the code scan also sees may receive history. Deleted files
            # and files outside a monorepo subdirectory must not become graph nodes.
            current_files = list_repository_files(repo_path)
            current_file_set = set(current_files)

            events.append(
                CanonicalEvent(
                    event_type="RepositoryDiscovered",
                    source_name=self.name,
                    subject_id=repository_ref,
                    observed_at=context.observed_at,
                    attributes={
                        "name": repository.name,
                        "path": repo_path.as_posix(),
                    },
                )
            )

            file_touch_counts: Counter[str] = Counter(
                {file_id(repository.name, path): 0 for path in current_files}
            )

            for sha, author_name, author_email, authored_at, committed_at, file_paths in history:
                # Git's cutoff uses commit time in whole seconds, including the cutoff second.
                expires_at = datetime.fromisoformat(committed_at) + timedelta(
                    days=context.config.extractors.git.churn_window_days, seconds=1
                )
                if self.history_expires_at is None or expires_at < self.history_expires_at:
                    self.history_expires_at = expires_at
                commit_ref = commit_id(repository.name, sha)
                normalized_email = _normalized_author_email(author_name, author_email)
                engineer_ref = engineer_id(normalized_email)

                events.extend(
                    [
                        CanonicalEvent(
                            event_type="CommitDiscovered",
                            source_name=self.name,
                            subject_id=commit_ref,
                            observed_at=context.observed_at,
                            attributes={
                                "repository_id": repository_ref,
                                "sha": sha.lower(),
                                "authored_at": authored_at,
                            },
                        ),
                        CanonicalEvent(
                            event_type="EngineerDiscovered",
                            source_name=self.name,
                            subject_id=engineer_ref,
                            observed_at=context.observed_at,
                            attributes={
                                "email": normalized_email,
                                "name": author_name.strip(),
                            },
                        ),
                        CanonicalEvent(
                            event_type="CommitAuthoredByEngineer",
                            source_name=self.name,
                            subject_id=commit_ref,
                            observed_at=context.observed_at,
                            attributes={
                                "engineer_id": engineer_ref,
                            },
                        ),
                    ]
                )

                for relative_path in sorted(current_file_set.intersection(file_paths)):
                    file_ref = file_id(
                        repository.name,
                        relative_path,
                    )
                    file_touch_counts[file_ref] += 1

                    events.append(
                        CanonicalEvent(
                            event_type="FileTouchedByCommit",
                            source_name=self.name,
                            subject_id=file_ref,
                            observed_at=context.observed_at,
                            attributes={
                                "commit_id": commit_ref,
                                "repository_id": repository_ref,
                                "path": relative_path,
                            },
                        )
                    )

            for file_ref, touch_count in sorted(
                file_touch_counts.items()
            ):
                events.append(
                    CanonicalEvent(
                        event_type="FileChurnMeasured",
                        source_name=self.name,
                        subject_id=file_ref,
                        observed_at=context.observed_at,
                        attributes={
                            "commit_count": str(touch_count),
                            "window_days": str(
                                context.config.extractors.git.churn_window_days
                            ),
                            "repository_id": repository_ref,
                        },
                    )
                )

        self._failed_repository_ids = frozenset(failed_repository_ids)
        self._warnings = tuple(warnings)
        self._diagnostics = tuple(diagnostics)

        return sorted(
            events,
            key=lambda event: (
                event.event_type,
                event.subject_id,
                tuple(sorted(event.attributes.items())),
            ),
        )

    def _is_git_repository(
        self,
        repo_path: Path,
    ) -> bool:
        result = subprocess.run(
            [
                "git",
                "-C",
                str(repo_path),
                "rev-parse",
                "--is-inside-work-tree",
            ],
            capture_output=True,
            text=True,
            check=False,
        )

        return (
            result.returncode == 0
            and result.stdout.strip() == "true"
        )

    def _read_git_history(
        self,
        repo_path: Path,
        *,
        since_cutoff: datetime,
    ) -> list[tuple[str, str, str, str, str, tuple[str, ...]]]:
        head = subprocess.run(
            ["git", "-C", str(repo_path), "rev-parse", "--verify", "--quiet", "HEAD"],
            capture_output=True,
            check=False,
        )
        if head.returncode != 0:
            return []  # A repository without commits has no history; that is not an error.

        header = _FIELD.join(("%H", "%aN", "%aE", "%aI", "%cI"))
        result = subprocess.run(
            [
                "git",
                "-C",
                str(repo_path),
                "log",
                f"--since={since_cutoff.isoformat()}",
                "--name-only",
                "--relative",
                "--no-renames",
                "--no-show-signature",
                "-z",
                f"--format={_RECORD}{header}{_HEADER_END}",
                "--",
                ".",
            ],
            capture_output=True,
            check=False,
        )
        if result.returncode != 0:
            detail = result.stderr.decode("utf-8", "replace").strip()
            raise RuntimeError(f"Failed to read Git history from {repo_path}: {detail}")

        commits: list[tuple[str, str, str, str, str, tuple[str, ...]]] = []
        for record in os.fsdecode(result.stdout).split(_RECORD)[1:]:
            raw_header, _, raw_paths = record.partition(_HEADER_END)
            fields = raw_header.split(_FIELD)
            if len(fields) != 5:
                continue
            sha, name, email, authored_at, committed_at = (_utf8(field) for field in fields)
            paths = (path.strip("\n") for path in raw_paths.split("\0"))
            commits.append((
                sha, name, email, authored_at, committed_at, tuple(path for path in paths if path)
            ))
        return commits


def _utf8(value: str) -> str:
    return value.encode("utf-8", "surrogateescape").decode("utf-8", "replace")


def _normalized_author_email(name: str, email: str) -> str:
    """Return a usable identity even when Git recorded no valid email address."""

    candidate = re.sub(r"\s+", "", email).lower()
    local, _, domain = candidate.partition("@")
    if local and domain:
        return candidate
    slug = re.sub(r"[^a-z0-9]+", "-", (candidate or name).lower()).strip("-")
    return f"{slug or 'unknown'}@no-email.invalid"
