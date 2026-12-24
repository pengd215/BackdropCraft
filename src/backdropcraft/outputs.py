from __future__ import annotations

import errno
import hashlib
import os
import re
import stat
import struct
from collections.abc import Callable
from copy import deepcopy
from datetime import UTC, datetime
from pathlib import Path

from PIL import Image

from .errors import AppError
from .paths import _is_link, _local_path, checked_local_path

_MESSAGES = {
    "OUTPUT_CONFLICT": "目标已存在，不能覆盖。",
    "OUTPUT_TEMP_CONFLICT": "本次操作的临时文件名已存在，不能覆盖。",
    "OUTPUT_UNWRITABLE": "无法完成输出文件的读写或同步。",
    "DISK_FULL": "输出磁盘空间或配额不足。",
    "OUTPUT_COMMIT_UNSUPPORTED": "目标文件系统不支持安全的硬链接提交。",
    "OUTPUT_INVALID": "临时 PNG 未通过完整性校验。",
    "OUTPUT_CHANGED": "输出路径、文件身份或内容已改变，不能确认提交。",
    "OUTPUT_INTENT_UNRECORDED": "提交意图登记失败，未提交成品。",
    "OUTPUT_COMMIT_UNRECORDED": "成品可能已提交，但成功事实未得到确认；请按操作编号对账。",
}


def _error(code: str, context: dict, exc: Exception | None = None) -> AppError:
    detail = deepcopy(context)
    if isinstance(exc, OSError):
        detail["errno"] = exc.errno
        if getattr(exc, "winerror", None) is not None:
            detail["winerror"] = exc.winerror
    status = {
        "OUTPUT_CONFLICT": 409,
        "OUTPUT_TEMP_CONFLICT": 409,
        "DISK_FULL": 507,
        "OUTPUT_COMMIT_UNSUPPORTED": 501,
    }.get(code, 500)
    return AppError(code, _MESSAGES[code], status, details=[detail])


def _io_code(exc: OSError) -> str:
    if exc.errno in {errno.ENOSPC, errno.EDQUOT} or getattr(exc, "winerror", None) in {
        39,
        112,
        1816,
    }:
        return "DISK_FULL"
    return "OUTPUT_UNWRITABLE"


def _identity(info: os.stat_result) -> dict:
    return {"device": info.st_dev, "inode": info.st_ino}


def _lstat(path: Path) -> os.stat_result | None:
    try:
        return path.lstat()
    except FileNotFoundError:
        return None


def _check_local_path(path: Path) -> None:
    try:
        checked_local_path(path, must_exist=False)
    except AppError as exc:
        if isinstance(exc.__context__, OSError) and not isinstance(
            exc.__context__, FileNotFoundError
        ):
            raise exc.__context__ from exc
        raise


def _check_directories(directories: dict[Path, dict], context: dict) -> None:
    for path, identity in directories.items():
        info = _lstat(path)
        if (
            info is None
            or _is_link(info)
            or not stat.S_ISDIR(info.st_mode)
            or _identity(info) != identity
        ):
            raise _error("OUTPUT_CHANGED", context)


def _prepare_directories(parent: Path, context: dict) -> dict[Path, dict]:
    directories = {}
    for path in (*reversed(parent.parents), parent):
        _check_directories(directories, context)
        info = _lstat(path)
        if info is None:
            try:
                path.mkdir()
            except FileExistsError:
                pass
            info = path.lstat()
        if _is_link(info) or not stat.S_ISDIR(info.st_mode):
            raise AppError("UNSAFE_PATH", "输出路径的祖先必须是非链接的本机目录。", 422)
        directories[path] = _identity(info)
    _check_directories(directories, context)
    return directories


def _reject_target(target: Path, context: dict) -> None:
    if _lstat(target) is not None:
        raise _error("OUTPUT_CONFLICT", context)


def _owned_info(path: Path, identity: dict, directories: dict, context: dict) -> os.stat_result:
    _check_directories(directories, context)
    info = _lstat(path)
    if (
        info is None
        or _is_link(info)
        or not stat.S_ISREG(info.st_mode)
        or _identity(info) != identity
    ):
        raise _error("OUTPUT_CHANGED", context)
    return info


def _fingerprint(info: os.stat_result) -> tuple:
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns


def _inspect_png(
    path: Path,
    identity: dict,
    size: tuple[int, int],
    directories: dict,
    context: dict,
    expected: dict | None = None,
) -> tuple[dict, tuple]:
    info = _owned_info(path, identity, directories, context)
    invalid = "OUTPUT_CHANGED" if expected is not None else "OUTPUT_INVALID"
    if expected is not None and info.st_size != expected["bytes"]:
        raise _error(invalid, context)
    with path.open("rb") as stream:
        before = os.fstat(stream.fileno())
        if _fingerprint(before) != _fingerprint(info):
            raise _error("OUTPUT_CHANGED", context)
        digest = hashlib.sha256()
        length = 0
        while chunk := stream.read(1024 * 1024):
            digest.update(chunk)
            length += len(chunk)
            if expected is not None and length > expected["bytes"]:
                raise _error(invalid, context)
        result = {"sha256": digest.hexdigest(), "bytes": length}
        if expected is not None and any(result[key] != expected[key] for key in result):
            raise _error(invalid, context)
        try:
            if length < 20:
                raise _error(invalid, context)
            stream.seek(-12, os.SEEK_END)
            if stream.read() != b"\x00\x00\x00\x00IEND\xaeB`\x82":
                raise _error(invalid, context)
            stream.seek(0)
            with Image.open(stream) as decoded:
                if (
                    decoded.format != "PNG"
                    or decoded.size != size
                    or decoded.mode != "RGBA"
                    or getattr(decoded, "n_frames", 1) != 1
                    or "exif" in decoded.info
                    or "icc_profile" in decoded.info
                ):
                    raise _error(invalid, context)
                decoded.verify()
            stream.seek(0)
            with Image.open(stream) as decoded:
                decoded.load()
                if decoded.size != size or decoded.mode != "RGBA":
                    raise _error(invalid, context)
        except (
            OSError,
            ValueError,
            SyntaxError,
            EOFError,
            struct.error,
            Image.DecompressionBombError,
        ) as exc:
            if isinstance(exc, OSError) and exc.errno is not None:
                raise
            raise _error(invalid, context, exc) from exc
        after = os.fstat(stream.fileno())
        # Windows 路径 stat 与句柄 fstat 的 ctime 语义可能不同，只在同类查询间比较。
        if (
            _fingerprint(before) != _fingerprint(after)
            or before.st_ctime_ns != after.st_ctime_ns
            or length != after.st_size
        ):
            raise _error("OUTPUT_CHANGED", context)
    current = _owned_info(path, identity, directories, context)
    if _fingerprint(current) != _fingerprint(after):
        raise _error("OUTPUT_CHANGED", context)
    return result, _fingerprint(after)


def _cleanup_temp(temp: Path, identity: dict | None, directories: dict, context: dict) -> bool:
    if identity is None:
        return True
    try:
        _check_directories(directories, context)
        if _lstat(temp) is None:
            return False
        _owned_info(temp, identity, directories, context)
        temp.unlink()
        return False
    except (OSError, AppError):
        return True


def _may_have_linked(target: Path, identity: dict, directories: dict, context: dict) -> bool:
    try:
        _check_directories(directories, context)
        info = _lstat(target)
        return info is not None and _identity(info) == identity
    except (OSError, AppError):
        return True


def write_png_no_replace(
    image: Image.Image,
    target: Path,
    *,
    operation_id: str,
    record_intent: Callable[[dict], None],
    record_committed: Callable[[dict], None],
    replace_verified: dict | None = None,
) -> dict:
    if not isinstance(operation_id, str) or not re.fullmatch(r"[0-9a-fA-F]{32}", operation_id):
        raise AppError("VALIDATION_ERROR", "operation_id 必须是 32 位 UUID hex。", 422)
    if not isinstance(image, Image.Image) or image.mode != "RGBA" or min(image.size) < 1:
        raise AppError("VALIDATION_ERROR", "成品必须是非空的规范化 RGBA 图片。", 422)
    if not callable(record_intent) or not callable(record_committed):
        raise AppError("VALIDATION_ERROR", "必须提供提交意图和成功事实登记回调。", 422)
    size = image.size
    context = {"operation_id": operation_id}
    temp = None
    identity = None
    directories = {}
    created = False
    linked = False
    link_attempted = False

    def check_target():
        if replace_verified is None:
            _reject_target(target, context)
        else:
            from .products import file_matches

            if not file_matches(target, replace_verified):
                raise _error("OUTPUT_CONFLICT", context)

    try:
        target = _local_path(target)
        context["target_path"] = str(target)
        _check_local_path(target.parent)
        if replace_verified is None:
            check_target()
        _check_local_path(target)
        if replace_verified is not None:
            check_target()
        if target.suffix.lower() != ".png":
            raise AppError("VALIDATION_ERROR", "输出目标必须使用 PNG 扩展名。", 422)
        directories = _prepare_directories(target.parent, context)
        context["directory_identities"] = [
            {"path": str(path), "identity": identity} for path, identity in directories.items()
        ]
        temp = target.with_name(f".backdropcraft-{operation_id}.tmp")
        context["temp_path"] = str(temp)
        _check_directories(directories, context)
        check_target()
        if _lstat(temp) is not None:
            raise _error("OUTPUT_TEMP_CONFLICT", context)
        try:
            stream = temp.open("xb")
        except FileExistsError as exc:
            raise _error("OUTPUT_TEMP_CONFLICT", context, exc) from exc
        created = True
        with stream:
            info = os.fstat(stream.fileno())
            identity = _identity(info)
            context["temp_identity"] = identity
            if not info.st_ino or not stat.S_ISREG(info.st_mode):
                identity = None
                raise _error("OUTPUT_COMMIT_UNSUPPORTED", context)
            _owned_info(temp, identity, directories, context)
            with image.copy() as clean:
                clean.info.clear()
                clean.save(stream, format="PNG", exif=b"", icc_profile=None, pnginfo=None)
            stream.flush()
            os.fsync(stream.fileno())
        context.update(width=size[0], height=size[1], mode="RGBA", format="PNG")
        context.update(_inspect_png(temp, identity, size, directories, context)[0])
        try:
            record_intent(deepcopy(context))
        except Exception as exc:
            raise _error("OUTPUT_INTENT_UNRECORDED", context, exc) from exc
        _inspect_png(temp, identity, size, directories, context, expected=context)
        _check_directories(directories, context)
        check_target()
        _owned_info(temp, identity, directories, context)
        link_attempted = True
        try:
            if replace_verified is None:
                os.link(temp, target, follow_symlinks=False)
            else:
                # Keep the old inode available to historical downloads. A failed
                # replacement leaves the original in place, never unlinks it first.
                backup = target.with_name(f".backdropcraft-{operation_id}.bak")
                os.link(target, backup, follow_symlinks=False)
                _owned_info(backup, replace_verified["target_identity"], directories, context)
                check_target()
                _owned_info(temp, identity, directories, context)
                os.replace(temp, target)
                context["previous_path"] = str(backup)
        except (OSError, NotImplementedError) as exc:
            linked = _may_have_linked(target, identity, directories, context)
            if isinstance(exc, FileExistsError) or getattr(exc, "winerror", None) in {80, 183}:
                raise _error("OUTPUT_CONFLICT", context, exc) from exc
            if linked:
                raise _error("OUTPUT_COMMIT_UNRECORDED", context, exc) from exc
            if (
                isinstance(exc, NotImplementedError)
                or getattr(exc, "errno", None) in {errno.ENOSYS, errno.ENOTSUP, errno.EXDEV}
                or getattr(exc, "winerror", None) in {1, 17, 50, 120}
            ):
                raise _error("OUTPUT_COMMIT_UNSUPPORTED", context, exc) from exc
            raise
        linked = True
        context["committed_at"] = datetime.now(UTC).isoformat().replace("+00:00", "Z")
        context["target_identity"] = _identity(_owned_info(target, identity, directories, context))
        _inspect_png(target, identity, size, directories, context, expected=context)
        try:
            record_committed(deepcopy(context))
        except Exception as exc:
            raise _error("OUTPUT_COMMIT_UNRECORDED", context, exc) from exc
        _inspect_png(target, identity, size, directories, context, expected=context)
    except Exception as exc:
        if link_attempted and not linked:
            linked = _may_have_linked(target, identity, directories, context)
        if isinstance(exc, AppError):
            error = exc
        elif linked:
            error = _error("OUTPUT_COMMIT_UNRECORDED", context, exc)
        elif isinstance(exc, OSError):
            error = _error(_io_code(exc), context, exc)
        else:
            error = _error("OUTPUT_UNWRITABLE", context, exc)
        pending = created
        if created and not linked:
            pending = _cleanup_temp(temp, identity, directories, context)
        error.details.append(
            {**deepcopy(context), "cleanup_pending": pending, "commit_may_exist": linked}
        )
        if error is exc:
            raise
        raise error from exc
    result = deepcopy(context)
    result["cleanup_pending"] = _cleanup_temp(temp, identity, directories, context)
    return result
