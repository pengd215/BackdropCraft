"""Keep a plain-text log beside the user data while the console stays authoritative.

Resident mode hides the console window, so anything printed there must also land in
<data_dir>/logs/backdropcraft.log; the original streams are still written so CLI users,
tests and redirected pipes see exactly what they saw before.
"""

from __future__ import annotations

import sys
import threading
from pathlib import Path

LOG_FOLDER = "logs"
LOG_NAME = "backdropcraft.log"
MAX_BYTES = 2 * 1024 * 1024


class Tee:
    """Write to the original stream and to the log file; never raise from logging."""

    def __init__(self, original, log, lock: threading.Lock) -> None:
        self._original = original
        self._log = log
        self._lock = lock

    def write(self, data: str) -> int:
        if self._original is not None:
            try:
                self._original.write(data)
            except (OSError, ValueError):
                pass
        with self._lock:
            try:
                self._log.write(data)
                self._log.flush()
            except (OSError, ValueError):
                pass
        return len(data)

    def flush(self) -> None:
        if self._original is not None:
            try:
                self._original.flush()
            except (OSError, ValueError):
                pass
        with self._lock:
            try:
                self._log.flush()
            except (OSError, ValueError):
                pass

    def isatty(self) -> bool:
        return False

    def writable(self) -> bool:
        return True

    @property
    def encoding(self) -> str:
        return getattr(self._original, "encoding", None) or "utf-8"


def install(data_dir: Path, *, max_bytes: int = MAX_BYTES) -> Path | None:
    """Rotate one previous log and tee stdout/stderr into the data directory."""
    try:
        folder = Path(data_dir) / LOG_FOLDER
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / LOG_NAME
        if path.exists() and path.stat().st_size > max_bytes:
            previous = folder / f"{LOG_NAME}.1"
            try:
                previous.unlink()
            except FileNotFoundError:
                pass
            path.replace(previous)
        stream = path.open("a", encoding="utf-8", errors="replace", buffering=1)
    except OSError:
        return None
    lock = threading.Lock()
    sys.stdout = Tee(sys.stdout, stream, lock)
    sys.stderr = Tee(sys.stderr, stream, lock)
    return path
