"""Same-machine control channel for the tray-resident instance (Windows named pipe).

A second double-click should ask the running instance to open a fresh workbench instead
of failing on the data-directory lock. The address is derived from the canonical data
directory so instances with different data directories never talk to each other.
"""

from __future__ import annotations

import hashlib
import logging
import os
import threading
from collections.abc import Callable

logger = logging.getLogger(__name__)

PIPE_PREFIX = r"\\.\pipe\backdropcraft-"
COMMANDS = ("open", "ping")


def channel(data_dir: str | os.PathLike[str]) -> tuple[str, bytes]:
    root = os.path.normcase(os.path.realpath(os.fspath(data_dir)))
    key = hashlib.sha256(root.encode("utf-8")).hexdigest()[:24]
    authkey = hashlib.sha256(f"backdropcraft-control:{key}".encode()).digest()
    return PIPE_PREFIX + key, authkey


class ControlServer:
    """Answer "open" and "ping" from later launches while the tray instance runs."""

    def __init__(self, data_dir: str | os.PathLike[str], on_open: Callable[[], None]) -> None:
        self._address, self._authkey = channel(data_dir)
        self._on_open = on_open
        self._listener = None
        self._thread: threading.Thread | None = None
        self._stopping = threading.Event()

    def start(self) -> bool:
        if os.name != "nt":
            return False
        from multiprocessing.connection import Listener

        try:
            self._listener = Listener(self._address, family="AF_PIPE", authkey=self._authkey)
        except OSError:
            logger.exception("Control channel is unavailable")
            return False
        self._thread = threading.Thread(
            target=self._serve, name="backdropcraft-control", daemon=True
        )
        self._thread.start()
        return True

    def _serve(self) -> None:
        listener = self._listener
        try:
            while not self._stopping.is_set():
                try:
                    connection = listener.accept()
                except (OSError, EOFError):
                    break
                if self._stopping.is_set():
                    connection.close()
                    break
                with connection:
                    try:
                        command = connection.recv()
                    except (OSError, EOFError):
                        continue
                    if command == "ping":
                        reply = "ok"
                    elif command == "open":
                        try:
                            self._on_open()
                            reply = "ok"
                        except Exception:
                            logger.exception("Opening the workbench failed")
                            reply = "error"
                    else:
                        reply = "error"
                    try:
                        connection.send(reply)
                    except OSError:
                        pass
        finally:
            try:
                listener.close()
            except OSError:
                pass

    def stop(self, timeout: float = 3.0) -> None:
        self._stopping.set()
        if self._thread is None:
            return
        try:
            from multiprocessing.connection import AuthenticationError, Client

            # Unblocks accept() in the serving thread; its reply is ignored.
            unblock = Client(self._address, family="AF_PIPE", authkey=self._authkey)
            unblock.close()
        except (OSError, EOFError, AuthenticationError):
            pass
        self._thread.join(timeout)
        self._thread = None


def send_request(data_dir: str | os.PathLike[str], command: str, *, timeout: float = 3.0) -> bool:
    """Return True when a running instance acknowledged the command."""
    if os.name != "nt" or command not in COMMANDS:
        return False
    from multiprocessing.connection import AuthenticationError, Client

    address, authkey = channel(data_dir)
    try:
        connection = Client(address, family="AF_PIPE", authkey=authkey)
    except (OSError, EOFError, AuthenticationError):
        return False
    try:
        connection.send(command)
        if not connection.poll(timeout):
            return False
        return connection.recv() == "ok"
    except (OSError, EOFError):
        return False
    finally:
        connection.close()
