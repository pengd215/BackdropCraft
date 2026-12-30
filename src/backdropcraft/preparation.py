import base64
import hashlib
import hmac
import json
import logging
import os
import sqlite3
import stat
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict
from pathlib import PurePosixPath

from .capabilities import capabilities
from .errors import AppError
from .jobs import reservation_states
from .materials import validate_relative_path
from .paths import _local_path, checked_local_path
from .planning import build_plan
from .scanning import ScanManifest, scan_directory
from .security import utc_timestamp
from .storage import Store, device_from_storage, identifier, is_expired

logger = logging.getLogger(__name__)
MAX_PREPARATIONS = 8


class PreparationService:
    def __init__(self, store: Store, runtime=None):
        self.store = store
        self.runtime = runtime
        self._lock = threading.RLock()
        self._stopping = threading.Event()
        self._futures = set()
        self._recover()
        with store.connect() as connection:
            self._cursor_secret = bytes.fromhex(
                connection.execute(
                    "SELECT value FROM application_metadata WHERE key = 'cursor_secret'"
                ).fetchone()["value"]
            )
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="preparation")

    def _recover(self):
        with self.store._write_lock, self.store.connect() as connection:
            for row in connection.execute("SELECT * FROM preparations").fetchall():
                metadata = json.loads(row["metadata"])
                if metadata["status"] in {"queued", "scanning", "preparing"}:
                    error = AppError(
                        "SCAN_INTERRUPTED" if row["kind"] == "scan" else "PLAN_INTERRUPTED",
                        "准备操作已中断，请重新创建。",
                        409,
                    )
                    metadata.update(
                        status="failed",
                        revision=metadata["revision"] + 1,
                        error=error.payload(row["request_id"])["error"],
                    )
                    if row["kind"] == "scan":
                        metadata.update(
                            current_directory=None, completed_at=utc_timestamp(time.time())
                        )
                    connection.execute(
                        "UPDATE preparations SET metadata = ? WHERE id = ?",
                        (json.dumps(metadata), row["id"]),
                    )

    def active(self) -> bool:
        with self._lock:
            return bool(self._futures)

    def close(self):
        with self._lock:
            self._stopping.set()
        self._executor.shutdown(wait=True, cancel_futures=True)
        self._recover()

    def _row(self, connection, resource_id: str, kind: str):
        row = connection.execute(
            "SELECT * FROM preparations WHERE id = ? AND kind = ?", (resource_id, kind)
        ).fetchone()
        if row is None:
            raise AppError("NOT_FOUND", "准备资源不存在。", 404)
        return row

    def _metadata(self, connection, row) -> dict:
        metadata = json.loads(row["metadata"])
        if (
            row["kind"] == "plan"
            and metadata["status"] == "ready"
            and is_expired(metadata["expires_at"])
        ):
            metadata.update(status="expired", revision=metadata["revision"] + 1)
            connection.execute(
                "UPDATE preparations SET metadata = ? WHERE id = ?",
                (json.dumps(metadata), row["id"]),
            )
        return metadata

    def get(self, resource_id: str, kind: str) -> dict:
        with self.store._write_lock, self.store.connect() as connection:
            return self._metadata(connection, self._row(connection, resource_id, kind))

    def _plan_resources(self, connection, payload: dict) -> dict:
        required = {}
        for role, value in payload["globals"].items():
            if value is not None and "asset_id" in value:
                required.setdefault(value["asset_id"], set()).add(role)
        for override in payload["overrides"]:
            for role in ("background", "logo", "watermark"):
                rule = override.get(role, {})
                value = rule.get("value")
                if rule.get("mode") == "set" and value and "asset_id" in value:
                    required.setdefault(value["asset_id"], set()).add(role)
        resources = {}
        for resource_id, roles in required.items():
            metadata = self.store.resource_metadata(connection, resource_id, "asset")
            if roles != {metadata["role"]}:
                raise AppError("ASSET_ROLE_MISMATCH", "素材角色与使用位置不匹配。", 422)
            if is_expired(metadata["expires_at"]):
                raise AppError("RESOURCE_EXPIRED", "素材已过期，请重新导入。", 410)
            source = connection.execute(
                "SELECT device, inode FROM resource_sources WHERE resource_id = ?", (resource_id,)
            ).fetchone()
            if source:
                metadata["source_identity"] = {
                    "device": device_from_storage(source["device"]),
                    "inode": int(source["inode"]),
                }
            resources[resource_id] = metadata
        if payload["source"]["kind"] == "single":
            upload_id = payload["source"]["upload_id"]
            metadata = self.store.resource_metadata(connection, upload_id, "upload")
            if is_expired(metadata["expires_at"]):
                raise AppError("RESOURCE_EXPIRED", "商品输入已过期，请重新上传。", 410)
            resources[upload_id] = metadata
        return resources

    def submit(self, kind: str, payload: dict, scope: str, request_id: str):
        fingerprint = hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()
        with self._lock, self.store._write_lock, self.store.connect() as connection:
            replay = self.store.replay(connection, scope, fingerprint)
            if replay:
                return replay
            if self._stopping.is_set():
                raise AppError("SERVICE_STOPPING", "服务正在停止。", 503, retryable=True)
            if len(self._futures) >= MAX_PREPARATIONS:
                raise AppError(
                    "PREPARATION_BUSY", "准备队列已满，请稍后重试原请求。", 429, retryable=True
                )
            values = json.loads(json.dumps(payload))
            context = {"request": values}
            resources = {}
            now = time.time()
            resource_id = identifier("scn" if kind == "scan" else "pln")
            metadata = {
                f"{kind}_id": resource_id,
                "status": "queued",
                "revision": 1,
                "created_at": utc_timestamp(now),
                "expires_at": None,
                "error": None,
            }
            if kind == "scan":
                root = checked_local_path(values["input_root"])
                if not stat.S_ISDIR(root.lstat().st_mode) or not os.access(root, os.R_OK | os.X_OK):
                    raise AppError("UNSAFE_PATH", "输入必须是可读的本机目录。", 422)
                values["input_root"] = str(root)
                if values.get("product_mode"):
                    metadata.update(
                        product_mode=True,
                        auto_number=values["auto_number"],
                        start_number=values["start_number"],
                    )
                metadata.update(
                    input_root=str(root),
                    discovered_images=0,
                    total_images=None,
                    current_directory=None,
                    directory_count=0,
                    ignored_non_images=0,
                    skipped_links=0,
                    manifest_digest=None,
                    completed_at=None,
                )
            else:
                current = capabilities(self.store.settings)
                if self.runtime is not None:
                    current["runtime"] = self.runtime()
                if values["expected_capabilities_revision"] != current["capabilities_revision"]:
                    raise AppError(
                        "CAPABILITIES_CHANGED", "处理能力已改变，请刷新后重新预检。", 409
                    )
                values["output_root"] = str(_local_path(values["output_root"]))
                if values["source"]["kind"] == "folder":
                    scan_row = self._row(connection, values["source"]["scan_id"], "scan")
                    scan = json.loads(scan_row["metadata"])
                    if scan["status"] != "completed":
                        raise AppError("SCAN_NOT_READY", "扫描尚未完成，无法生成计划。", 409)
                    if bool(values.get("product_mode")) != bool(scan.get("product_mode")):
                        raise AppError("VALIDATION_ERROR", "扫描和处理模式不同，请重新扫描。")
                    if is_expired(scan["expires_at"]):
                        raise AppError("SCAN_EXPIRED", "扫描已过期，请重新扫描。", 410)
                resources = self._plan_resources(connection, values)
                context.update(resources=resources, runtime=current["runtime"])
                metadata.update(
                    source=values["source"],
                    output_root=values["output_root"],
                    material_mode=values["material_mode"],
                    ready_at=None,
                    summary=None,
                    snapshot=None,
                    issue_counts={"blocking": 0, "warning": 0, "info": 0},
                    job_id=None,
                )
            encoded = json.dumps(metadata, ensure_ascii=False)
            connection.execute(
                "INSERT INTO preparations VALUES (?, ?, ?, ?, NULL, ?)",
                (resource_id, kind, encoded, json.dumps(context), request_id),
            )
            connection.executemany(
                "INSERT INTO preparation_refs VALUES (?, ?)",
                [(resource_id, item) for item in resources],
            )
            connection.execute(
                "INSERT INTO idempotency VALUES (?, ?, ?, ?)", (scope, fingerprint, 202, encoded)
            )
            connection.commit()
            future = self._executor.submit(self._run, resource_id, kind)
            self._futures.add(future)
            future.add_done_callback(self._finished)
            return 202, metadata, False

    def _finished(self, future):
        with self._lock:
            self._futures.discard(future)
        if not future.cancelled() and future.exception() is not None:
            logger.error("Preparation persistence failed", exc_info=future.exception())

    def _update(self, resource_id: str, kind: str, fields: dict, result=None):
        with self.store._write_lock, self.store.connect() as connection:
            row = self._row(connection, resource_id, kind)
            metadata = json.loads(row["metadata"])
            metadata.update(fields, revision=metadata["revision"] + 1)
            connection.execute(
                "UPDATE preparations SET metadata = ?, result = ? WHERE id = ?",
                (
                    json.dumps(metadata),
                    json.dumps(result) if result is not None else row["result"],
                    resource_id,
                ),
            )

    def _run(self, resource_id: str, kind: str):
        with self.store.connect() as connection:
            row = self._row(connection, resource_id, kind)
            context = json.loads(row["payload"])
        try:
            self._check_stopping(kind)
            self._update(
                resource_id, kind, {"status": "scanning" if kind == "scan" else "preparing"}
            )
            if kind == "scan":
                last_progress = 0.0

                def progress(fields):
                    nonlocal last_progress
                    self._check_stopping(kind)
                    now = time.monotonic()
                    if now - last_progress >= 0.1:
                        self._update(resource_id, kind, fields)
                        last_progress = now

                options = context["request"]
                extra = {}
                if options.get("product_mode"):
                    from .products import scan_products

                    root = checked_local_path(options["input_root"])
                    manifest = scan_directory(root, on_progress=progress, product_mode=True)
                    with self.store.connect() as conn:
                        scan_products(conn, root, manifest, options)
                    extra["inaccessible_paths"] = manifest.inaccessible_paths
                    extra["unowned_folders"] = manifest.unowned_folders
                else:
                    manifest = scan_directory(options["input_root"], on_progress=progress)
                self._check_stopping(kind)
                now = time.time()
                self._update(
                    resource_id,
                    kind,
                    {
                        "status": "completed",
                        **extra,
                        "total_images": len(manifest.items),
                        "discovered_images": len(manifest.items),
                        "current_directory": None,
                        "directory_count": len(manifest.directories),
                        "ignored_non_images": manifest.ignored_non_images,
                        "skipped_links": manifest.skipped_links,
                        "manifest_digest": manifest.manifest_digest,
                        "completed_at": utc_timestamp(now),
                        "expires_at": utc_timestamp(now + 86400),
                    },
                    asdict(manifest),
                )
            else:
                payload = context["request"]
                scan = None
                input_root = None
                if payload["source"]["kind"] == "folder":
                    with self.store.connect() as connection:
                        scan_row = self._row(connection, payload["source"]["scan_id"], "scan")
                        scan = ScanManifest(**json.loads(scan_row["result"]))
                        input_root = json.loads(scan_row["metadata"])["input_root"]
                        if payload.get("product_mode"):
                            from .products import classify

                            root = checked_local_path(input_root)
                            for candidate in scan.items:
                                candidate["existing"], candidate["previous"] = classify(
                                    connection, root, candidate
                                )

                def reservation_state(targets):
                    # Submission re-checks reservations under the writer lock; the plan
                    # only wants to warn early, so a busy database must not fail it.
                    try:
                        with self.store.connect() as connection:
                            return reservation_states(connection, targets)
                    except sqlite3.OperationalError:
                        return ["free"] * len(targets)

                result = build_plan(
                    payload,
                    settings=self.store.settings,
                    scan=scan,
                    input_root=input_root,
                    resources=context["resources"],
                    read_resource=self.store.read_resource,
                    runtime=context["runtime"],
                    check_active=lambda: self._check_stopping(kind),
                    reservation_state=reservation_state,
                )
                self._check_stopping(kind)
                for item in result["items"]:
                    if item["preflight_error"] is not None:
                        item["preflight_error"]["request_id"] = row["request_id"]
                counts = {
                    severity: sum(issue["severity"] == severity for issue in result["issues"])
                    for severity in ("blocking", "warning", "info")
                }
                ready = counts["blocking"] == 0
                now = time.time()
                self._update(
                    resource_id,
                    kind,
                    {
                        "status": "ready" if ready else "invalid",
                        "summary": result["summary"],
                        "snapshot": result["snapshot"],
                        "issue_counts": counts,
                        "ready_at": utc_timestamp(now) if ready else None,
                        "expires_at": utc_timestamp(now + 1800) if ready else None,
                    },
                    result,
                )
        except Exception as error:
            if not isinstance(error, AppError):
                logger.exception("Preparation failed: %s", resource_id)
                error = AppError("INTERNAL_ERROR", "准备操作失败，请查看本地日志。", 500)
            fields = {"status": "failed", "error": error.payload(row["request_id"])["error"]}
            if kind == "scan":
                fields.update(current_directory=None, completed_at=utc_timestamp(time.time()))
            self._update(resource_id, kind, fields)

    def _check_stopping(self, kind: str):
        if self._stopping.is_set():
            raise AppError(
                "SCAN_INTERRUPTED" if kind == "scan" else "PLAN_INTERRUPTED",
                "准备操作已中断，请重新创建。",
                409,
            )

    def list_records(
        self,
        resource_id: str,
        kind: str,
        collection: str,
        *,
        limit: int = 50,
        cursor: str | None = None,
        **filters,
    ):
        for name in ("parent_path", "directory"):
            if filters.get(name) is not None:
                try:
                    validate_relative_path(filters[name])
                except ValueError as error:
                    raise AppError(
                        "INVALID_REQUEST", "目录筛选必须是安全的相对路径。", 422
                    ) from error
        if "include_descendants" in filters and filters.get("directory") is None:
            raise AppError("INVALID_REQUEST", "include_descendants 必须同时提供 directory。", 422)
        with self.store._write_lock, self.store.connect() as connection:
            row = self._row(connection, resource_id, kind)
            metadata = self._metadata(connection, row)
            if kind == "scan" and metadata["status"] != "completed":
                raise AppError("SCAN_NOT_READY", "扫描尚未完成。", 409)
            if (
                kind == "plan"
                and collection == "directories"
                and metadata["status"] in {"queued", "preparing", "failed"}
            ):
                raise AppError("PLAN_NOT_READY", "计划尚无可查询的生效目录。", 409)
            result = json.loads(row["result"]) if row["result"] else {}
            records = result.get(collection, [])
            if filters.get("parent_path") is not None:
                parent = os.path.normcase(filters["parent_path"])
                records = [
                    item
                    for item in records
                    if item.get("parent_path") is not None
                    and os.path.normcase(item["parent_path"]) == parent
                ]
            if filters.get("directory") is not None:
                directory = os.path.normcase(filters["directory"])
                descendants = filters.get("include_descendants", False)

                def matches(item):
                    parent = os.path.normcase(str(PurePosixPath(item["relative_path"]).parent))
                    return (
                        parent == directory
                        or descendants
                        and (
                            directory == "." or parent.startswith(directory + os.path.normcase("/"))
                        )
                    )

                records = [item for item in records if matches(item)]
            if filters.get("severity") is not None:
                records = [item for item in records if item["severity"] == filters["severity"]]
            scope = hashlib.sha256(
                json.dumps(
                    [resource_id, collection, filters, metadata["revision"]], sort_keys=True
                ).encode()
            ).hexdigest()
            offset = self._decode_cursor(cursor, scope) if cursor is not None else 0
            if offset > len(records):
                raise AppError("INVALID_CURSOR", "分页游标超出范围。", 400)
            end = offset + limit
            next_cursor = self._encode_cursor(end, scope) if end < len(records) else None
            return {
                "items": records[offset:end],
                "next_cursor": next_cursor,
                "total": len(records),
                "revision": metadata["revision"],
            }

    def _encode_cursor(self, offset, scope):
        body = json.dumps([offset, scope], separators=(",", ":")).encode()
        signature = hmac.digest(self._cursor_secret, body, "sha256")
        return base64.urlsafe_b64encode(signature + body).decode().rstrip("=")

    def _decode_cursor(self, cursor, scope):
        try:
            if not cursor or len(cursor) > 1024:
                raise ValueError
            raw = base64.b64decode(cursor + "=" * (-len(cursor) % 4), altchars=b"-_", validate=True)
            signature, body = raw[:32], raw[32:]
            if not hmac.compare_digest(signature, hmac.digest(self._cursor_secret, body, "sha256")):
                raise ValueError
            offset, previous_scope = json.loads(body)
            if type(offset) is not int or offset < 0 or previous_scope != scope:
                raise ValueError
            return offset
        except (ValueError, TypeError, UnicodeError) as error:
            raise AppError("INVALID_CURSOR", "分页游标无效或筛选/版本已改变。", 400) from error
