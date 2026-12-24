"""Synchronous, bounded metadata scanning; no decoding and no filesystem writes."""

from __future__ import annotations

import hashlib
import json
import os
import re
import stat
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

from .errors import AppError
from .paths import _check_ancestors, _is_link, _local_path

IMAGE_EXTENSIONS = frozenset({".jpg", ".jpeg", ".png", ".bmp", ".webp"})
MAX_CANDIDATES = 2_000
MAX_DIRECTORIES = 10_000  # Includes the root and bounds empty-directory trees.
MAX_ENTRIES = 100_000  # Includes ignored files and links, but not the root.


@dataclass
class ScanManifest:
    items: list[dict]
    directories: list[dict]
    ignored_non_images: int
    manifest_digest: str
    skipped_links: int = 0
    inaccessible_paths: list[str] = field(default_factory=list)
    unowned_folders: list[str] = field(default_factory=list)


def _natural_key(name: str) -> tuple:
    return tuple(
        (1, int(part)) if part.isascii() and part.isdigit() else (0, part.casefold())
        for part in re.split(r"([0-9]+)", name)
    )


def _modified_at(mtime_ns: int) -> str:
    seconds, nanoseconds = divmod(mtime_ns, 1_000_000_000)
    instant = datetime.fromtimestamp(seconds, UTC).replace(microsecond=nanoseconds // 1_000)
    return instant.isoformat(timespec="microseconds").replace("+00:00", "Z")


def scan_directory(
    root: str | Path,
    max_candidates: int = MAX_CANDIDATES,
    *,
    product_mode: bool = False,
    on_progress: Callable[[dict], None] | None = None,
) -> ScanManifest:
    """Metadata is not an atomic snapshot; executors must revalidate before use."""
    if (
        isinstance(max_candidates, bool)
        or not isinstance(max_candidates, int)
        or not 0 <= max_candidates <= MAX_CANDIDATES
    ):
        raise AppError("SCAN_LIMIT_EXCEEDED", "候选图片上限必须为 0 到 2000 的整数。", 422)

    root_path = _local_path(root)
    try:
        root_info = _check_ancestors(root_path)
    except FileNotFoundError:
        raise AppError("PATH_NOT_FOUND", "扫描根目录不存在。", 422) from None
    except (OSError, ValueError):
        raise AppError("SCAN_INCOMPLETE", "无法读取扫描根目录，扫描不完整。", 422) from None
    if root_info is None or not stat.S_ISDIR(root_info.st_mode):
        raise AppError("UNSAFE_PATH", "扫描根路径必须是已存在的本机目录。", 422)

    inaccessible = []
    unowned = []
    if product_mode and root_path.name == "产品成图":
        raise AppError("UNSAFE_PATH", "请选择产品总目录，不能直接扫描成图目录。")
    items: list[dict] = []
    directories: list[dict] = []
    parent_indices: list[int | None] = []
    stack: list[tuple[Path, int | None]] = [(root_path, None)]
    ignored_non_images = skipped_links = candidate_count = entry_count = 0
    directory_count = 1
    digest = hashlib.sha256(b"backdropcraft-scan-v1\n")

    def add_digest(record: list) -> None:
        # JSON record boundaries make paths containing newlines unambiguous.
        digest.update(json.dumps(record, ensure_ascii=True, separators=(",", ":")).encode("ascii"))
        digest.update(b"\n")

    def sort_key(path: Path) -> tuple:
        return _natural_key(path.name), path.relative_to(root_path).as_posix()

    def readable_entries(directory):
        try:
            iterator = os.scandir(directory)
        except PermissionError:
            if not product_mode or directory == root_path:
                raise
            inaccessible.append(directory.relative_to(root_path).as_posix())
            return
        with iterator as entries:
            yield from entries

    try:
        while stack:
            directory, parent_index = stack.pop()
            # A queued directory may have turned into a redirect since discovery.
            info = directory.lstat()
            if _is_link(info):
                if parent_index is None:
                    raise AppError("UNSAFE_PATH", "扫描根目录不能是链接或重解析点。", 422)
                skipped_links += 1
                continue
            if not stat.S_ISDIR(info.st_mode):
                raise AppError("SCAN_INCOMPLETE", "扫描期间目录类型发生变化，请重新扫描。", 422)
            _check_ancestors(directory)

            relative_directory = directory.relative_to(root_path).as_posix()
            if on_progress is not None:
                on_progress(
                    {
                        "current_directory": relative_directory,
                        "directory_count": len(directories),
                        "discovered_images": len(items),
                        "ignored_non_images": ignored_non_images,
                        "skipped_links": skipped_links,
                    }
                )
            directory_index = len(directories)
            record = {
                "relative_path": relative_directory,
                "parent_path": None
                if parent_index is None
                else directories[parent_index]["relative_path"],
                "depth": 0 if parent_index is None else directories[parent_index]["depth"] + 1,
                "direct_image_count": 0,
                "subtree_image_count": 0,
            }
            directories.append(record)
            parent_indices.append(parent_index)
            image_paths: list[Path] = []
            child_directories: list[Path] = []

            # Close iterators before descending to keep the number of handles bounded.
            for entry in readable_entries(directory):
                entry_count += 1
                if entry_count > MAX_ENTRIES:
                    raise AppError("SCAN_LIMIT_EXCEEDED", "扫描条目数超过安全上限。", 422)
                path = directory / entry.name
                # Do not use cached DirEntry.stat/is_file/is_dir results.
                try:
                    entry_info = path.lstat()
                except PermissionError:
                    if not product_mode:
                        raise
                    inaccessible.append(path.relative_to(root_path).as_posix())
                    continue
                if _is_link(entry_info):
                    skipped_links += 1
                elif stat.S_ISDIR(entry_info.st_mode):
                    if path.name == "产品成图":
                        from .products import managed

                        if managed(path):
                            continue
                        if product_mode:
                            unowned.append(path.relative_to(root_path).as_posix())
                            continue
                    directory_count += 1
                    if directory_count > MAX_DIRECTORIES:
                        raise AppError("SCAN_LIMIT_EXCEEDED", "扫描目录数超过安全上限。", 422)
                    child_directories.append(path)
                elif (
                    stat.S_ISREG(entry_info.st_mode) and path.suffix.casefold() in IMAGE_EXTENSIONS
                ):
                    candidate_count += 1
                    if candidate_count > max_candidates:
                        raise AppError("SCAN_LIMIT_EXCEEDED", "候选图片数超过扫描上限。", 422)
                    image_paths.append(path)
                else:
                    ignored_non_images += 1

            # A directory/ancestor replaced during enumeration invalidates it.
            final_directory_info = _check_ancestors(directory)
            if final_directory_info is None or not stat.S_ISDIR(final_directory_info.st_mode):
                raise AppError("SCAN_INCOMPLETE", "扫描期间目录类型发生变化，请重新扫描。", 422)
            if (info.st_dev, info.st_ino) != (
                final_directory_info.st_dev,
                final_directory_info.st_ino,
            ):
                raise AppError("SCAN_INCOMPLETE", "扫描期间目录被替换，请重新扫描。", 422)

            for path in sorted(image_paths, key=sort_key):
                # Recheck ancestors and obtain fresh metadata after sorting.
                _check_ancestors(directory)
                file_info = path.lstat()
                if _is_link(file_info):
                    skipped_links += 1
                    continue
                if not stat.S_ISREG(file_info.st_mode):
                    raise AppError(
                        "SCAN_INCOMPLETE", "扫描期间候选文件类型发生变化，请重新扫描。", 422
                    )
                relative_path = path.relative_to(root_path).as_posix()
                items.append(
                    {
                        "scan_item_id": str(uuid4()),
                        "relative_path": relative_path,
                        "sequence": len(items) + 1,
                        "bytes": file_info.st_size,
                        "modified_at": _modified_at(file_info.st_mtime_ns),
                    }
                )
                record["direct_image_count"] += 1
                # The digest retains nanoseconds even though display timestamps do not.
                add_digest(["file", relative_path, file_info.st_size, file_info.st_mtime_ns])

            record["subtree_image_count"] = record["direct_image_count"]
            stack.extend(
                (child, directory_index)
                for child in sorted(child_directories, key=sort_key, reverse=True)
            )
    except (OSError, ValueError, OverflowError):
        raise AppError(
            "SCAN_INCOMPLETE", "无法完整读取目录或文件元信息，请检查权限后重新扫描。", 422
        ) from None

    # Reverse preorder accumulates children before their parents, without recursion.
    for index in range(len(directories) - 1, -1, -1):
        parent = parent_indices[index]
        if parent is not None:
            directories[parent]["subtree_image_count"] += directories[index]["subtree_image_count"]
    for record in directories:
        add_digest(
            [
                "directory",
                record["relative_path"],
                record["parent_path"],
                record["depth"],
                record["direct_image_count"],
                record["subtree_image_count"],
            ]
        )

    for denied_path in sorted(inaccessible):
        add_digest(["inaccessible", denied_path])

    return ScanManifest(
        items=items,
        directories=directories,
        ignored_non_images=ignored_non_images,
        manifest_digest=digest.hexdigest(),
        skipped_links=skipped_links,
        unowned_folders=unowned,
        inaccessible_paths=sorted(inaccessible),
    )
