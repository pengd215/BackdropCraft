"""Read-only plan preparation. No inference, reservations, database access or writes."""

from __future__ import annotations

import hashlib
import os
import stat
from collections.abc import Callable
from copy import deepcopy
from pathlib import Path, PurePosixPath

from .capabilities import capabilities
from .config import Settings
from .errors import AppError
from .images import LAYOUT_PROFILE, canvas_size, decode_image
from .materials import resolve_directories
from .paths import _check_ancestors, checked_local_path, validate_roots
from .products import require_root
from .scanning import ScanManifest, _modified_at, scan_directory
from .storage import display_name, identifier, read_import

# Never copy exception text/details from a resource reader into public issues.
_MESSAGES = {
    "PRODUCT_EXISTS": "此前生成的成图仍在，提交前请选择跳过或覆盖。",
    "PRODUCT_PROTECTED": "成图目录或文件来源不明，或内容已修改，已保护并跳过。",
    "PRODUCT_DIRECTORY_UNAVAILABLE": "此产品的成图目录不可写，请检查权限后重扫。",
    "SCAN_STALE": "来源清单已改变，请重新扫描并确认。",
    "SCAN_INCOMPLETE": "无法完整复核来源目录，请检查权限后重新扫描。",
    "SCAN_LIMIT_EXCEEDED": "来源目录超过扫描安全上限，请重新选择。",
    "SCAN_NOT_READY": "缺少完整的来源扫描清单。",
    "UNSAFE_PATH": "路径或其祖先不安全，或输入输出目录存在嵌套。",
    "PATH_NOT_FOUND": "本机来源路径不存在，请重新选择。",
    "OUTPUT_CONFLICT": "输出目标已存在或与本计划其他目标冲突，不会覆盖。",
    "OUTPUT_RESERVATION_STALE": (
        "历史任务预留过这个成品名，但成品已不在原位置；确认后会释放预留并重新生成。"
    ),
    "OUTPUT_UNWRITABLE": "输出目录或最近存在的父目录不可写或不可访问。",
    "INPUT_UNREADABLE": "无法读取候选图片，请检查文件权限。",
    "INVALID_IMAGE": "图片损坏或无法安全解码。",
    "UNSUPPORTED_IMAGE_FORMAT": "不支持此图片格式、动画或多页图片。",
    "UPLOAD_TOO_LARGE": "图片文件超出字节限制。",
    "PIXEL_LIMIT_EXCEEDED": "图片或输出画布超出像素限制。",
    "RESOURCE_NOT_FOUND": "引用的图片资源不存在，请重新导入。",
    "RESOURCE_UNAVAILABLE": "已登记的图片副本不可用或内容已改变，请重新导入。",
    "RESOURCE_EXPIRED": "引用的图片资源已过期，请重新导入。",
    "ASSET_ROLE_MISMATCH": "素材类型与配置用途不一致。",
    "ASSET_EXCLUDED": "候选图片与本计划引用的素材身份或原始内容相同，已排除。",
    "OPAQUE_OVERLAY": "实际使用的 Logo 或水印没有透明像素，可能遮挡商品。",
    "NO_PROCESSABLE_IMAGES": "排除素材后没有候选图片可供处理。",
    "MODEL_NOT_READY": "真实模型尚未就绪，当前计划不可提交。",
    "API_KEY_MISSING": "所选外部抠图 API 密钥尚未配置，请到系统设置填写并测试连接。",
    "WORKER_NOT_READY": "图片处理执行器尚未就绪，当前计划不可提交。",
    "CAPABILITIES_CHANGED": "能力版本已改变，请刷新后重新创建计划。",
    "FEATURE_DISABLED": "当前阶段不支持验证成品后跳过。",
}


def _message(code: str) -> str:
    return _MESSAGES.get(code, "预检未通过，请检查配置、资源及运行环境后重试。")


def _error_body(code: str) -> dict:
    return {
        "code": code,
        "message": _message(code),
        "request_id": None,
        "retryable": False,
        "details": [],
    }


def _asset_references(payload: dict) -> list[tuple[str, str]]:
    references = set()
    configurations = [payload["globals"]]
    for override in payload["overrides"]:
        configurations.append(
            {
                role: rule["value"]
                for role in ("background", "logo", "watermark")
                if (rule := override.get(role)) and rule["mode"] == "set"
            }
        )
    for configuration in configurations:
        for role in ("background", "logo", "watermark"):
            value = configuration.get(role)
            if value and "asset_id" in value:
                references.add((value["asset_id"], role))
    return sorted(references)


def _relative_path(value: str) -> PurePosixPath:
    path = PurePosixPath(value)
    if (
        path.is_absolute()
        or value != path.as_posix()
        or ".." in path.parts
        or value == "."
        or "\\" in value
    ):
        raise AppError("UNSAFE_PATH", _message("UNSAFE_PATH"))
    return path


def _output_relative_path(relative: str) -> str:
    """Replace one trailing .png instead of stacking it, so xxx.png still ends in .png."""
    stem, suffix = os.path.splitext(relative)
    if suffix.lower() == ".png":
        relative = stem
    return f"{relative}.png"


def _writable_directory(path: Path) -> None:
    """Check permissions without creating a directory or a probe file."""
    current = checked_local_path(path, must_exist=False)
    while True:
        info = _check_ancestors(current, must_exist=False)
        if info is not None:
            if not stat.S_ISDIR(info.st_mode):
                raise AppError("UNSAFE_PATH", _message("UNSAFE_PATH"))
            if not os.access(current, os.W_OK | os.X_OK):
                raise AppError("OUTPUT_UNWRITABLE", _message("OUTPUT_UNWRITABLE"))
            return
        current = current.parent


def _candidate_stat(root: Path, candidate: dict) -> os.stat_result:
    relative = _relative_path(candidate["relative_path"])
    path = checked_local_path(root.joinpath(*relative.parts))
    info = path.lstat()
    if (
        not stat.S_ISREG(info.st_mode)
        or info.st_size != candidate["bytes"]
        or _modified_at(info.st_mtime_ns) != candidate["modified_at"]
    ):
        raise AppError("SCAN_STALE", _message("SCAN_STALE"))
    return info


def _stat_identity(info: os.stat_result) -> tuple[int, int, int, int]:
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns


def _folder_content(
    root: Path, candidate: dict, identities: set[tuple[int, int]], max_bytes: int
) -> tuple[bytes | None, bool]:
    before = _candidate_stat(root, candidate)
    excluded = (before.st_dev, before.st_ino) in identities
    try:
        if excluded:
            return None, True
        content, _ = read_import(str(root / candidate["relative_path"]), max_bytes)
        return content, False
    finally:
        # Also recheck after failed/oversized reads and identity exclusions.
        after = _candidate_stat(root, candidate)
        if _stat_identity(before) != _stat_identity(after):
            raise AppError("SCAN_STALE", _message("SCAN_STALE"))


def _resource_content(
    resource_id: str, metadata: dict, read_resource: Callable[[str], bytes], max_bytes: int
) -> bytes:
    content = read_resource(resource_id)
    if len(content) > max_bytes:
        raise AppError("UPLOAD_TOO_LARGE", _message("UPLOAD_TOO_LARGE"))
    if hashlib.sha256(content).hexdigest() != metadata["content_sha256"]:
        raise AppError("RESOURCE_UNAVAILABLE", _message("RESOURCE_UNAVAILABLE"))
    return content


def _recount(directories: list[dict], items: list[dict]) -> None:
    by_path = {directory["relative_path"]: directory for directory in directories}
    for directory in directories:
        directory["direct_item_count"] = directory["subtree_item_count"] = 0
    for item in items:
        directory = by_path.get(PurePosixPath(item["relative_path"]).parent.as_posix())
        if directory is not None:
            directory["direct_item_count"] += 1
            directory["subtree_item_count"] += 1
    for directory in sorted(
        directories,
        key=lambda entry: len(PurePosixPath(entry["relative_path"]).parts),
        reverse=True,
    ):
        parent = by_path.get(directory["parent_path"])
        if parent is not None:
            parent["subtree_item_count"] += directory["subtree_item_count"]


def build_plan(
    payload: dict,
    *,
    settings: Settings,
    scan: ScanManifest | None,
    input_root: str | None,
    resources: dict[str, dict],
    read_resource: Callable[[str], bytes],
    runtime: dict,
    check_active: Callable[[], None] | None = None,
    reservation_state: Callable[[list[Path]], list[str]] | None = None,
) -> dict:
    """Freeze observations, not filesystem locks; submission must revalidate.

    ``reservation_state`` classifies absolute output targets as occupied, stale or free.
    It is supplied by the caller because this module never opens the database.
    """
    issues: list[dict] = []
    issue_keys: set[tuple] = set()

    def issue(code, severity="blocking", scope="plan", relative_path=None, field=None):
        key = (code, severity, scope, relative_path, field)
        if key not in issue_keys:
            issue_keys.add(key)
            issues.append(
                {
                    "issue_id": identifier("iss"),
                    "severity": severity,
                    "scope": scope,
                    "code": code,
                    "message": _message(code),
                    "relative_path": relative_path,
                    "field": field,
                }
            )

    engine_id = payload.get("engine", "local")
    engines = runtime.get("engines")
    if isinstance(engines, list):
        if not runtime.get("worker_ready"):
            issue("WORKER_NOT_READY")
        entry = next(
            (item for item in engines if isinstance(item, dict) and item.get("id") == engine_id),
            None,
        )
        if entry is None or not entry.get("ready"):
            reason = (entry or {}).get("reason") or "MODEL_NOT_READY"
            issue(reason if reason in _MESSAGES else "MODEL_NOT_READY", field="/engine")
        runtime_model_id = entry.get("model_id") if entry else None
        runtime_model_digest = entry.get("model_digest") if entry else None
    else:
        # Legacy runtimes only expose the local model.
        for flag, code in (
            ("model_ready", "MODEL_NOT_READY"),
            ("worker_ready", "WORKER_NOT_READY"),
        ):
            if not runtime[flag]:
                issue(code)
        for code in runtime["blocking_reasons"]:
            issue(code)
        if engine_id != "local":
            issue("MODEL_NOT_READY", field="/engine")
        runtime_model_id = runtime["model_id"]
        runtime_model_digest = runtime["model_digest"]
    if payload["expected_capabilities_revision"] != capabilities(settings)["capabilities_revision"]:
        issue("CAPABILITIES_CHANGED", field="/expected_capabilities_revision")
    if payload["skip_policy"] != "never":
        issue("FEATURE_DISABLED", field="/skip_policy")

    product_mode = payload.get("product_mode", False)
    scan_options = {"product_mode": True} if product_mode else {}
    folder = payload["source"]["kind"] == "folder"
    root = None
    source_error = None
    upload_id = None if folder else payload["source"]["upload_id"]
    upload = resources.get(upload_id) if upload_id else None
    if folder:
        candidates = deepcopy(scan.items) if scan is not None else []
        if product_mode:
            selected = set(payload["products"])
            if not selected.issubset({item["product_path"] for item in candidates}):
                raise AppError("PRODUCT_MAPPING_CHANGED", "选择的产品已改变，请重新扫描。")
            candidates = [
                item
                for item in candidates
                if item["product_path"] in selected
                and (
                    not payload.get("repair_path")
                    or item["relative_path"] == payload["repair_path"]
                )
            ]
        source_directories = deepcopy(scan.directories) if scan is not None else []
        if scan is None or input_root is None:
            source_error = "SCAN_NOT_READY"
            issue(source_error, field="/source")
        else:
            try:
                root = checked_local_path(input_root)
                if scan_directory(root, **scan_options).manifest_digest != scan.manifest_digest:
                    issue("SCAN_STALE", field="/source")
            except AppError as error:
                source_error = error.code
                issue(error.code, field="/source")
                if error.code in {"PATH_NOT_FOUND", "UNSAFE_PATH"}:
                    issue("SCAN_STALE", field="/source")
            except OSError:
                source_error = "SCAN_INCOMPLETE"
                issue(source_error, field="/source")
    else:
        if upload is None or upload.get("upload_id") != upload_id or "asset_id" in upload:
            source_error = "RESOURCE_NOT_FOUND"
            issue(source_error, field="/source/upload_id")
        name = display_name(upload.get("original_name") if upload else None)
        candidates = [{"scan_item_id": None, "relative_path": name, "sequence": 1}]
        source_directories = [
            {
                "relative_path": ".",
                "parent_path": None,
                "depth": 0,
                "direct_image_count": 1,
                "subtree_image_count": 1,
            }
        ]

    output_root = None
    try:
        destination = checked_local_path(payload["output_root"], must_exist=False)
        if folder and input_root is not None:
            if product_mode:
                require_root(input_root, destination)
            else:
                validate_roots(input_root, destination)
        if not product_mode:
            _writable_directory(destination)
        output_root = destination
    except AppError as error:
        issue(error.code, field="/output_root")
        if error.code == "OUTPUT_UNWRITABLE":
            # A safe but unwritable root still permits useful target/conflict checks.
            output_root = destination
    except OSError:
        issue("OUTPUT_UNWRITABLE", field="/output_root")

    try:
        directories = resolve_directories(
            source_directories, deepcopy(payload["globals"]), deepcopy(payload["overrides"])
        )
    except AppError as error:
        issue(error.code, field="/overrides")
        directories = []  # Do not fabricate effective configuration after resolution failure.
    by_directory = {entry["relative_path"]: entry for entry in directories}

    asset_hashes: set[str] = set()
    asset_identities: set[tuple[int, int]] = set()
    asset_snapshots: dict[str, dict] = {}
    opaque_assets: set[str] = set()
    for asset_id, role in _asset_references(payload):
        if check_active is not None:
            check_active()
        metadata = resources.get(asset_id)
        if metadata is None or metadata.get("asset_id") != asset_id or "upload_id" in metadata:
            issue("RESOURCE_NOT_FOUND", field=f"/assets/{asset_id}")
            continue
        if metadata.get("role") != role:
            issue("ASSET_ROLE_MISMATCH", field=f"/assets/{asset_id}/{role}")
        if asset_id in asset_snapshots:
            continue
        asset_snapshots[asset_id] = {
            "asset_id": asset_id,
            "role": metadata["role"],
            "content_sha256": metadata["content_sha256"],
        }
        asset_hashes.add(metadata["content_sha256"])
        identity = metadata.get("source_identity")
        if identity is not None:
            asset_identities.add((identity["device"], identity["inode"]))
        try:
            content = _resource_content(asset_id, metadata, read_resource, settings.upload_bytes)
            try:
                decoded = decode_image(content, settings.upload_bytes, settings.input_pixels)
                try:
                    if not decoded.has_alpha:
                        opaque_assets.add(asset_id)
                finally:
                    decoded.image.close()
            finally:
                del content
        except AppError as error:
            issue(error.code, field=f"/assets/{asset_id}")
        except OSError:
            issue("RESOURCE_UNAVAILABLE", field=f"/assets/{asset_id}")

    items = []
    excluded_count = 0
    for candidate in candidates:
        if check_active is not None:
            check_active()
        relative = candidate["relative_path"]
        directory = by_directory.get(PurePosixPath(relative).parent.as_posix())
        item = {
            "scan_item_id": candidate["scan_item_id"],
            "relative_path": relative,
            "sequence": len(items) + 1,
            "content_sha256": None,
            "output_relative_path": _output_relative_path(relative),
            "effective": deepcopy(directory["effective"]) if directory is not None else None,
            "width": None,
            "height": None,
            "output_width": None,
            "output_height": None,
            "preflight_error": None,
        }
        if not folder and output_root is not None:
            from .desktop import number_desktop_output

            number_desktop_output(item, output_root)
        if product_mode:
            item.update(
                {
                    k: candidate[k]
                    for k in (
                        "product_number",
                        "image_number",
                        "product_path",
                        "output_relative_path",
                        "existing",
                        "previous",
                    )
                }
            )
        content = None
        try:
            if source_error is not None:
                raise AppError(source_error, _message(source_error))
            if folder:
                content, excluded = _folder_content(
                    root, candidate, asset_identities, settings.upload_bytes
                )
            else:
                excluded = False
                try:
                    content = _resource_content(
                        upload_id, upload, read_resource, settings.upload_bytes
                    )
                except AppError as error:
                    issue(error.code, field="/source/upload_id")
                    raise
                except OSError:
                    issue("RESOURCE_UNAVAILABLE", field="/source/upload_id")
                    raise AppError(
                        "RESOURCE_UNAVAILABLE", _message("RESOURCE_UNAVAILABLE")
                    ) from None
            digest = hashlib.sha256(content).hexdigest() if content is not None else None
            if folder and (excluded or digest in asset_hashes):
                excluded_count += 1
                issue("ASSET_EXCLUDED", "info", "item", relative)
                continue
            item["content_sha256"] = digest
            decoded = decode_image(content, settings.upload_bytes, settings.input_pixels)
            try:
                item["width"], item["height"] = decoded.image.size
                item["output_width"], item["output_height"] = canvas_size(
                    *decoded.image.size, payload["ratio"], settings.output_pixels
                )
            finally:
                decoded.image.close()
        except (AppError, OSError) as error:
            code = error.code if isinstance(error, AppError) else "INPUT_UNREADABLE"
            if folder and (
                code in {"SOURCE_CHANGED", "PATH_NOT_FOUND", "INVALID_PATH", "UNSAFE_PATH"}
                or isinstance(error, FileNotFoundError)
            ):
                if code == "UNSAFE_PATH":
                    issue(code, scope="item", relative_path=relative)
                code = "SCAN_STALE"
            severity = "blocking" if code in {"SCAN_STALE", "UNSAFE_PATH"} else "warning"
            item["preflight_error"] = _error_body(code)
            issue(code, severity, "item", relative)
        finally:
            del content
        items.append(item)

    # Detect both duplicate targets and file-vs-planned-directory collisions.
    targets: dict[str, list[dict]] = {}
    for item in items:
        key = os.path.normcase(os.path.normpath(item["output_relative_path"]))
        targets.setdefault(key, []).append(item)
    for key, bucket in targets.items():
        conflicts = list(bucket) if len(bucket) > 1 else []
        for parent in Path(key).parents:
            if str(parent) in targets:
                conflicts.extend(bucket)
                conflicts.extend(targets[str(parent)])
        for item in conflicts:
            issue("OUTPUT_CONFLICT", scope="item", relative_path=item["relative_path"])
    planned_targets: list[tuple[dict, Path]] = []
    for item in items:
        relative = item["relative_path"]
        if product_mode and item["existing"] != "new":
            issue(
                "PRODUCT_EXISTS" if item["existing"] == "verified" else "PRODUCT_PROTECTED",
                "info",
                "item",
                relative,
            )
            continue
        try:
            output_relative = _relative_path(item["output_relative_path"])
            if output_root is not None:
                target = checked_local_path(
                    output_root.joinpath(*output_relative.parts), must_exist=False
                )
                if _check_ancestors(target, must_exist=False) is not None:
                    issue("OUTPUT_CONFLICT", scope="item", relative_path=relative)
                _writable_directory(target.parent)
                planned_targets.append((item, target))
        except AppError as error:
            if product_mode and error.code == "OUTPUT_UNWRITABLE":
                item["preflight_error"] = _error_body("PRODUCT_DIRECTORY_UNAVAILABLE")
                issue("PRODUCT_DIRECTORY_UNAVAILABLE", "warning", "item", relative)
            else:
                issue(error.code, scope="item", relative_path=relative, field="/output_root")
        except OSError:
            if product_mode:
                item["preflight_error"] = _error_body("PRODUCT_DIRECTORY_UNAVAILABLE")
                issue("PRODUCT_DIRECTORY_UNAVAILABLE", "warning", "item", relative)
            else:
                issue(
                    "OUTPUT_UNWRITABLE", scope="item", relative_path=relative, field="/output_root"
                )

    # Existing targets are already blocked above via _check_ancestors; this adds the two
    # database-side cases so submission is not the first place the user learns about them.
    if reservation_state is not None and planned_targets:
        states = reservation_state([target for _, target in planned_targets])
        for index, (item, _) in enumerate(planned_targets):
            if states[index] == "occupied":
                issue("OUTPUT_CONFLICT", scope="item", relative_path=item["relative_path"])
            elif states[index] == "stale":
                issue(
                    "OUTPUT_RESERVATION_STALE",
                    "warning",
                    scope="item",
                    relative_path=item["relative_path"],
                )

    _recount(directories, items)
    warned_overlays = set()
    for item in items:
        for role in ("logo", "watermark"):
            overlay = item["effective"].get(role) if item["effective"] else None
            if (
                overlay
                and overlay["asset_id"] in opaque_assets
                and asset_snapshots[overlay["asset_id"]]["role"] == role
            ):
                key = (overlay["asset_id"], role)
                if key not in warned_overlays:
                    warned_overlays.add(key)
                    issue(
                        "OPAQUE_OVERLAY",
                        "warning",
                        "directory",
                        PurePosixPath(item["relative_path"]).parent.as_posix(),
                        f"/{role}",
                    )

    # Full digests retain ns and detect earlier files changing during later decodes.
    if folder and root is not None and scan is not None:
        try:
            if scan_directory(root, **scan_options).manifest_digest != scan.manifest_digest:
                issue("SCAN_STALE", field="/source")
        except AppError as error:
            issue(error.code, field="/source")
            issue("SCAN_STALE", field="/source")
        except OSError:
            issue("SCAN_INCOMPLETE", field="/source")
            issue("SCAN_STALE", field="/source")
    if not items:
        issue("NO_PROCESSABLE_IMAGES")
    verified = sum(i.get("existing") == "verified" for i in items)
    protected = sum(i.get("existing") == "protected" for i in items)
    return {
        "directories": directories,
        "items": items,
        "issues": issues,
        "summary": {
            "candidate_count": len(candidates),
            "excluded_asset_count": excluded_count,
            "total_items": len(items),
            "will_process": len(items) - verified - protected,
            "will_skip": verified + protected,
            **({"existing_count": verified, "protected_count": protected} if product_mode else {}),
            "preflight_failed_items": sum(item["preflight_error"] is not None for item in items),
            "directory_count": len(source_directories),
        },
        "snapshot": {
            "ratio": payload["ratio"],
            "brightness": payload.get("brightness", 100),
            "output_format": payload["output_format"],
            "composition_policy": "expand_canvas",
            "layout_profile_id": LAYOUT_PROFILE["id"],
            "layout_profile": deepcopy(LAYOUT_PROFILE),
            "engine": engine_id,
            "model_id": runtime_model_id,
            "model_digest": runtime_model_digest,
            "pipeline_version": runtime["pipeline_version"],
            "manifest_digest": scan.manifest_digest if folder and scan is not None else None,
            "assets": list(asset_snapshots.values()),
        },
    }
