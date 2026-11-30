"""Helper for building real on-disk projects in end-to-end tests."""

from __future__ import annotations

import os
import subprocess
from datetime import datetime
from pathlib import Path


class Project:
    """A Strata config plus one repository directory."""

    def __init__(self, root: Path, *, git: bool = True, subdirectory: str = "") -> None:
        self.root = root
        self.repo = root / "repo"
        self.repo.mkdir()
        self.config = root / "strata.yml"
        self.store = root / "findings.json"
        self.subdirectory = subdirectory
        if git:
            self.git("init", "-q")
        self.configure()

    def configure(
        self,
        *,
        depends_on: tuple[str, ...] = (),
        members: tuple[str, ...] = (),
        medium_risk: float = 0.5,
        high_risk: float = 0.75,
        extra: str = "",
    ) -> None:
        path = f"./repo/{self.subdirectory}".rstrip("/")
        self.config.write_text(
            f"""
system: {{name: test}}
repositories: [{{name: r, path: {path}, service: s}}]
services:
  - {{id: s, name: S, owns: {{team: t}}, depends_on: [{", ".join(depends_on)}]}}
teams: [{{id: t, name: T, members: [{", ".join(members)}]}}]
capabilities: []
incidents: []
agents:
  debt: {{enabled: true, thresholds: {{high_risk: {high_risk}, medium_risk: {medium_risk}}}}}
  security: {{enabled: true}}
{extra}
""",
            encoding="utf-8",
        )

    def write(self, path: str, content: str | bytes) -> Path:
        target = self.repo / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content if isinstance(content, bytes) else content.encode())
        return target

    def git(self, *args: str, env: dict[str, str] | None = None) -> None:
        subprocess.run(
            ["git", "-C", str(self.repo), *args],
            check=True,
            capture_output=True,
            env={**os.environ, **(env or {})},
        )

    def commit(
        self,
        *,
        name: str = "A",
        email: str = "a@example.com",
        when: datetime | None = None,
    ) -> None:
        env = {
            "GIT_AUTHOR_NAME": name,
            "GIT_AUTHOR_EMAIL": email,
            "GIT_COMMITTER_NAME": "C",
            "GIT_COMMITTER_EMAIL": "c@example.com",
        }
        if when is not None:
            env["GIT_AUTHOR_DATE"] = env["GIT_COMMITTER_DATE"] = when.isoformat()
        self.git("add", "-A")
        self.git("-c", "commit.gpgsign=false", "commit", "-qm", "change", env=env)
