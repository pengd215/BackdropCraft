"""Pure directory-material inheritance over a completed scan manifest."""

from __future__ import annotations

import os
import re
from copy import deepcopy

from .errors import AppError

_MATERIALS = ("background", "logo", "watermark")
_WINDOWS_DEVICE = re.compile(
    r"CON|PRN|AUX|NUL|CONIN\$|CONOUT\$|COM[1-9¹²³]|LPT[1-9¹²³]", re.IGNORECASE
)


def validate_relative_path(value: str) -> str:
    """Validate lexically without silently rewriting the selected directory."""
    if not isinstance(value, str) or not value:
        raise ValueError("相对路径必须是非空字符串。")
    if value == ".":
        return value
    if any(ord(char) < 32 or char in '\\:<>"|?*\x7f' for char in value):
        raise ValueError("相对路径包含不安全字符，且只能使用 / 分隔。")
    for part in value.split("/"):
        if not part or part in (".", "..") or part.endswith((".", " ")):
            raise ValueError("相对路径不能包含绝对路径、空段、点段或尾随点/空格。")
        device = part.split(".", 1)[0].rstrip(" ")
        if _WINDOWS_DEVICE.fullmatch(device):
            raise ValueError("相对路径不能包含 Windows 设备名。")
    return value


def _invalid_override(index: int, reason: str) -> AppError:
    return AppError(
        "VALIDATION_ERROR",
        "目录覆盖无效，请选择扫描结果中唯一的子目录。",
        422,
        details=[{"field": f"/overrides/{index}/relative_path", "reason": reason}],
    )


def resolve_directories(
    directories: list[dict], globals_: dict, overrides: list[dict]
) -> list[dict]:

    known: set[str] = set()
    for index, directory in enumerate(directories):
        key = os.path.normcase(directory["relative_path"])
        if key in known:
            raise AppError(
                "VALIDATION_ERROR",
                "扫描目录按文件系统大小写语义重名，无法唯一匹配。",
                422,
                details=[
                    {
                        "field": f"/directories/{index}/relative_path",
                        "reason": "ambiguous_directory",
                    }
                ],
            )
        known.add(key)

    by_override: dict[str, dict] = {}
    for index, override in enumerate(overrides):
        try:
            path = validate_relative_path(override.get("relative_path"))
        except ValueError:
            raise _invalid_override(index, "invalid_relative_path") from None
        if path == ".":
            raise _invalid_override(index, "root_override")
        key = os.path.normcase(path)
        if key not in known:
            raise _invalid_override(index, "directory_not_found")
        if key in by_override:
            raise _invalid_override(index, "duplicate_override")
        by_override[key] = override

    resolved: list[dict] = []
    by_directory: dict[str, dict] = {}
    for directory in directories:
        path = directory["relative_path"]
        parent_path = directory["parent_path"]
        key = os.path.normcase(path)
        if parent_path is None:
            effective = deepcopy(globals_)
            inherited_from = dict.fromkeys(_MATERIALS, "global")
        else:
            parent = by_directory[os.path.normcase(parent_path)]
            effective = deepcopy(parent["effective"])
            inherited_from = parent["inherited_from"].copy()

        override = by_override.get(key, {})
        for material in _MATERIALS:
            rule = override.get(material, {"mode": "inherit"})
            if rule["mode"] == "inherit":
                continue
            effective[material] = deepcopy(rule["value"]) if rule["mode"] == "set" else None
            # Use the manifest spelling even if a Windows override differs in case.
            inherited_from[material] = path

        record = {
            "relative_path": path,
            "parent_path": parent_path,
            "direct_item_count": directory["direct_image_count"],
            "subtree_item_count": directory["subtree_image_count"],
            "effective": effective,
            "inherited_from": inherited_from,
        }
        resolved.append(record)
        by_directory[key] = record
    return resolved
