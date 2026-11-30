"""Read per-file statement coverage measured by Coverage.py."""

from __future__ import annotations

import json
from pathlib import Path, PurePosixPath


def read_coverage(report: Path, repository: Path) -> dict[str, float]:
    payload = json.loads(report.read_text(encoding="utf-8"))
    if not isinstance(payload, dict) or not isinstance(files := payload.get("files"), dict):
        raise ValueError("Expected a Coverage.py JSON report with a files mapping.")

    ratios: dict[str, float] = {}
    for filename, entry in files.items():
        path = Path(filename)
        if path.is_absolute():
            if not path.is_relative_to(repository):
                continue
            path = path.relative_to(repository)
        relative = PurePosixPath(path.as_posix())
        if not relative.parts or ".." in relative.parts:
            continue
        summary = entry.get("summary") if isinstance(entry, dict) else None
        if not isinstance(summary, dict):
            raise ValueError(f"Missing coverage summary for {filename}.")
        total = summary.get("num_statements")
        covered = summary.get("covered_lines")
        if type(total) is not int or type(covered) is not int or not 0 <= covered <= total:
            raise ValueError(f"Invalid statement coverage for {filename}.")
        if total:
            ratios[relative.as_posix()] = covered / total
    return ratios
