from __future__ import annotations

import os
import re
import stat
from pathlib import Path

from .errors import AppError


def _local_path(value: str | Path) -> Path:
    if not isinstance(value, (str, Path)):
        raise AppError("UNSAFE_PATH", "路径必须是绝对本机路径。", 422)
    raw = str(value)
    if not raw or "\x00" in raw:
        raise AppError("UNSAFE_PATH", "路径为空或包含非法字符。", 422)
    portable = raw.replace("\\", "/")
    if portable.startswith(("//", "/??/", "/?/")):
        raise AppError("UNSAFE_PATH", "不允许 UNC、网络或 Windows 设备路径。", 422)
    if ".." in portable.split("/"):
        raise AppError("UNSAFE_PATH", "路径不能包含向上穿越的目录段。", 422)
    without_drive = portable[2:] if re.match(r"^[A-Za-z]:", portable) else portable
    if ":" in without_drive:
        raise AppError("UNSAFE_PATH", "路径不能包含备用数据流或盘符以外的冒号。", 422)
    if os.name != "nt" and ("\\" in raw or ":" in raw):
        raise AppError("UNSAFE_PATH", "路径必须使用当前平台的本机路径格式。", 422)
    if os.name == "nt":
        for part in without_drive.split("/"):
            if part in ("", "."):
                continue
            device = part.split(".", 1)[0].rstrip(" ").upper()
            if (
                part.endswith((".", " "))
                or any(ord(char) < 32 or char in '<>:"|?*' for char in part)
                or re.fullmatch(r"CON|PRN|AUX|NUL|CONIN\$|CONOUT\$|COM[1-9¹²³]|LPT[1-9¹²³]", device)
            ):
                raise AppError("UNSAFE_PATH", "路径包含 Windows 设备名或不安全的目录段。", 422)
    path = Path(raw)
    if not path.is_absolute():
        raise AppError("UNSAFE_PATH", "只允许绝对本机路径。", 422)
    # resolve() would hide symlinks before the ancestor checks.
    path = Path(os.path.normpath(raw))
    if os.name == "nt":
        import ctypes

        get_drive_type = ctypes.WinDLL("kernel32", use_last_error=True).GetDriveTypeW
        get_drive_type.argtypes = [ctypes.c_wchar_p]
        get_drive_type.restype = ctypes.c_uint
        if get_drive_type(path.anchor) == 4:
            raise AppError("UNSAFE_PATH", "不允许网络映射盘路径。", 422)
    return path


def _is_link(info: os.stat_result) -> bool:
    return stat.S_ISLNK(info.st_mode) or bool(
        getattr(info, "st_file_attributes", 0)
        & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
    )


def _check_ancestors(path: Path, *, must_exist: bool = True) -> os.stat_result | None:
    for current in (*reversed(path.parents), path):
        try:
            info = current.lstat()
        except FileNotFoundError:
            if must_exist or current == Path(path.anchor):
                raise
            return None
        if _is_link(info):
            raise AppError("UNSAFE_PATH", "路径或其祖先不能是符号链接、junction 或重解析点。", 422)
        if current != path and not stat.S_ISDIR(info.st_mode):
            raise AppError("UNSAFE_PATH", "路径的祖先必须是本机目录。", 422)
        if current == path:
            if not (stat.S_ISDIR(info.st_mode) or stat.S_ISREG(info.st_mode)):
                raise AppError("UNSAFE_PATH", "路径必须指向普通文件或目录。", 422)
            return info
    return None


def checked_local_path(value: str | Path, must_exist: bool = True) -> Path:
    path = _local_path(value)
    try:
        _check_ancestors(path, must_exist=must_exist)
    except FileNotFoundError:
        raise AppError("PATH_NOT_FOUND", "本机路径不存在。", 422) from None
    except (OSError, ValueError):
        raise AppError("UNSAFE_PATH", "无法安全访问本机路径。", 422) from None
    return path


def validate_roots(input_root: str | Path, output_root: str | Path) -> tuple[Path, Path]:
    source = checked_local_path(input_root)
    destination = checked_local_path(output_root, must_exist=False)
    try:
        source_info = _check_ancestors(source)
        destination_info = _check_ancestors(destination, must_exist=False)
        if source_info is None or not stat.S_ISDIR(source_info.st_mode):
            raise AppError("UNSAFE_PATH", "输入路径必须是已存在的目录。", 422)
        if not os.access(source, os.R_OK | os.X_OK):
            raise AppError("UNSAFE_PATH", "输入目录不可读或不可访问。", 422)
        if destination_info is not None and not stat.S_ISDIR(destination_info.st_mode):
            raise AppError("UNSAFE_PATH", "输出路径必须是目录。", 422)
    except FileNotFoundError:
        raise AppError("PATH_NOT_FOUND", "本机路径不存在。", 422) from None
    except (OSError, ValueError):
        raise AppError("UNSAFE_PATH", "无法安全访问输入或输出目录。", 422) from None
    # Only resolve aliases after rejecting redirects in all existing ancestors.
    source_key = os.path.normcase(os.path.realpath(source))
    destination_key = os.path.normcase(os.path.realpath(destination))
    try:
        common = os.path.commonpath((source_key, destination_key))
    except ValueError:
        common = None
    if common in (source_key, destination_key):
        raise AppError("UNSAFE_PATH", "输入与输出目录不能相同或互为父子目录。", 422)
    return source, destination
