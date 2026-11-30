"""Atomic JSON persistence guarded by a cross-platform lock file."""

from __future__ import annotations

import json
import os
import sys
import tempfile
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import IO, Any

_LOCK_TIMEOUT_SECONDS = 10.0
_LOCK_RETRY_SECONDS = 0.05

if sys.platform == "win32":
    import msvcrt

    def _try_lock(handle: IO[bytes]) -> None:
        handle.seek(0)
        msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)

    def _unlock(handle: IO[bytes]) -> None:
        handle.seek(0)
        msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
else:
    import fcntl

    def _try_lock(handle: IO[bytes]) -> None:
        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)

    def _unlock(handle: IO[bytes]) -> None:
        fcntl.flock(handle, fcntl.LOCK_UN)


class AtomicFile:
    """Read and atomically replace one JSON file."""

    def __init__(self, path: Path, *, lock_timeout: float = _LOCK_TIMEOUT_SECONDS) -> None:
        self.path = path
        self.lock_path = path.with_suffix(path.suffix + ".lock")
        self._lock_timeout = lock_timeout

    @contextmanager
    def _lock(self) -> Iterator[None]:
        self.lock_path.parent.mkdir(parents=True, exist_ok=True)
        deadline = time.monotonic() + self._lock_timeout
        with open(self.lock_path, "a+b") as handle:
            while True:
                try:
                    _try_lock(handle)
                    break
                except OSError as exc:
                    if time.monotonic() >= deadline:
                        raise RuntimeError(
                            f"Another process is writing to {self.path}"
                        ) from exc
                    time.sleep(_LOCK_RETRY_SECONDS)
            try:
                yield
            finally:
                _unlock(handle)

    def read_json(self) -> dict[str, Any] | None:
        """Return the stored JSON object, or None when the file does not exist."""

        if not self.path.exists():
            return None
        payload: dict[str, Any] = json.loads(self.path.read_text(encoding="utf-8"))
        return payload

    def write_json(self, payload: dict[str, Any]) -> None:
        """Atomically write a JSON payload to disk."""

        with self._lock():
            self._replace(payload)

    def update_json(self, update: Callable[[dict[str, Any]], dict[str, Any]]) -> dict[str, Any]:
        """Perform a lock-protected JSON read/modify/write operation."""

        with self._lock():
            payload = update(self.read_json() or {})
            self._replace(payload)
            return payload

    def _replace(self, payload: dict[str, Any]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temp_name = ""
        try:
            with tempfile.NamedTemporaryFile(
                "w", dir=self.path.parent, delete=False, encoding="utf-8"
            ) as temp:
                temp_name = temp.name
                json.dump(payload, temp, indent=2)
                temp.flush()
                os.fsync(temp.fileno())
            os.replace(temp_name, self.path)
        except BaseException:
            if temp_name:
                Path(temp_name).unlink(missing_ok=True)
            raise
