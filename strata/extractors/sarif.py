"""Extractor for SARIF reports from tools such as Bandit and Semgrep."""

from __future__ import annotations

import json
from collections import Counter
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlparse
from urllib.request import url2pathname

from strata.config.models import RepositoryConfig
from strata.core.events import CanonicalEvent
from strata.core.ids import file_id, repo_id, security_signal_id
from strata.diagnostics.models import Diagnostic, DiagnosticSeverity
from strata.extractors.base import ExtractContext
from strata.extractors.files import list_repository_files

_LEVEL_SEVERITY = {"error": "high", "warning": "medium", "note": "low", "none": "low"}


class SarifExtractor:
    """Emit security signals from static-analysis reports."""

    name = "sarif"
    version = "2"

    def __init__(self) -> None:
        self._warnings: tuple[str, ...] = ()
        self._diagnostics: tuple[Diagnostic, ...] = ()
        self._failed_repository_ids: frozenset[str] = frozenset()

    @property
    def warnings(self) -> tuple[str, ...]:
        """Return non-fatal warnings collected during the last extraction."""

        return self._warnings

    @property
    def diagnostics(self) -> tuple[Diagnostic, ...]:
        """Return structured diagnostics collected during the last extraction."""

        return self._diagnostics

    @property
    def failed_repository_ids(self) -> frozenset[str]:
        """Return repositories whose reports could not be read."""

        return self._failed_repository_ids

    def extract(self, context: ExtractContext) -> list[CanonicalEvent]:
        repositories = {item.name: item for item in context.config.repositories}
        events: list[CanonicalEvent] = []
        diagnostics: list[Diagnostic] = []
        failed: set[str] = set()
        ordinals: Counter[tuple[str, str, str]] = Counter()

        for report in context.config.extractors.sarif:
            repository = repositories[report.repository]
            try:
                if not repository.path.is_dir():
                    raise ValueError(f"repository path does not exist: {repository.path}")
                results = _read_results(report.path)
            except (OSError, ValueError) as exc:
                failed.add(repo_id(repository.name))
                diagnostics.append(
                    self._diagnostic(
                        "report_invalid", f"Could not read SARIF report {report.path}: {exc}"
                    )
                )
                continue

            known = set(list_repository_files(repository.path))
            unmatched = 0
            for tool, rule, severity, message, uri, line in results:
                path = _repository_path(uri, repository)
                if path not in known:
                    unmatched += 1
                    continue
                file_ref = file_id(repository.name, path)
                ordinals[(file_ref, tool, rule)] += 1
                ordinal = str(ordinals[(file_ref, tool, rule)])
                events.append(
                    CanonicalEvent(
                        event_type="SecuritySignalDetected",
                        source_name=self.name,
                        subject_id=security_signal_id(file_ref, tool, rule, ordinal),
                        observed_at=context.observed_at,
                        attributes={
                            "repository_id": repo_id(repository.name),
                            "file_id": file_ref,
                            "tool": tool,
                            "rule_id": rule,
                            "severity": severity,
                            "line": str(line),
                            "message": message,
                            "symbol": "",
                        },
                    )
                )
            if unmatched:
                diagnostics.append(
                    self._diagnostic(
                        "location_unmatched",
                        f"{unmatched} result(s) in {report.path} do not match a scanned file "
                        f"of repository '{repository.name}'.",
                    )
                )

        self._failed_repository_ids = frozenset(failed)
        self._diagnostics = tuple(diagnostics)
        self._warnings = tuple(item.message for item in diagnostics)
        return events

    def _diagnostic(self, code: str, message: str) -> Diagnostic:
        return Diagnostic(
            code=f"extractor.sarif.{code}",
            severity=DiagnosticSeverity.WARNING,
            component=self.name,
            message=message,
        )


def _read_results(path: Path) -> list[tuple[str, str, str, str, str, int]]:
    document = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(document, dict) or not isinstance(document.get("runs"), list):
        raise ValueError("not a SARIF document")
    results: list[tuple[str, str, str, str, str, int]] = []
    try:
        for run in document["runs"]:
            driver = run["tool"]["driver"]
            tool = str(driver["name"]).strip().lower() or "sarif"
            rules = {rule.get("id"): rule for rule in driver.get("rules") or []}
            for result in run.get("results") or []:
                if result.get("suppressions"):
                    continue
                rule_id = str(result.get("ruleId") or "").strip() or "unknown"
                message = str(result.get("message", {}).get("text") or "").strip() or rule_id
                severity = _severity(result, rules.get(result.get("ruleId")) or {})
                for location in result.get("locations") or []:
                    physical = location.get("physicalLocation") or {}
                    uri = (physical.get("artifactLocation") or {}).get("uri")
                    start_line = (physical.get("region") or {}).get("startLine")
                    line = start_line if type(start_line) is int and start_line > 0 else 0
                    if isinstance(uri, str):
                        results.append((tool, rule_id, severity, message, uri, line))
    except (AttributeError, KeyError, TypeError) as exc:
        raise ValueError(f"malformed SARIF document ({exc})") from exc
    return results


def _severity(result: dict[str, Any], rule: dict[str, Any]) -> str:
    level = result.get("level")
    if level is None:
        level = (rule.get("defaultConfiguration") or {}).get("level", "warning")
    return _LEVEL_SEVERITY.get(str(level), "medium")


def _repository_path(uri: str, repository: RepositoryConfig) -> str:
    parsed = urlparse(uri)
    raw = url2pathname(parsed.path) if parsed.scheme == "file" else unquote(uri)
    path = Path(raw.replace("\\", "/"))
    if path.is_absolute():
        try:
            return path.resolve().relative_to(repository.path.resolve()).as_posix()
        except ValueError:
            return ""
    return path.as_posix()
