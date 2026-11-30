"""Repository file listing shared by the code and Git extractors.

Both extractors must agree on which files exist; otherwise history attaches to
graph nodes that the code scan never creates.
"""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path, PurePosixPath

DEFAULT_IGNORED_DIRECTORIES = {
    ".git",
    ".hg",
    ".svn",
    ".mypy_cache",
    ".nox",
    ".pytest_cache",
    ".ruff_cache",
    ".strata",
    ".tox",
    "node_modules",
    "dist",
    "build",
    "target",
    "vendor",
    ".venv",
    "venv",
    "__pycache__",
    "coverage",
}


def list_repository_files(repo_path: Path) -> tuple[str, ...]:
    """Return sorted POSIX paths of scannable files, relative to ``repo_path``.

    Inside a Git work tree this honours ``.gitignore``. Elsewhere it walks the
    directory. Symlinks, special files, and default-ignored directories are skipped.
    """

    paths = _git_paths(repo_path)
    if paths is None:
        paths = _walked_paths(repo_path)
    return tuple(sorted(path for path in paths if _is_scannable(repo_path, path)))


def _git_paths(repo_path: Path) -> set[str] | None:
    if shutil.which("git") is None:
        return None
    result = subprocess.run(
        [
            "git", "-C", str(repo_path), "ls-files", "-z",
            "--cached", "--others", "--exclude-standard",
        ],
        capture_output=True,
        check=False,
    )  # fmt: skip
    if result.returncode != 0:
        return None

    paths: set[str] = set()
    for raw in result.stdout.split(b"\0"):
        if not raw:
            continue
        path = os.fsdecode(raw)
        nested = repo_path / path
        if nested.is_dir() and not nested.is_symlink():
            # Submodules and nested repositories are listed as one directory entry.
            if not _is_ignored(path):
                prefix = path.rstrip("/")
                paths.update(f"{prefix}/{child}" for child in list_repository_files(nested))
            continue
        paths.add(path)
    return paths


def _walked_paths(repo_path: Path) -> set[str]:
    paths: set[str] = set()
    for root, directories, filenames in os.walk(repo_path):
        directories[:] = [name for name in directories if name not in DEFAULT_IGNORED_DIRECTORIES]
        for filename in filenames:
            paths.add((Path(root) / filename).relative_to(repo_path).as_posix())
    return paths


def _is_ignored(path: str) -> bool:
    return any(part in DEFAULT_IGNORED_DIRECTORIES for part in PurePosixPath(path).parts)


def _is_scannable(repo_path: Path, path: str) -> bool:
    if any(part in DEFAULT_IGNORED_DIRECTORIES for part in PurePosixPath(path).parts[:-1]):
        return False
    try:
        path.encode("utf-8")
    except UnicodeEncodeError:
        return False
    absolute = repo_path / path
    try:
        return absolute.is_file() and not absolute.is_symlink()
    except OSError:
        return False
