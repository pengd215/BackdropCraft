"""Download, verify and hand off the Windows installer for in-app updates.

Only release installers selected from the verified GitHub release cache are fetched.
The installer is written under <data_dir>/updates and must match the release asset's
size and SHA256 before the UI can offer to exit and launch it.
"""

from __future__ import annotations

import base64
import errno
import hashlib
import logging
import os
import re
import stat
import subprocess
import threading
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from .errors import AppError
from .paths import checked_local_path

logger = logging.getLogger(__name__)

DOWNLOAD_HOSTS = frozenset(
    {"github.com", "objects.githubusercontent.com", "release-assets.githubusercontent.com"}
)
CHUNK = 256 * 1024
CHECKSUM_LIMIT = 4096
MAX_INSTALLER_BYTES = 1024 * 1024 * 1024
SHA256_TEXT = re.compile(r"([0-9a-fA-F]{64})\s*")


class _Cancelled(Exception):
    pass


def check_download_url(url: str) -> str:
    parts = urllib.parse.urlsplit(url)
    if (
        parts.scheme != "https"
        or parts.hostname not in DOWNLOAD_HOSTS
        or parts.username is not None
        or parts.password is not None
        or parts.port not in (None, 443)
        or not parts.path.startswith("/")
    ):
        raise ValueError("Unsupported update download address")
    return url


class _DownloadRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        resolved = urllib.parse.urljoin(req.full_url, newurl)
        check_download_url(resolved)
        return super().redirect_request(req, fp, code, msg, headers, resolved)


def _open(url: str, timeout: float = 30):
    check_download_url(url)
    opener = urllib.request.build_opener(_DownloadRedirect())
    request = urllib.request.Request(url, headers={"User-Agent": "BackdropCraft-Updater"})
    return opener.open(request, timeout=timeout)


def _final_url(response) -> str | None:
    geturl = getattr(response, "geturl", None)
    if not callable(geturl):
        return None
    value = geturl()
    return value if isinstance(value, str) and value else None


def _read_checksum(target: dict, stop: threading.Event) -> str:
    if stop.is_set():
        raise _Cancelled
    try:
        with _open(target["checksum_url"], timeout=30) as response:
            final = _final_url(response)
            if final is not None:
                check_download_url(final)
            data = response.read(CHECKSUM_LIMIT + 1)
    except _Cancelled:
        raise
    except (OSError, ValueError, urllib.error.URLError) as error:
        raise AppError(
            "UPDATE_DOWNLOAD_FAILED",
            "无法读取安装包校验文件。请检查网络或开启系统代理后重试，或使用浏览器下载。",
            502,
        ) from error
    if stop.is_set():
        raise _Cancelled
    if not isinstance(data, bytes) or len(data) > CHECKSUM_LIMIT:
        raise AppError(
            "UPDATE_CHECKSUM_MISMATCH", "校验文件格式无效，请重试或使用浏览器下载。", 502
        )
    try:
        text = data.decode("ascii")
    except UnicodeDecodeError as error:
        raise AppError(
            "UPDATE_CHECKSUM_MISMATCH", "校验文件格式无效，请重试或使用浏览器下载。", 502
        ) from error
    match = SHA256_TEXT.fullmatch(text)
    if not match:
        raise AppError(
            "UPDATE_CHECKSUM_MISMATCH", "校验文件格式无效，请重试或使用浏览器下载。", 502
        )
    return match.group(1).lower()


def _hash_file(path: Path, stop: threading.Event | None) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        while True:
            if stop is not None and stop.is_set():
                raise _Cancelled
            chunk = stream.read(CHUNK)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


class UpdateInstaller:
    def __init__(self, store, updates):
        self.store = store
        self.updates = updates
        self._lock = threading.RLock()
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self._target: dict | None = None
        self._pending: str | None = None
        self._state = self._idle()
        self._cleanup_parts()

    @staticmethod
    def _idle() -> dict:
        return {
            "phase": "idle",
            "tag": None,
            "name": None,
            "received": 0,
            "total": 0,
            "sha256": None,
            "message": None,
            "code": None,
        }

    def _directory(self) -> Path:
        directory = checked_local_path(self.store.root / "updates", must_exist=False)
        directory.mkdir(parents=True, exist_ok=True)
        return checked_local_path(directory)

    def _path(self, target: dict) -> Path:
        directory = self._directory()
        path = directory / target["name"]
        if path.resolve().parent != directory.resolve():
            raise AppError("UNSAFE_PATH", "安装包保存位置无效。", 422)
        return checked_local_path(path, must_exist=False)

    def _cleanup_parts(self) -> None:
        try:
            directory = checked_local_path(self.store.root / "updates", must_exist=False)
        except (AppError, OSError, ValueError):
            return
        if not directory.is_dir():
            return
        for path in directory.glob("BackdropCraft-Setup-*.exe.part"):
            try:
                if path.is_file() and not path.is_symlink():
                    path.unlink()
            except OSError:
                logger.debug("Unable to remove stale update download", exc_info=True)

    def snapshot(self) -> dict:
        with self._lock:
            return dict(self._state)

    def start(self, tag: str) -> dict:
        target = self.updates.download_target(tag)
        if target is None:
            raise AppError(
                "UPDATE_UNAVAILABLE",
                "未在当前发布记录中找到可下载的 Windows 安装包，请重新检查更新或使用浏览器下载。",
                409,
            )
        with self._lock:
            phase = self._state["phase"]
            if phase in {"downloading", "verifying", "cancelling"}:
                if self._state.get("tag") == tag and self._target == target:
                    return dict(self._state)
                raise AppError(
                    "UPDATE_BUSY", "另一个版本的安装包正在下载，请等待完成或先取消下载。", 409
                )
            if phase == "installing":
                raise AppError("UPDATE_INSTALLING", "正在退出并启动安装程序。", 409)
            if phase == "ready" and self._state.get("tag") == tag and self._target == target:
                try:
                    info = self._path(target).lstat()
                    if stat.S_ISREG(info.st_mode) and info.st_size == target["size"]:
                        return dict(self._state)
                except (OSError, AppError, ValueError):
                    pass
            self._target = target
            self._pending = None
            self._stop = threading.Event()
            self._state = {
                **self._idle(),
                "phase": "downloading",
                "tag": tag,
                "name": target["name"],
                "total": target["size"],
            }
            thread = threading.Thread(
                target=self._run,
                args=(target, self._stop),
                daemon=True,
                name="backdropcraft-update",
            )
            self._thread = thread
            thread.start()
            return dict(self._state)

    def cancel(self) -> dict:
        with self._lock:
            if self._state["phase"] in {"downloading", "verifying"}:
                self._state.update(phase="cancelling", message=None, code=None)
                self._stop.set()
            elif self._state["phase"] == "cancelling":
                self._stop.set()
            return dict(self._state)

    def _progress(self, stop: threading.Event, **changes) -> None:
        with self._lock:
            if stop.is_set():
                raise _Cancelled
            self._state.update(changes)

    def _discard(self, path: Path) -> None:
        try:
            path.unlink()
        except FileNotFoundError:
            pass
        except OSError:
            logger.debug("Unable to remove update file", exc_info=True)

    def _run(self, target: dict, stop: threading.Event) -> None:
        part: Path | None = None
        try:
            expected = _read_checksum(target, stop)
            self._progress(stop)
            with self._lock:
                self._state["sha256"] = expected
            final = self._path(target)
            part = checked_local_path(final.with_name(final.name + ".part"), must_exist=False)
            self._download(target, part, stop)
            self._progress(stop, phase="verifying")
            digest = _hash_file(part, stop)
            if digest.lower() != expected:
                raise AppError(
                    "UPDATE_CHECKSUM_MISMATCH",
                    "安装包 SHA256 校验失败，安装包可能不完整。请重试，或使用浏览器下载。",
                    502,
                )
            if stop.is_set():
                raise _Cancelled
            os.replace(part, final)
            part = None
            self._progress(
                stop,
                phase="ready",
                received=target["size"],
                total=target["size"],
                sha256=digest,
                message=None,
                code=None,
            )
        except _Cancelled:
            if part is not None:
                self._discard(part)
            with self._lock:
                self._state.update(
                    phase="cancelled",
                    received=0,
                    sha256=None,
                    message="已取消下载。",
                    code=None,
                )
        except AppError as error:
            if part is not None:
                self._discard(part)
            with self._lock:
                self._state.update(
                    phase="failed", sha256=None, message=error.message, code=error.code
                )
        except OSError as error:
            if part is not None:
                self._discard(part)
            if error.errno == errno.ENOSPC or getattr(error, "winerror", None) == 112:
                code, message = "DISK_FULL", "磁盘空间不足。请释放空间后重试，或使用浏览器下载。"
            else:
                code = "UPDATE_DOWNLOAD_FAILED"
                message = "安装包下载失败。请检查网络、系统代理或写入权限后重试，或使用浏览器下载。"
            with self._lock:
                self._state.update(phase="failed", sha256=None, message=message, code=code)
        except Exception:
            logger.exception("Update download failed")
            if part is not None:
                self._discard(part)
            with self._lock:
                self._state.update(
                    phase="failed",
                    sha256=None,
                    message="安装包下载失败。请重试，或使用浏览器下载。",
                    code="UPDATE_DOWNLOAD_FAILED",
                )

    def _download(self, target: dict, part: Path, stop: threading.Event) -> None:
        try:
            with _open(target["url"], timeout=30) as response:
                final = _final_url(response)
                if final is not None:
                    check_download_url(final)
                headers = getattr(response, "headers", None)
                declared = headers.get("Content-Length") if headers is not None else None
                if declared is not None:
                    try:
                        length = int(declared)
                    except (TypeError, ValueError) as error:
                        raise AppError(
                            "UPDATE_DOWNLOAD_FAILED", "安装包响应长度无效，请重试。", 502
                        ) from error
                    if length != target["size"]:
                        raise AppError(
                            "UPDATE_DOWNLOAD_FAILED",
                            "服务器返回的安装包大小与发布信息不一致，请重试或使用浏览器下载。",
                            502,
                        )
                received = 0
                with part.open("wb") as stream:
                    while True:
                        if stop.is_set():
                            raise _Cancelled
                        chunk = response.read(CHUNK)
                        if not chunk:
                            break
                        received += len(chunk)
                        if received > target["size"]:
                            raise AppError(
                                "UPDATE_CHECKSUM_MISMATCH",
                                "安装包大小超过发布信息，已停止下载。请重试或使用浏览器下载。",
                                502,
                            )
                        stream.write(chunk)
                        self._progress(stop, received=received)
                if received != target["size"]:
                    raise AppError(
                        "UPDATE_DOWNLOAD_FAILED",
                        "安装包未下载完整，请重试或使用浏览器下载。",
                        502,
                    )
        except (_Cancelled, AppError):
            raise
        except OSError as error:
            if error.errno == errno.ENOSPC or getattr(error, "winerror", None) == 112:
                raise AppError(
                    "DISK_FULL", "磁盘空间不足。请释放空间后重试，或使用浏览器下载。", 507
                ) from error
            raise

    def _fail(self, code: str, message: str) -> AppError:
        self._state.update(phase="failed", sha256=None, code=code, message=message)
        return AppError(code, message, 409)

    def prepare_install(self, tag: str) -> Path:
        with self._lock:
            phase = self._state["phase"]
            if phase == "installing":
                raise AppError("UPDATE_INSTALLING", "正在退出并启动安装程序。", 409)
            if phase != "ready" or self._state.get("tag") != tag or self._target is None:
                raise AppError("UPDATE_NOT_READY", "安装包尚未下载并通过校验，请先下载。", 409)
            target = self._target
            expected = self._state.get("sha256")
            try:
                path = self._path(target)
                info = path.lstat()
                invalid = not stat.S_ISREG(info.st_mode) or info.st_size != target["size"]
            except (OSError, AppError, ValueError):
                invalid, path = True, None
            if invalid or path is None:
                if path is not None:
                    self._discard(path)
                raise self._fail(
                    "UPDATE_DOWNLOAD_INVALID", "安装包文件已变化，请重新下载或使用浏览器下载。"
                )
            try:
                digest = _hash_file(path, None)
            except OSError:
                raise self._fail(
                    "UPDATE_DOWNLOAD_INVALID", "无法读取已下载的安装包，请重新下载。"
                ) from None
            if not expected or digest.lower() != expected.lower():
                self._discard(path)
                raise self._fail(
                    "UPDATE_CHECKSUM_MISMATCH",
                    "安装包 SHA256 校验失败，请重新下载或使用浏览器下载。",
                )
            self._pending = str(path)
            self._state.update(phase="installing", message=None, code=None)
            return path

    def take_pending(self) -> Path | None:
        with self._lock:
            pending = self._pending
            self._pending = None
        return Path(pending) if pending else None

    def close(self) -> None:
        with self._lock:
            thread = self._thread
            if self._state["phase"] in {"downloading", "verifying", "cancelling"}:
                self._stop.set()
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=5)


def _ps_quote(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def installer_launch_command(path: Path, pid: int) -> list[str]:
    """Start the installer only after the old launcher process has exited."""
    if os.name == "nt":
        script = (
            f"$targetPid = {int(pid)}; "
            "try { Wait-Process -Id $targetPid -Timeout 30 -ErrorAction Stop } catch {}; "
            f"if (-not (Get-Process -Id $targetPid -ErrorAction SilentlyContinue)) "
            f"{{ Start-Process -FilePath {_ps_quote(str(path))} }}"
        )
        encoded = base64.b64encode(script.encode("utf-16-le")).decode("ascii")
        return [
            "powershell.exe",
            "-NoProfile",
            "-NonInteractive",
            "-WindowStyle",
            "Hidden",
            "-EncodedCommand",
            encoded,
        ]
    script = f'while kill -0 {int(pid)} 2>/dev/null; do sleep 0.2; done; exec "$1"'
    return ["/bin/sh", "-c", script, "backdropcraft-update", str(path)]


def launch_installer(path: Path, pid: int | None = None) -> None:
    installer = checked_local_path(path)
    if not installer.is_file():
        raise OSError("Update installer is missing")
    target_pid = os.getpid() if pid is None else int(pid)
    command = installer_launch_command(installer, target_pid)
    options = {
        "stdin": subprocess.DEVNULL,
        "stdout": subprocess.DEVNULL,
        "stderr": subprocess.DEVNULL,
        "close_fds": True,
        "cwd": str(installer.parent),
    }
    if os.name == "nt":
        options["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(
            subprocess, "CREATE_NEW_PROCESS_GROUP", 0
        )
    else:
        options["start_new_session"] = True
    subprocess.Popen(command, **options)
