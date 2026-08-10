"""Extractor for local Git repositories declared in Strata config."""

from __future__ import annotations

import shutil
import subprocess
from collections import Counter
from datetime import datetime, timedelta
from pathlib import Path

from strata.core.events import CanonicalEvent
from strata.core.ids import commit_id, engineer_id, file_id, repo_id
from strata.diagnostics.models import Diagnostic, DiagnosticSeverity
from strata.extractors.base import ExtractContext


class GitRepositoryExtractor:
    """Emit canonical Git events from configured local repositories."""

    name = "git"

    def __init__(self) -> None:
        self._warnings: tuple[str, ...] = ()
        self._diagnostics: tuple[Diagnostic, ...] = ()

    @property
    def warnings(self) -> tuple[str, ...]:
        """Return non-fatal warnings collected during the last extraction."""

        return self._warnings

    @property
    def diagnostics(self) -> tuple[Diagnostic, ...]:
        """Return structured diagnostics collected during the last extraction."""

        return self._diagnostics

    def extract(self, context: ExtractContext) -> list[CanonicalEvent]:
        if not context.config.extractors.git.enabled:
            self._warnings = ()
            self._diagnostics = ()
            return []

        if shutil.which("git") is None:
            raise RuntimeError(
                "Git CLI is required for GitRepositoryExtractor but was not found."
            )

        warnings: list[str] = []
        diagnostics: list[Diagnostic] = []
        events: list[CanonicalEvent] = []

        strict_paths = context.config.extractors.git.strict_paths
        since_cutoff = context.observed_at - timedelta(
            days=context.config.extractors.git.churn_window_days
        )

        for repository in context.config.repositories:
            repo_path = repository.path

            if not repo_path.is_dir():
                message = f"Repository path does not exist: {repo_path}"

                if strict_paths:
                    raise FileNotFoundError(message)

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

            repository_ref = repo_id(repository.name)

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

            file_touch_counts: Counter[str] = Counter()

            for (
                sha,
                author_name,
                author_email,
                authored_at,
                file_paths,
            ) in self._read_git_history(
                repo_path,
                since_cutoff=since_cutoff,
            ):
                commit_ref = commit_id(repository.name, sha)
                engineer_ref = engineer_id(author_email)
                normalized_email = author_email.strip().lower()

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

                for relative_path in sorted(set(file_paths)):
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
                                "path": relative_path.replace("\\", "/"),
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
    ) -> list[
        tuple[
            str,
            str,
            str,
            str,
            tuple[str, ...],
        ]
    ]:
        format_string = "%H%x1f%an%x1f%ae%x1f%aI"

        result = subprocess.run(
            [
                "git",
                "-C",
                str(repo_path),
                "log",
                f"--since={since_cutoff.isoformat()}",
                "--name-only",
                "--date=iso-strict",
                f"--format={format_string}",
                "--no-renames",
            ],
            capture_output=True,
            text=True,
            check=False,
        )

        if result.returncode != 0:
            raise RuntimeError(
                f"Failed to read Git history from {repo_path}: "
                f"{result.stderr.strip()}"
            )

        lines = result.stdout.splitlines()

        commits: list[
            tuple[
                str,
                str,
                str,
                str,
                tuple[str, ...],
            ]
        ] = []

        current_sha = ""
        current_name = ""
        current_email = ""
        current_authored_at = ""
        current_files: list[str] = []

        def flush() -> None:
            nonlocal current_sha
            nonlocal current_name
            nonlocal current_email
            nonlocal current_authored_at
            nonlocal current_files

            if not current_sha:
                return

            commits.append(
                (
                    current_sha,
                    current_name,
                    current_email,
                    current_authored_at,
                    tuple(current_files),
                )
            )

            current_sha = ""
            current_name = ""
            current_email = ""
            current_authored_at = ""
            current_files = []

        for line in lines:
            if not line.strip():
                continue

            if "\x1f" in line:
                flush()
                (
                    current_sha,
                    current_name,
                    current_email,
                    current_authored_at,
                ) = line.split(
                    "\x1f",
                    maxsplit=3,
                )
                continue

            current_files.append(line.strip())

        flush()

        return commits
