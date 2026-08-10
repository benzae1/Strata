import json
import os
import tempfile
import fcntl
from pathlib import Path
from typing import Any, Callable


class AtomicFile:
    """
    Safe atomic JSON persistence:
    - Writes to a temporary file
    - fsyncs to ensure durability
    - Atomically replaces the target file
    - Uses a lock file to prevent concurrent writes
    """

    def __init__(self, path: Path):
        self.path = path
        self.lock_path = path.with_suffix(path.suffix + ".lock")

    def _acquire_lock(self) -> None:
        self.lock_path.parent.mkdir(parents=True, exist_ok=True)
        self.lock_fd = open(self.lock_path, "w")
        try:
            fcntl.flock(self.lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise RuntimeError(f"Another process is writing to {self.path}")

    def _release_lock(self) -> None:
        fcntl.flock(self.lock_fd, fcntl.LOCK_UN)
        self.lock_fd.close()

    def write_json(self, payload: dict[str, Any]) -> None:
        """Atomically write a JSON payload to disk."""
        self._acquire_lock()
        try:
            dir_name = self.path.parent
            dir_name.mkdir(parents=True, exist_ok=True)

            with tempfile.NamedTemporaryFile("w", dir=dir_name, delete=False) as tmp:
                json.dump(payload, tmp, indent=2)
                tmp.flush()
                os.fsync(tmp.fileno())
                temp_name = tmp.name

            os.replace(temp_name, self.path)
        finally:
            self._release_lock()

    def read_json(self) -> dict[str, Any] | None:
        """Read JSON safely."""
        if not self.path.exists():
            return None
        with open(self.path, "r", encoding="utf-8") as f:
            return json.load(f)

    def update_json(self, update: Callable[[dict[str, Any]], dict[str, Any]]) -> dict[str, Any]:
        """Perform a lock-protected JSON read/modify/write operation."""
        self._acquire_lock()
        try:
            current = self.read_json() or {}
            payload = update(current)
            dir_name = self.path.parent
            dir_name.mkdir(parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile("w", dir=dir_name, delete=False) as tmp:
                json.dump(payload, tmp, indent=2)
                tmp.flush()
                os.fsync(tmp.fileno())
                temp_name = tmp.name
            os.replace(temp_name, self.path)
            return payload
        finally:
            self._release_lock()
