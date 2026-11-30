"""Extractor for incident metadata stored in JSON or CSV files."""

from __future__ import annotations

import csv
import json
import re
from collections.abc import Iterable, Mapping
from datetime import datetime
from pathlib import Path
from typing import Any

from strata.core.events import CanonicalEvent
from strata.core.ids import file_id, incident_id, repo_id, service_id
from strata.diagnostics.models import Diagnostic, DiagnosticSeverity
from strata.extractors.base import ExtractContext

_LIST_SPLIT_PATTERN = re.compile(r"[;,]")
_JSON_SUPPORTED_SUFFIXES = {".json"}
_CSV_SUPPORTED_SUFFIXES = {".csv"}


class IncidentMetadataExtractor:
    """Emit canonical incident events from configured incident metadata sources."""

    name = "incident-metadata"

    def __init__(self) -> None:
        self._warnings: tuple[str, ...] = ()
        self._diagnostics: tuple[Diagnostic, ...] = ()
        self._incomplete = False

    @property
    def incomplete(self) -> bool:
        """Return whether a configured source could not be read."""

        return self._incomplete

    @property
    def warnings(self) -> tuple[str, ...]:
        """Return non-fatal warnings collected during the last extraction."""

        return self._warnings

    @property
    def diagnostics(self) -> tuple[Diagnostic, ...]:
        """Return structured diagnostics collected during the last extraction."""

        return self._diagnostics

    def extract(self, context: ExtractContext) -> list[CanonicalEvent]:
        warnings: list[str] = []
        diagnostics: list[Diagnostic] = []
        incomplete = False
        events: list[CanonicalEvent] = []
        seen: set[tuple[str, str, tuple[tuple[str, str], ...]]] = set()

        def append_event(
            event_type: str,
            subject_id: str,
            **attributes: str,
        ) -> None:
            normalized_attributes = dict(sorted(attributes.items()))
            event_key = (
                event_type,
                subject_id,
                tuple(normalized_attributes.items()),
            )

            if event_key in seen:
                return

            seen.add(event_key)

            events.append(
                CanonicalEvent(
                    event_type=event_type,
                    source_name=self.name,
                    subject_id=subject_id,
                    observed_at=context.observed_at,
                    attributes=normalized_attributes,
                )
            )

        for incident_source in context.config.incidents:
            source_path = incident_source.path

            if not source_path.is_file():
                incomplete = True
                message = f"Incident source file does not exist: {source_path}"
                warnings.append(message)
                diagnostics.append(
                    Diagnostic(
                        code="extractor.incident.source_missing",
                        severity=DiagnosticSeverity.WARNING,
                        component=self.name,
                        message=message,
                        context={
                            "path": str(source_path),
                        },
                        remediation=(
                            "Verify the configured incident source path exists "
                            "and is accessible."
                        ),
                    )
                )
                continue

            try:
                raw_records = self._load_records(source_path)
            except (OSError, ValueError) as exc:
                incomplete = True
                message = str(exc)
                warnings.append(message)
                diagnostics.append(
                    Diagnostic(
                        code="extractor.incident.source_invalid",
                        severity=DiagnosticSeverity.WARNING,
                        component=self.name,
                        message=message,
                        context={
                            "path": str(source_path),
                            "error": message,
                        },
                        remediation=(
                            "Verify the incident source uses a supported JSON "
                            "or CSV format and contains valid records."
                        ),
                    )
                )
                continue

            for index, raw_record in enumerate(
                raw_records,
                start=1,
            ):
                validation_error = _validate_incident_record(
                    raw_record
                )

                if validation_error is not None:
                    message = (
                        f"Skipping invalid incident record {index} "
                        f"in {source_path}: {validation_error}"
                    )
                    warnings.append(message)
                    diagnostics.append(
                        Diagnostic(
                            code="extractor.incident.record_invalid",
                            severity=DiagnosticSeverity.WARNING,
                            component=self.name,
                            message=message,
                            context={
                                "path": str(source_path),
                                "record_index": index,
                                "error": validation_error,
                            },
                            remediation=(
                                "Correct the invalid incident record fields "
                                "and rerun extraction."
                            ),
                        )
                    )
                    continue

                record = _normalize_incident_record(
                    raw_record
                )
                incident_ref = incident_id(
                    record["incident_id"]
                )

                append_event(
                    "IncidentDiscovered",
                    incident_ref,
                    incident_id=record["incident_id"],
                    severity=record["severity"],
                    status=record["status"],
                    summary=record["summary"],
                    tags=",".join(record["tags"]),
                    timestamp=record["timestamp"],
                    title=record["title"],
                )

                for linked_service in record["linked_services"]:
                    append_event(
                        "IncidentRelatedToService",
                        incident_ref,
                        service_id=service_id(
                            linked_service
                        ),
                    )

                for linked_repository in record[
                    "linked_repositories"
                ]:
                    append_event(
                        "IncidentRelatedToRepository",
                        incident_ref,
                        repository_id=repo_id(
                            linked_repository
                        ),
                    )

                for linked_file in record["linked_files"]:
                    (
                        repository_name,
                        _,
                        relative_path,
                    ) = linked_file.partition(":")

                    append_event(
                        "IncidentRelatedToFile",
                        incident_ref,
                        file_id=file_id(
                            repository_name,
                            relative_path,
                        ),
                    )

        self._incomplete = incomplete
        self._warnings = tuple(warnings)
        self._diagnostics = tuple(diagnostics)

        return sorted(
            events,
            key=lambda event: (
                event.event_type,
                event.subject_id,
                tuple(
                    sorted(
                        event.attributes.items()
                    )
                ),
            ),
        )

    def _load_records(
        self,
        source_path: Path,
    ) -> list[dict[str, Any]]:
        suffix = source_path.suffix.lower()

        if suffix in _JSON_SUPPORTED_SUFFIXES:
            return self._load_json_records(
                source_path
            )

        if suffix in _CSV_SUPPORTED_SUFFIXES:
            return self._load_csv_records(
                source_path
            )

        raise ValueError(
            f"Unsupported incident source format for {source_path}: "
            "expected JSON or CSV."
        )

    def _load_json_records(
        self,
        source_path: Path,
    ) -> list[dict[str, Any]]:
        try:
            payload = json.loads(
                source_path.read_text(
                    encoding="utf-8"
                )
            )
        except json.JSONDecodeError as exc:
            raise ValueError(
                f"Failed to parse incident JSON from "
                f"{source_path}: {exc.msg}."
            ) from exc

        if not isinstance(payload, list):
            raise ValueError(
                f"Incident JSON root must be a list "
                f"in {source_path}."
            )

        records: list[dict[str, Any]] = []

        for index, item in enumerate(
            payload,
            start=1,
        ):
            if not isinstance(item, Mapping):
                raise ValueError(
                    f"Incident JSON record {index} in "
                    f"{source_path} must be an object."
                )

            records.append(dict(item))

        return records

    def _load_csv_records(
        self,
        source_path: Path,
    ) -> list[dict[str, Any]]:
        with source_path.open(
            encoding="utf-8",
            newline="",
        ) as handle:
            reader = csv.DictReader(handle)

            if reader.fieldnames is None:
                raise ValueError(
                    f"Incident CSV file has no header row: "
                    f"{source_path}."
                )

            records: list[dict[str, Any]] = []

            for row in reader:
                normalized_row = {
                    key: value
                    for key, value in row.items()
                    if key is not None
                }
                records.append(normalized_row)

        return records


def _validate_incident_record(
    record: Mapping[str, Any],
) -> str | None:
    required_string_fields = (
        "incident_id",
        "title",
        "severity",
        "timestamp",
        "status",
        "summary",
    )

    normalized_record = _normalize_record_keys(
        record
    )

    for field_name in required_string_fields:
        value = normalized_record.get(field_name)

        if not isinstance(value, str) or not value.strip():
            return (
                f"missing required non-empty field "
                f"'{field_name}'"
            )

    try:
        datetime.fromisoformat(
            normalized_record["timestamp"]
            .strip()
            .replace("Z", "+00:00")
        )
    except ValueError:
        return "timestamp must be a valid ISO 8601 datetime"

    list_fields = (
        "linked_services",
        "linked_repositories",
        "linked_files",
        "tags",
    )

    for field_name in list_fields:
        try:
            _normalize_string_list(
                normalized_record.get(
                    field_name,
                    [],
                ),
                field_name=field_name,
            )
        except ValueError as exc:
            return str(exc)

    for linked_file in _normalize_string_list(
        normalized_record.get(
            "linked_files",
            [],
        ),
        field_name="linked_files",
    ):
        (
            repository_name,
            separator,
            relative_path,
        ) = linked_file.partition(":")

        if (
            not separator
            or not repository_name.strip()
            or not relative_path.strip()
        ):
            return (
                "linked_files entries must use the format "
                "'<repository-name>:<relative-path>'"
            )

    return None


def _normalize_incident_record(
    record: Mapping[str, Any],
) -> dict[str, Any]:
    normalized_record = _normalize_record_keys(
        record
    )

    return {
        "incident_id": normalized_record[
            "incident_id"
        ].strip(),
        "title": normalized_record["title"].strip(),
        "severity": normalized_record[
            "severity"
        ].strip(),
        "timestamp": normalized_record[
            "timestamp"
        ].strip(),
        "status": normalized_record["status"].strip(),
        "summary": normalized_record[
            "summary"
        ].strip(),
        "linked_services": _normalize_string_list(
            normalized_record.get(
                "linked_services",
                [],
            ),
            field_name="linked_services",
        ),
        "linked_repositories": _normalize_string_list(
            normalized_record.get(
                "linked_repositories",
                [],
            ),
            field_name="linked_repositories",
        ),
        "linked_files": _normalize_string_list(
            normalized_record.get(
                "linked_files",
                [],
            ),
            field_name="linked_files",
        ),
        "tags": _normalize_string_list(
            normalized_record.get(
                "tags",
                [],
            ),
            field_name="tags",
        ),
    }


def _normalize_record_keys(
    record: Mapping[str, Any],
) -> dict[str, Any]:
    aliases = {
        "id": "incident_id",
        "incident id": "incident_id",
        "incident_id": "incident_id",
        "incidentId": "incident_id",
        "services": "linked_services",
        "linked services": "linked_services",
        "linked_services": "linked_services",
        "repositories": "linked_repositories",
        "linked repositories": "linked_repositories",
        "linked_repositories": "linked_repositories",
        "files": "linked_files",
        "linked files": "linked_files",
        "linked_files": "linked_files",
    }

    normalized: dict[str, Any] = {}

    for key, value in record.items():
        if not isinstance(key, str):
            continue

        stripped_key = key.strip()
        normalized_key = aliases.get(
            stripped_key,
            stripped_key,
        )
        normalized[normalized_key] = value

    return normalized


def _normalize_string_list(
    value: Any,
    *,
    field_name: str,
) -> tuple[str, ...]:
    if isinstance(value, str):
        split_items = _split_string_list(value)
        return tuple(split_items)

    if isinstance(
        value,
        Iterable,
    ) and not isinstance(
        value,
        bytes | bytearray | Mapping | str,
    ):
        list_items: list[str] = []

        for index, item in enumerate(value):
            if (
                not isinstance(item, str)
                or not item.strip()
            ):
                raise ValueError(
                    f"{field_name}[{index}] must be "
                    "a non-empty string"
                )

            list_items.append(item.strip())

        return tuple(
            dict.fromkeys(list_items)
        )

    raise ValueError(
        f"{field_name} must be a list of strings "
        "or a delimited string"
    )


def _split_string_list(
    value: str,
) -> list[str]:
    stripped = value.strip()

    if not stripped:
        return []

    parts = [
        part.strip()
        for part in _LIST_SPLIT_PATTERN.split(
            stripped
        )
    ]

    return list(
        dict.fromkeys(
            part
            for part in parts
            if part
        )
    )
