from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import time
from collections.abc import Callable
from contextlib import contextmanager
from datetime import UTC, date, datetime, timedelta
from datetime import time as daytime
from pathlib import Path, PurePosixPath

from . import products
from .capabilities import capabilities
from .desktop import desktop_name
from .errors import AppError
from .materials import validate_relative_path
from .outputs import _check_directories, _prepare_directories
from .paths import checked_local_path, validate_roots
from .planning import _asset_references, _output_relative_path, _writable_directory
from .scanning import scan_directory
from .security import utc_timestamp
from .storage import Store, identifier, is_expired, read_import

ACTIVE = {"preparing_model", "running", "cancelling"}
ITEM_STATES = (
    "pending",
    "processing",
    "succeeded",
    "failed",
    "skipped",
    "cancelled",
    "interrupted",
)
JOB_STATES = ACTIVE | {
    "queued",
    "completed",
    "partial_failed",
    "failed",
    "cancelled",
    "interrupted",
}
STAGES = ("reading", "removing_background", "compositing", "saving")
MEDIA_KINDS = {
    "input_thumbnail",
    "input_preview",
    "output_thumbnail",
    "output_preview",
    "output_content",
}


def _dump(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def _fingerprint(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def _now():
    return utc_timestamp(time.time())


def _clock():
    if os.name == "nt":
        import ctypes

        ticks = ctypes.c_ulonglong()
        if ctypes.windll.kernel32.QueryUnbiasedInterruptTime(ctypes.byref(ticks)):
            return ticks.value * 100
    return time.monotonic_ns()


def _instant(value):
    try:
        instant = datetime.fromisoformat(value)
        if instant.tzinfo is None:
            raise ValueError
        return instant.astimezone(UTC)
    except (ValueError, TypeError, OverflowError):
        raise AppError("VALIDATION_ERROR", "时间必须是带时区的 RFC 3339 时间。", 422) from None


def _path_key(path):
    return os.path.normcase(os.path.realpath(path))


OPEN_JOB_STATES = ACTIVE | {"queued"}


def _parents(key):
    return {str(parent) for parent in Path(key).parents}


def _colliding(key, reserved):
    """Reserved keys that cannot share the tree with this target: equal or nested."""
    parents = _parents(key)
    return {
        other for other in reserved if other == key or other in parents or key in _parents(other)
    }


def _name_is_free(key):
    """Whether the filesystem can be seen well enough to prove this name is absent.

    The volume anchor must be listable, otherwise an offline or unmounted drive looks
    exactly like a deleted file; past that, any missing path component proves absence.
    """
    target = Path(key)
    try:
        return Path(target.anchor).is_dir() and not target.exists()
    except OSError:
        return False


def _reservation_partition(connection, wanted, reusable=None):
    """Split the reservations touching these targets into live claims and stale ones.

    A published image keeps its reservation as the ownership record of that name. Once
    the file is verifiably gone from a readable directory the claim protects nothing, so
    submission may retake the name instead of blocking the user forever.
    """
    reusable = reusable or {}
    wanted = {str(key) for key in wanted}
    ancestors = {parent for key in wanted for parent in _parents(key)}
    live, stale = set(), set()
    for row in connection.execute(
        """
        SELECT r.path_key AS path_key, r.item_id AS item_id, i.receipt AS receipt,
               json_extract(j.metadata, '$.status') AS job_status
        FROM output_reservations AS r
        JOIN job_items AS i ON i.id = r.item_id
        JOIN jobs AS j ON j.id = r.job_id
        """
    ):
        key = _path_key(row["path_key"])
        if reusable.get(row["item_id"]) == key:
            continue
        if (
            key not in wanted
            and key not in ancestors
            and not any(key.startswith(f"{parent}{os.sep}") for parent in wanted)
        ):
            continue
        published = row["receipt"] is not None
        finished = row["job_status"] is not None and row["job_status"] not in OPEN_JOB_STATES
        if published and finished and _name_is_free(key):
            stale.add(key)
        else:
            live.add(key)
    return live, stale


def reservation_states(connection, targets):
    """Classify absolute output targets as occupied, stale or free, in input order."""
    keys = [str(_path_key(target)) for target in targets]
    live, stale = _reservation_partition(connection, keys)
    return [
        "occupied" if _colliding(key, live) else "stale" if _colliding(key, stale) else "free"
        for key in keys
    ]


def _public(metadata):
    return {key: value for key, value in metadata.items() if not key.startswith("_")}


def _counts(items):
    result = dict.fromkeys(ITEM_STATES, 0)
    for item in items:
        result[item["status"]] += 1
    return {"total": len(items), **result}


def _in_directory(relative, directory, descendants=False):
    parent = os.path.normcase(PurePosixPath(relative).parent.as_posix())
    directory = os.path.normcase(directory)
    return (
        parent == directory
        or descendants
        and (directory == "." or parent.startswith(directory + os.path.normcase("/")))
    )


class JobService:
    def __init__(self, store: Store, runtime: Callable[[], dict] | None = None):
        self.store = store
        self.runtime = runtime or (lambda: {"worker_ready": False})
        with store.connect() as connection:
            self._cursor_secret = bytes.fromhex(
                connection.execute(
                    "SELECT value FROM application_metadata WHERE key = 'cursor_secret'"
                ).fetchone()["value"]
            )

    @contextmanager
    def _transaction(self, write=False):
        with self.store.connect() as connection:
            connection.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            yield connection

    @staticmethod
    def _row(connection, table, resource_id):
        row = connection.execute(f"SELECT * FROM {table} WHERE id = ?", (resource_id,)).fetchone()
        if row is None:
            raise AppError("RESOURCE_NOT_FOUND", "任务资源不存在。", 404)
        return row

    @staticmethod
    def _save(connection, table, resource_id, metadata):
        connection.execute(
            f"UPDATE {table} SET metadata = ? WHERE id = ?", (_dump(metadata), resource_id)
        )

    @staticmethod
    def _queue_state(connection):
        return json.loads(
            connection.execute(
                "SELECT value FROM application_metadata WHERE key = 'queue_state'"
            ).fetchone()["value"]
        )

    def _bump_queue(self, connection, **changes):
        state = self._queue_state(connection)
        state.update(changes, revision=state["revision"] + 1)
        connection.execute(
            "UPDATE application_metadata SET value = ? WHERE key = 'queue_state'", (_dump(state),)
        )
        return state

    @staticmethod
    def _preferences(connection):
        row = connection.execute(
            "SELECT value FROM application_metadata WHERE key = 'preferences'"
        ).fetchone()
        return json.loads(row["value"]) if row else {"language": "zh-CN", "single_priority": True}

    def preferences(self):
        with self._transaction() as connection:
            return self._preferences(connection)

    def save_preferences(self, payload, scope):
        fingerprint = _fingerprint(payload)
        with self._transaction(True) as connection:
            replay = self.store.replay(connection, scope, fingerprint)
            if replay:
                return replay
            previous = self._preferences(connection)
            connection.execute(
                "INSERT OR REPLACE INTO application_metadata VALUES ('preferences', ?)",
                (_dump(payload),),
            )
            if payload["single_priority"] != previous["single_priority"]:
                # A recovery confirmation must describe the current dispatch order.
                self._bump_queue(connection)
            connection.execute(
                "INSERT INTO idempotency VALUES (?, ?, 200, ?)",
                (scope, fingerprint, _dump(payload)),
            )
            return 200, payload, False

    def _touch(self, connection, job_id, **changes):
        metadata = json.loads(self._row(connection, "jobs", job_id)["metadata"])
        metadata.update(changes, revision=metadata["revision"] + 1, updated_at=_now())
        self._save(connection, "jobs", job_id, metadata)
        self._bump_queue(connection)

    @staticmethod
    def _item_rows(connection, job_id):
        return connection.execute(
            "SELECT * FROM job_items WHERE job_id = ? ORDER BY sequence", (job_id,)
        ).fetchall()

    @staticmethod
    def _run_rows(connection):
        return connection.execute("SELECT * FROM job_runs ORDER BY sequence").fetchall()

    def _waiting_runs(self, connection):
        """Keep submission sequence immutable. Display and claim in the same priority order."""
        priority = self._preferences(connection)["single_priority"]
        return connection.execute(
            """
            SELECT r.id, r.job_id
            FROM job_runs AS r JOIN jobs AS j ON j.id = r.job_id
            WHERE json_extract(r.metadata, '$.status') = 'queued'
            ORDER BY CASE WHEN ? AND json_extract(j.metadata, '$.type') = 'single'
                          THEN 0 ELSE 1 END, r.sequence
            """,
            (priority,),
        )

    def _current_run(self, connection, job_id):
        row = connection.execute(
            "SELECT * FROM job_runs WHERE job_id = ? ORDER BY sequence DESC LIMIT 1", (job_id,)
        ).fetchone()
        if row is None:
            raise AppError("INVALID_JOB_STATE", "任务缺少执行轮次。", 409)
        return row, json.loads(row["metadata"])

    def _assert_active(self, connection, job_id):
        row, run = self._current_run(connection, job_id)
        if run["status"] not in ACTIVE:
            raise AppError("INVALID_JOB_STATE", "任务当前没有活动执行轮次。", 409)
        return row, run

    @staticmethod
    def _checkpoint(metadata, advance=True):
        tick = _clock()
        if advance and metadata.get("_tick") is not None:
            metadata["_elapsed_ms"] += max(0, tick - metadata["_tick"]) / 1_000_000
        metadata["_tick"] = tick

    @staticmethod
    def _elapsed(metadata, active):
        elapsed = metadata.get("_elapsed_ms", 0)
        if active and metadata.get("_tick") is not None:
            elapsed += max(0, _clock() - metadata["_tick"]) / 1_000_000
        return round(elapsed, 3)

    def _run_view(self, connection, row, items=None):
        run = json.loads(row["metadata"])
        result = _public(run)
        result["queue_sequence"] = row["sequence"]
        result["queue_position"] = None
        if run["status"] == "queued":
            result["queue_position"] = next(
                position
                for position, waiting in enumerate(self._waiting_runs(connection), start=1)
                if waiting["id"] == row["id"]
            )
        if items is None:
            items = [
                json.loads(item["metadata"]) for item in self._item_rows(connection, row["job_id"])
            ]
        selected = set(run["_item_ids"])
        if not run.get("_settled_frozen"):
            result["settled_count"] = sum(
                item["item_id"] in selected and item["status"] in {"succeeded", "failed", "skipped"}
                for item in items
            )
        result["active_elapsed_ms"] = self._elapsed(run, run["status"] in ACTIVE)
        return result

    def _job_view(self, connection, row):
        job = json.loads(row["metadata"])
        items = [json.loads(item["metadata"]) for item in self._item_rows(connection, row["id"])]
        if job.get("product_mode"):
            job["product_groups"] = products.product_summary(items)
        counts = _counts(items)
        settled = counts["succeeded"] + counts["failed"] + counts["skipped"]
        run_row, _ = self._current_run(connection, row["id"])
        current = self._run_view(connection, run_row, items)
        current.pop("created_at")
        current.pop("error")
        processing = next((item for item in items if item["status"] == "processing"), None)
        terminal = current["status"] not in ACTIVE | {"queued"}
        failed = counts["failed"] if terminal else 0
        unfinished = (
            counts["failed"] + counts["interrupted"] + counts["pending"]
            if terminal and job["status"] in {"failed", "interrupted"}
            else 0
        )
        job.update(
            display_name=Path(job["input_root"]).name
            if job.get("input_root")
            else items[0]["relative_path"],
            thumbnail_media_id=next(
                (
                    item["output"]["thumbnail_media_id"]
                    for item in items
                    if item.get("output") and item["output"].get("thumbnail_media_id")
                ),
                None,
            ),
            snapshot=json.loads(row["context"])["snapshot"],
            counts=counts,
            progress={
                "settled": settled,
                "total": counts["total"],
                "fraction": settled / counts["total"],
            },
            current_run=current,
            current_item=None
            if processing is None
            else {
                "item_id": processing["item_id"],
                "relative_path": processing["relative_path"],
                "stage": processing["stage"],
                "stage_elapsed_ms": round(
                    max(0, _clock() - processing["_stage_tick"]) / 1_000_000, 3
                ),
            },
            can_cancel=current["status"] in {"queued", "preparing_model", "running"},
            can_retry=bool(failed),
            can_recover=bool(unfinished),
            retryable_failed_count=failed,
            recoverable_unfinished_count=unfinished,
        )
        return job

    def _validate_frozen(self, connection, plan, context, result):
        request = context["request"]
        items = result["items"]
        snapshot = result["snapshot"]
        if (
            not items
            or snapshot != plan["snapshot"]
            or len(items) != plan["summary"]["total_items"]
        ):
            raise AppError("PLAN_STALE", "冻结计划结构不完整，请重新预检。", 409)
        input_root = None
        source = request["source"]
        if source["kind"] == "folder":
            scan_row = self._row(connection, "preparations", source["scan_id"])
            scan = json.loads(scan_row["result"])
            input_root = json.loads(scan_row["metadata"])["input_root"]
            try:
                if request.get("product_mode"):
                    products.validate_product_manifest(connection, scan_row, items)
                    current = scan_directory(input_root, product_mode=True)
                else:
                    current = scan_directory(input_root)
            except (AppError, OSError):
                raise AppError("SCAN_STALE", "来源目录无法完整复核，请重新扫描。", 409) from None
            fields = ("relative_path", "sequence", "bytes", "modified_at")
            stable = lambda values: [[item[field] for field in fields] for item in values]
            if (
                current.manifest_digest != scan["manifest_digest"]
                or snapshot["manifest_digest"] != scan["manifest_digest"]
                or current.directories != scan["directories"]
                or stable(current.items) != stable(scan["items"])
            ):
                raise AppError("SCAN_STALE", "来源清单已改变，请重新扫描。", 409)
            candidates = {item["scan_item_id"]: item for item in scan["items"]}
            previous = 0
            for item in items:
                original = candidates.get(item["scan_item_id"])
                if (
                    original is None
                    or original["relative_path"] != item["relative_path"]
                    or original["sequence"] <= previous
                ):
                    raise AppError("PLAN_STALE", "冻结图片清单与扫描不一致。", 409)
                previous = original["sequence"]
            directories = [
                (item["relative_path"], item["parent_path"]) for item in scan["directories"]
            ]
        else:
            directories = [(".", None)]
            if len(items) != 1 or "/" in items[0]["relative_path"]:
                raise AppError("PLAN_STALE", "单图计划结构无效。", 409)
        if directories != [
            (item["relative_path"], item["parent_path"]) for item in result["directories"]
        ]:
            raise AppError("PLAN_STALE", "冻结目录结构与来源不一致。", 409)
        for sequence, item in enumerate(items, 1):
            try:
                validate_relative_path(item["relative_path"])
                validate_relative_path(item["output_relative_path"])
            except ValueError:
                raise AppError("PLAN_STALE", "冻结计划含有不安全的相对路径。", 409) from None
            if item["relative_path"] == "." or item["sequence"] != sequence:
                raise AppError("PLAN_STALE", "冻结图片顺序或目标不一致。", 409)
            expected = _output_relative_path(item["relative_path"])
            if source["kind"] == "single" and "desktop_index" in item:
                try:
                    expected = desktop_name(item["relative_path"], item["desktop_index"])
                except ValueError:
                    raise AppError("PLAN_STALE", "成图编号无效，请重新检查。", 409) from None
            if not request.get("product_mode") and item["output_relative_path"] != expected:
                raise AppError("PLAN_STALE", "成品命名规则已更新，请重新检查配置后再提交。", 409)
        hashes = {asset["asset_id"]: asset["content_sha256"] for asset in snapshot["assets"]}
        required = {asset_id for asset_id, _ in _asset_references(request)}
        if required != set(hashes):
            raise AppError("PLAN_STALE", "冻结素材集合不一致。", 409)
        if source["kind"] == "single":
            hashes[source["upload_id"]] = items[0]["content_sha256"]
        for resource_id, digest in hashes.items():
            content = self.store.read_resource(resource_id)
            if digest is None or hashlib.sha256(content).hexdigest() != digest:
                raise AppError("RESOURCE_UNAVAILABLE", "冻结输入或素材副本已经改变。", 410)
        return input_root

    @classmethod
    def _check_reservations(cls, connection, targets, reusable=None, release=False):
        """Claim output names. Stale claims are released, never guessed about.

        Returns the released path keys when ``release`` is set; callers must be inside
        the exclusive transaction that inserts the new reservations.
        """
        reusable = reusable or {}
        wanted = [str(key) for key in targets]
        live, stale = _reservation_partition(connection, wanted, reusable)
        freed = []
        for key in wanted:
            if _colliding(key, live):
                raise AppError("OUTPUT_CONFLICT", "输出目标已被其他图片或任务预留。", 409)
            if release:
                for other in sorted(_colliding(key, stale)):
                    connection.execute(
                        "DELETE FROM output_reservations WHERE path_key = ?", (other,)
                    )
                    stale.discard(other)
                    freed.append(other)
            live.add(key)
        return freed

    def submit(self, payload, scope, request_id):
        fingerprint = _fingerprint(payload)
        with self._transaction() as connection:
            replay = self.store.replay(connection, scope, fingerprint)
            if replay:
                return replay
            row = self._row(connection, "preparations", payload["plan_id"])
            if row["kind"] != "plan":
                raise AppError("RESOURCE_NOT_FOUND", "计划不存在。", 404)
            plan = json.loads(row["metadata"])
            if plan["status"] == "consumed":
                raise AppError(
                    "PLAN_ALREADY_CONSUMED",
                    "此计划已经创建任务。",
                    409,
                    details=[
                        {
                            "field": "/plan_id",
                            "reason": "plan_consumed",
                            "job_id": plan["job_id"],
                        }
                    ],
                )
            if plan["status"] == "expired" or is_expired(plan["expires_at"]):
                raise AppError("PLAN_EXPIRED", "计划已过期，请重新预检。", 410)
            if plan["status"] != "ready":
                raise AppError("PLAN_NOT_READY", "计划尚未就绪或含有阻断问题。", 409)
            if payload["expected_plan_revision"] != plan["revision"]:
                raise AppError(
                    "REVISION_CONFLICT",
                    "计划版本已改变。",
                    409,
                    details=[
                        {
                            "field": "/expected_plan_revision",
                            "reason": "revision_mismatch",
                            "expected_revision": payload["expected_plan_revision"],
                            "actual_revision": plan["revision"],
                        }
                    ],
                )
            result = json.loads(row["result"])
            warnings = {
                issue["issue_id"] for issue in result["issues"] if issue["severity"] == "warning"
            }
            acknowledged = payload["acknowledge_warning_ids"]
            if len(acknowledged) != len(set(acknowledged)) or set(acknowledged) != warnings:
                raise AppError("WARNINGS_NOT_ACKNOWLEDGED", "请恰好确认全部计划警告。", 409)
            if any(issue["severity"] == "blocking" for issue in result["issues"]):
                raise AppError("PLAN_NOT_READY", "计划含有阻断问题。", 409)
            runtime = self.runtime()
            if not runtime.get("worker_ready"):
                raise AppError("WORKER_UNAVAILABLE", "图片处理执行器不可用。", 503)
            if not runtime.get("model_ready") or runtime.get("blocking_reasons"):
                raise AppError("MODEL_NOT_READY", "模型或处理依赖尚未就绪。", 503)
            snapshot = plan["snapshot"]
            if any(
                not runtime.get(key) or runtime[key] != snapshot[key]
                for key in ("model_id", "model_digest")
            ):
                raise AppError("MODEL_VERSION_UNAVAILABLE", "计划指定的模型版本已不可用。", 409)
            context = json.loads(row["payload"])
            request = context["request"]
            if (
                runtime.get("pipeline_version") != snapshot["pipeline_version"]
                or request["expected_capabilities_revision"]
                != capabilities(self.store.settings)["capabilities_revision"]
            ):
                raise AppError("PLAN_STALE", "处理能力或流水线已改变，请重新预检。", 409)
            input_root = self._validate_frozen(connection, plan, context, result)
            destination = checked_local_path(request["output_root"], must_exist=False)
            product_mode = request.get("product_mode", False)
            skipped, replacements = set(), {}
            if product_mode:
                products.require_root(input_root, destination)
                skipped, replacements = products.submission_targets(
                    connection, destination, result["items"], payload.get("existing_action")
                )
                directory_identities = {}
                targets = [
                    destination / i["output_relative_path"]
                    for i in result["items"]
                    if i["sequence"] not in skipped
                ]
                self._check_reservations(connection, [_path_key(t) for t in targets], replacements)
            else:
                if input_root is not None:
                    validate_roots(input_root, destination)
                targets = [
                    destination.joinpath(*PurePosixPath(item["output_relative_path"]).parts)
                    for item in result["items"]
                ]
                self._check_reservations(connection, [_path_key(target) for target in targets])
                directory_identities = {}
                try:
                    for target in targets:
                        _check_directories(directory_identities, {})
                        checked_local_path(target, must_exist=False)
                        if target.exists():
                            raise AppError("OUTPUT_CONFLICT", "输出目标已经存在，不能覆盖。", 409)
                        _writable_directory(target.parent)
                        directory_identities.update(_prepare_directories(target.parent, {}))
                    _check_directories(directory_identities, {})
                    keys = [_path_key(target) for target in targets]
                    self._check_reservations(connection, keys)
                    if any(target.exists() for target in targets):
                        raise AppError("OUTPUT_CONFLICT", "输出目标已经存在，不能覆盖。", 409)
                except OSError:
                    raise AppError("OUTPUT_UNWRITABLE", "无法安全创建输出目录。", 409) from None
                except AppError as error:
                    raise AppError(error.code, error.message, error.status) from None
        # Filesystem validation must not hold SQLite's single writer while inference is running.
        with self._transaction(True) as connection:
            replay = self.store.replay(connection, scope, fingerprint)
            if replay:
                return replay
            current = json.loads(
                self._row(connection, "preparations", payload["plan_id"])["metadata"]
            )
            if current["status"] == "consumed":
                raise AppError(
                    "PLAN_ALREADY_CONSUMED",
                    "此计划已经创建任务。",
                    409,
                    details=[
                        {
                            "field": "/plan_id",
                            "reason": "plan_consumed",
                            "job_id": current["job_id"],
                        }
                    ],
                )
            if is_expired(current["expires_at"]):
                raise AppError("PLAN_EXPIRED", "计划已过期，请重新预检。", 410)
            if current["status"] != "ready" or current["revision"] != plan["revision"]:
                raise AppError("REVISION_CONFLICT", "计划状态已改变，请重新预检。", 409)
            _check_directories(directory_identities, {})
            keys = [_path_key(target) for target in targets]
            if product_mode:
                scan_row = self._row(connection, "preparations", request["source"]["scan_id"])
                products.validate_product_manifest(
                    connection, scan_row, result["items"], commit=True
                )
                products.release_replacements(connection, replacements)
                context["product_scan"] = {
                    k: json.loads(scan_row["metadata"])[k] for k in ("auto_number", "start_number")
                }
                context["existing_action"] = payload.get("existing_action")
            self._check_reservations(connection, keys, release=True)
            if any(
                target.exists() and key not in replacements.values()
                for target, key in zip(targets, keys)
            ):
                raise AppError("OUTPUT_CONFLICT", "输出目标已经存在，不能覆盖。", 409)
            job_id, run_id, now = identifier("job"), identifier("run"), _now()
            context.update(
                input_root=input_root,
                snapshot=snapshot,
                directories=result["directories"],
                request_id=request_id,
            )
            job = {
                "job_id": job_id,
                "type": request["source"]["kind"],
                **({"product_mode": True} if product_mode else {}),
                "status": "queued",
                "revision": 1,
                "plan_id": plan["plan_id"],
                "created_at": now,
                "updated_at": now,
                "input_root": input_root,
                "output_root": str(destination),
                "error": None,
            }
            connection.execute(
                "INSERT INTO jobs VALUES (?, ?, ?)", (job_id, _dump(job), _dump(context))
            )
            item_ids = []
            target_keys = iter(keys)
            for frozen in result["items"]:
                item_id = identifier("itm")
                item_ids.append(item_id)
                item = {
                    "item_id": item_id,
                    "sequence": frozen["sequence"],
                    "relative_path": frozen["relative_path"],
                    "status": "pending",
                    "stage": None,
                    "attempt_count": 0,
                    "last_finished_result": None,
                    "input": {
                        "width": frozen["width"],
                        "height": frozen["height"],
                        "thumbnail_media_id": None,
                    },
                    "output": None,
                    "effective_materials": frozen["effective"],
                    "elapsed_ms": None,
                    "error": None,
                    "_pending_reason": None,
                }
                if product_mode:
                    item.update(
                        product_path=frozen["product_path"], product_number=frozen["product_number"]
                    )
                if frozen["sequence"] in skipped:
                    item.update(
                        status="skipped",
                        last_finished_result="skipped",
                        skip_reason=frozen["existing"],
                    )
                connection.execute(
                    "INSERT INTO job_items VALUES (?, ?, ?, ?, ?, NULL, NULL)",
                    (item_id, job_id, frozen["sequence"], _dump(item), _dump(frozen)),
                )
                if frozen["sequence"] not in skipped:
                    connection.execute(
                        "INSERT INTO output_reservations VALUES (?, ?, ?)",
                        (next(target_keys), job_id, item_id),
                    )
            run = {
                "run_id": run_id,
                "kind": "initial",
                "status": "queued",
                "target_count": len(item_ids),
                "settled_count": 0,
                "started_at": None,
                "finished_at": None,
                "created_at": now,
                "error": None,
                "_item_ids": item_ids,
                "_unfinished_reasons": {},
                "_elapsed_ms": 0,
                "_tick": None,
            }
            connection.execute(
                "INSERT INTO job_runs (id, job_id, metadata) VALUES (?, ?, ?)",
                (run_id, job_id, _dump(run)),
            )
            plan.update(status="consumed", job_id=job_id, revision=plan["revision"] + 1)
            self._save(connection, "preparations", plan["plan_id"], plan)
            self._bump_queue(connection)
            response = self._job_view(connection, self._row(connection, "jobs", job_id))
            connection.execute(
                "INSERT INTO idempotency VALUES (?, ?, ?, ?)",
                (scope, fingerprint, 201, _dump(response)),
            )
            return 201, response, False

    @staticmethod
    def _revision(job, payload):
        if payload["expected_revision"] != job["revision"]:
            raise AppError(
                "REVISION_CONFLICT",
                "任务版本已改变，请刷新后重试。",
                409,
                details=[
                    {
                        "field": "/expected_revision",
                        "reason": "revision_mismatch",
                        "expected_revision": payload["expected_revision"],
                        "actual_revision": job["revision"],
                    }
                ],
            )

    def _command_response(self, connection, job_id, scope, fingerprint, status):
        response = self._job_view(connection, self._row(connection, "jobs", job_id))
        connection.execute(
            "INSERT INTO idempotency VALUES (?, ?, ?, ?)",
            (scope, fingerprint, status, _dump(response)),
        )
        return status, response, False

    def cancel(self, job_id, payload, scope):
        fingerprint = _fingerprint(payload)
        with self._transaction(True) as connection:
            replay = self.store.replay(connection, scope, fingerprint)
            if replay:
                return replay
            job = json.loads(self._row(connection, "jobs", job_id)["metadata"])
            self._revision(job, payload)
            row, run = self._current_run(connection, job_id)
            status = run["status"]
            if status not in ACTIVE | {"queued", "cancelled"}:
                raise AppError("JOB_NOT_CANCELLABLE", "当前任务不能取消。", 409)
            if status in {"queued", "preparing_model", "running"}:
                if status != "queued":
                    self._checkpoint(run)
                run["status"] = "cancelling"
                run["_cancel_requested"] = True
                self._save(connection, "job_runs", row["id"], run)
                if status == "queued":
                    self._finish(connection, job_id)
                else:
                    self._touch(connection, job_id, status="cancelling")
            return self._command_response(
                connection,
                job_id,
                scope,
                fingerprint,
                200 if status in {"queued", "cancelled"} else 202,
            )

    def repair_template(self, job_id, item_id):
        with self._transaction() as connection:
            job = self._row(connection, "jobs", job_id)
            context = json.loads(job["context"])
            row = self._owned_item(connection, job_id, item_id)
            frozen = json.loads(row["frozen"])
            if (
                not context["request"].get("product_mode")
                or json.loads(row["metadata"])["status"] != "failed"
                or json.loads(job["metadata"])["status"] in OPEN_JOB_STATES
            ):
                raise AppError("INVALID_JOB_STATE", "只能重扫已结束的产品任务中的失败图片。", 409)
            return {
                "scan": {
                    "input_root": context["input_root"],
                    "product_mode": True,
                    **context["product_scan"],
                },
                "plan": {
                    **context["request"],
                    "repair_path": frozen["relative_path"],
                    "products": [frozen["product_path"]],
                    "globals": frozen["effective"],
                    "material_mode": "uniform",
                    "overrides": [],
                },
                "output_relative_path": frozen["output_relative_path"],
            }

    def _retry_selection(self, connection, job_id, payload):
        row = self._row(connection, "jobs", job_id)
        job = json.loads(row["metadata"])
        self._revision(job, payload)
        if any(
            json.loads(run["metadata"])["status"] in ACTIVE | {"queued"}
            for run in connection.execute(
                "SELECT metadata FROM job_runs WHERE job_id = ?", (job_id,)
            )
        ):
            raise AppError("INVALID_JOB_STATE", "任务仍有未结束的执行轮次。", 409)
        selection = payload["selection"]
        kind = selection["kind"]
        rows = self._item_rows(connection, job_id)
        if any(json.loads(item["metadata"])["status"] == "processing" for item in rows):
            raise AppError(
                "OUTPUT_RECONCILIATION_REQUIRED", "任务含有未结算的处理项，请先完成中断对账。", 409
            )
        if kind == "items":
            ids = selection["item_ids"]
            selected_ids = set(ids)
            if not ids or len(ids) != len(selected_ids):
                raise AppError("VALIDATION_ERROR", "重试图片编号不能为空或重复。", 422)
            selected = [item for item in rows if item["id"] in selected_ids]
            if len(selected) != len(ids):
                raise AppError("RESOURCE_NOT_FOUND", "图片不存在或不属于此任务。", 404)
            if any(json.loads(item["metadata"])["status"] != "failed" for item in selected):
                raise AppError("INVALID_JOB_STATE", "只能选择当前失败的图片。", 409)
        else:
            if kind == "unfinished" and job["status"] not in {"failed", "interrupted"}:
                raise AppError("INVALID_JOB_STATE", "当前任务不能恢复未完成图片。", 409)
            if kind not in {"failed", "unfinished"}:
                raise AppError("VALIDATION_ERROR", "重试范围无效。", 422)
            states = {"failed"} if kind == "failed" else {"failed", "interrupted", "pending"}
            selected = [item for item in rows if json.loads(item["metadata"])["status"] in states]
        if not selected:
            raise AppError("NOTHING_TO_RETRY", "没有符合条件的待重试图片。", 409)
        return row, selected

    def _retry_environment(self, connection, row, selected):
        context = json.loads(row["context"])
        request, snapshot = context["request"], context["snapshot"]
        runtime = self.runtime()
        if not runtime.get("worker_ready"):
            raise AppError("WORKER_UNAVAILABLE", "图片处理执行器不可用。", 503)
        if not runtime.get("model_ready") or runtime.get("blocking_reasons"):
            raise AppError("MODEL_NOT_READY", "模型或处理依赖尚未就绪。", 503)
        if any(
            not runtime.get(key) or runtime[key] != snapshot[key]
            for key in ("model_id", "model_digest")
        ):
            raise AppError("MODEL_VERSION_UNAVAILABLE", "任务指定的模型版本已不可用。", 409)
        current = capabilities(self.store.settings)
        if (
            runtime.get("pipeline_version") != snapshot["pipeline_version"]
            or current["layout_profile"] != snapshot["layout_profile"]
            or snapshot["layout_profile_id"] != current["layout_profile"]["id"]
        ):
            raise AppError("PLAN_STALE", "任务冻结的流水线或排版版本已不可用。", 409)
        # Validate against the consumed plan, never rescan/replan or replace frozen inputs.
        # Command-only capability additions do not invalidate an older frozen task.
        job = json.loads(row["metadata"])
        plan = self._row(connection, "preparations", job["plan_id"])
        original = json.loads(plan["payload"])
        result = json.loads(plan["result"])
        frozen = {item["sequence"]: item for item in result["items"]}
        input_root = None
        if request["source"]["kind"] == "folder":
            scan = self._row(connection, "preparations", request["source"]["scan_id"])
            input_root = json.loads(scan["metadata"])["input_root"]
        if (
            context["input_root"] != input_root
            or job["input_root"] != input_root
            or request != original["request"]
            or snapshot != result["snapshot"]
            or context["directories"] != result["directories"]
            or snapshot["ratio"] != request["ratio"]
            or snapshot["output_format"] != request["output_format"]
            or snapshot["composition_policy"] != current["composition_policy"]
            or request["ratio"] not in current["ratios"]
            or request["output_format"] not in current["output_formats"]
            or request["skip_policy"] != "never"
            or any(json.loads(item["frozen"]) != frozen.get(item["sequence"]) for item in selected)
        ):
            raise AppError("PLAN_STALE", "任务冻结配置不完整或已改变，不能重试。", 409)
        destination = checked_local_path(request["output_root"], must_exist=False)
        if request.get("product_mode"):
            products.require_root(context["input_root"], destination)
            products.validate_product_manifest(connection, scan, result["items"])
        elif context["input_root"] is not None:
            validate_roots(context["input_root"], destination)
        targets = []
        for item_row in selected:
            item = json.loads(item_row["frozen"])
            try:
                validate_relative_path(item["relative_path"])
                validate_relative_path(item["output_relative_path"])
                # Frozen jobs keep the name they were published under, so both the
                # stacked and the current rule stay valid here; new plans use only the
                # current one, enforced in _validate_frozen.
                allowed = {
                    f"{item['relative_path']}.png",
                    _output_relative_path(item["relative_path"]),
                }
                if request["source"]["kind"] == "single" and "desktop_index" in item:
                    allowed = {desktop_name(item["relative_path"], item["desktop_index"])}
                if not request.get("product_mode") and item["output_relative_path"] not in allowed:
                    raise ValueError
            except (ValueError, TypeError):
                raise AppError("PLAN_STALE", "冻结输出路径无效。", 409) from None
            targets.append(destination.joinpath(*PurePosixPath(item["output_relative_path"]).parts))
        return targets

    def retry(self, job_id, payload, scope):
        from .reconciliation import cleanup_recorded_temps, prepare_retry

        fingerprint = _fingerprint(payload)
        with self._transaction() as connection:
            replay = self.store.replay(connection, scope, fingerprint)
            if replay:
                return replay
            job_row, selected = self._retry_selection(connection, job_id, payload)
            prepare_retry(self, connection, job_id, selected)
            targets = self._retry_environment(connection, job_row, selected)
            reusable = {row["id"]: _path_key(target) for row, target in zip(selected, targets)}
            self._check_reservations(connection, list(reusable.values()), reusable)
            identities = {}
            try:
                for target in targets:
                    _check_directories(identities, {})
                    checked_local_path(target, must_exist=False)
                    if target.exists():
                        raise AppError("OUTPUT_CONFLICT", "输出目标已经存在，不能覆盖。", 409)
                    _writable_directory(target.parent)
                    if not json.loads(job_row["context"])["request"].get("product_mode"):
                        identities.update(_prepare_directories(target.parent, {}))
                _check_directories(identities, {})
            except OSError:
                raise AppError("OUTPUT_UNWRITABLE", "无法安全创建输出目录。", 409) from None
        # Slow filesystem/model review must not block checkpoints from the active worker.
        with self._transaction(True) as connection:
            replay = self.store.replay(connection, scope, fingerprint)
            if replay:
                return replay
            current, selection = self._retry_selection(connection, job_id, payload)
            if current["context"] != job_row["context"] or [
                (item["id"], item["frozen"]) for item in selection
            ] != [(item["id"], item["frozen"]) for item in selected]:
                raise AppError("PLAN_STALE", "任务冻结配置或重试范围已改变。", 409)
            _check_directories(identities, {})
            keys = [_path_key(checked_local_path(target, must_exist=False)) for target in targets]
            if keys != list(reusable.values()):
                raise AppError("OUTPUT_CONFLICT", "输出目标身份已改变。", 409)
            self._check_reservations(connection, keys, reusable, release=True)
            if any(target.exists() for target in targets):
                raise AppError("OUTPUT_CONFLICT", "输出目标已经存在，不能覆盖。", 409)
            prepare_retry(self, connection, job_id, selection, archive=True)
            # Freeze legacy terminal counts before resetting selected items.
            for previous in connection.execute(
                "SELECT * FROM job_runs WHERE job_id = ?", (job_id,)
            ):
                run = json.loads(previous["metadata"])
                if not run.get("_settled_frozen"):
                    run["settled_count"] = self._run_view(connection, previous)["settled_count"]
                    run["_settled_frozen"] = True
                    self._save(connection, "job_runs", previous["id"], run)
            for row, key in zip(selection, keys):
                item = json.loads(row["metadata"])
                item.update(status="pending", stage=None, _pending_reason=None)
                self._save(connection, "job_items", row["id"], item)
                connection.execute(
                    "DELETE FROM output_reservations WHERE item_id = ?", (row["id"],)
                )
                connection.execute(
                    "INSERT INTO output_reservations VALUES (?, ?, ?)", (key, job_id, row["id"])
                )
            run_id = identifier("run")
            run = {
                "run_id": run_id,
                "kind": "recovery" if payload["selection"]["kind"] == "unfinished" else "retry",
                "status": "queued",
                "target_count": len(selection),
                "settled_count": 0,
                "started_at": None,
                "finished_at": None,
                "created_at": _now(),
                "error": None,
                "_item_ids": [item["id"] for item in selection],
                "_unfinished_reasons": {},
                "_elapsed_ms": 0,
                "_tick": None,
            }
            connection.execute(
                "INSERT INTO job_runs (id, job_id, metadata) VALUES (?, ?, ?)",
                (run_id, job_id, _dump(run)),
            )
            self._touch(connection, job_id, status="queued")
            response = self._command_response(connection, job_id, scope, fingerprint, 202)
        cleanup_recorded_temps(self, job_id)
        return response

    def get(self, job_id):
        with self._transaction() as connection:
            return self._job_view(connection, self._row(connection, "jobs", job_id))

    def _owned_item(self, connection, job_id, item_id):
        self._row(connection, "jobs", job_id)
        item = self._row(connection, "job_items", item_id)
        if item["job_id"] != job_id:
            raise AppError("RESOURCE_NOT_FOUND", "图片不属于此任务。", 404)
        return item

    def get_item(self, job_id, item_id):
        with self._transaction() as connection:
            return _public(json.loads(self._owned_item(connection, job_id, item_id)["metadata"]))

    def _page(self, records, resource, query, revision, key, reverse=False):
        filters = {
            name: value
            for name, value in query.items()
            if name not in {"cursor", "limit"} and value is not None
        }
        if "status" in filters:
            filters["status"] = sorted(set(filters["status"]))
        scope = _fingerprint([resource, filters, reverse])
        limit, cursor = query.get("limit", 50), query.get("cursor")
        if type(limit) is not int or not 1 <= limit <= 200:
            raise AppError("VALIDATION_ERROR", "分页大小必须为 1 到 200。", 422)
        total = len(records)
        records = sorted(records, key=key, reverse=reverse)
        if cursor is not None:
            try:
                if not isinstance(cursor, str) or not cursor or len(cursor) > 2048:
                    raise ValueError
                raw = base64.b64decode(
                    cursor + "=" * (-len(cursor) % 4), altchars=b"-_", validate=True
                )
                signature, body = raw[:32], raw[32:]
                if not hmac.compare_digest(
                    signature, hmac.digest(self._cursor_secret, body, "sha256")
                ):
                    raise ValueError
                previous_scope, last = json.loads(body)
                if previous_scope != scope or not isinstance(last, list):
                    raise ValueError
                last = tuple(last)
                records = [
                    record
                    for record in records
                    if (key(record) < last if reverse else key(record) > last)
                ]
            except (ValueError, TypeError, UnicodeError):
                raise AppError(
                    "INVALID_CURSOR", "分页游标无效或不属于当前资源及筛选。", 400
                ) from None
        selected = records[:limit]
        next_cursor = None
        if len(records) > limit:
            body = _dump([scope, key(selected[-1])]).encode()
            next_cursor = (
                base64.urlsafe_b64encode(hmac.digest(self._cursor_secret, body, "sha256") + body)
                .decode()
                .rstrip("=")
            )
        return {"items": selected, "next_cursor": next_cursor, "total": total, "revision": revision}

    @staticmethod
    def _query(query, allowed, statuses=None):
        if set(query) - (set(allowed) | {"limit", "cursor"}):
            raise AppError("VALIDATION_ERROR", "列表含有未知筛选参数。", 422)
        if query.get("status") is not None:
            values = query["status"]
            if not isinstance(values, list) or not all(
                isinstance(value, str) and value in statuses for value in values
            ):
                raise AppError("VALIDATION_ERROR", "状态筛选无效。", 422)
        for field in ("directory", "parent_path"):
            if query.get(field) is not None:
                try:
                    validate_relative_path(query[field])
                except (ValueError, TypeError):
                    raise AppError(
                        "VALIDATION_ERROR", "目录筛选必须是安全的相对路径。", 422
                    ) from None
        if "include_descendants" in query and (
            type(query["include_descendants"]) is not bool or query.get("directory") is None
        ):
            raise AppError("VALIDATION_ERROR", "后代筛选必须同时提供目录。", 422)

    def list_jobs(self, **query):
        self._query(query, {"type", "status", "created_from", "created_before"}, JOB_STATES)
        if query.get("type") not in {None, "single", "folder"}:
            raise AppError("VALIDATION_ERROR", "任务类型无效。", 422)
        lower = _instant(query["created_from"]) if query.get("created_from") else None
        upper = _instant(query["created_before"]) if query.get("created_before") else None
        with self._transaction() as connection:
            records = []
            for row in connection.execute("SELECT * FROM jobs"):
                job = json.loads(row["metadata"])
                if (
                    query.get("type")
                    and job["type"] != query["type"]
                    or query.get("status")
                    and job["status"] not in query["status"]
                ):
                    continue
                created = _instant(job["created_at"])
                if lower and created < lower or upper and created >= upper:
                    continue
                view = self._job_view(connection, row)
                records.append(
                    {
                        key: value
                        for key, value in view.items()
                        if key
                        not in {
                            "plan_id",
                            "input_root",
                            "output_root",
                            "current_item",
                            "error",
                            "snapshot",
                        }
                    }
                )
            return self._page(
                records,
                ["jobs"],
                query,
                self._queue_state(connection)["revision"],
                lambda job: (job["created_at"], job["job_id"]),
                True,
            )

    def list_items(self, job_id, **query):
        self._query(query, {"status", "directory", "include_descendants"}, set(ITEM_STATES))
        with self._transaction() as connection:
            job = json.loads(self._row(connection, "jobs", job_id)["metadata"])
            records = []
            for row in self._item_rows(connection, job_id):
                item = _public(json.loads(row["metadata"]))
                if query.get("status") and item["status"] not in query["status"]:
                    continue
                if query.get("directory") is not None and not _in_directory(
                    item["relative_path"],
                    query["directory"],
                    query.get("include_descendants", False),
                ):
                    continue
                records.append(item)
            return self._page(
                records,
                [job_id, "items"],
                query,
                job["revision"],
                lambda item: (item["sequence"], item["item_id"]),
            )

    def list_directories(self, job_id, **query):
        self._query(query, {"parent_path"})
        with self._transaction() as connection:
            row = self._row(connection, "jobs", job_id)
            job, context = json.loads(row["metadata"]), json.loads(row["context"])
            items = [json.loads(item["metadata"]) for item in self._item_rows(connection, job_id)]
            records = []
            order = {}
            for sequence, directory in enumerate(context["directories"]):
                relative = directory["relative_path"]
                order[relative] = sequence
                if query.get("parent_path") is not None and os.path.normcase(
                    directory["parent_path"] or ""
                ) != os.path.normcase(query["parent_path"]):
                    continue
                records.append(
                    {
                        "relative_path": relative,
                        "parent_path": directory["parent_path"],
                        "direct_counts": _counts(
                            [
                                item
                                for item in items
                                if _in_directory(item["relative_path"], relative)
                            ]
                        ),
                        "subtree_counts": _counts(
                            [
                                item
                                for item in items
                                if _in_directory(item["relative_path"], relative, True)
                            ]
                        ),
                        "effective": directory["effective"],
                        "inherited_from": directory["inherited_from"],
                    }
                )
            return self._page(
                records,
                [job_id, "directories"],
                query,
                job["revision"],
                lambda entry: (order[entry["relative_path"]],),
            )

    def list_runs(self, job_id, **query):
        self._query(query, set())
        with self._transaction() as connection:
            job = json.loads(self._row(connection, "jobs", job_id)["metadata"])
            records = [
                self._run_view(connection, row)
                for row in connection.execute(
                    "SELECT * FROM job_runs WHERE job_id = ? ORDER BY sequence", (job_id,)
                )
            ]
            return self._page(
                records,
                [job_id, "runs"],
                query,
                job["revision"],
                lambda run: (run["queue_sequence"],),
            )

    def list_attempts(self, job_id, item_id, **query):
        self._query(query, set())
        with self._transaction() as connection:
            self._owned_item(connection, job_id, item_id)
            job = json.loads(self._row(connection, "jobs", job_id)["metadata"])
            records = [
                _public(json.loads(row["metadata"]))
                for row in connection.execute(
                    "SELECT metadata FROM job_attempts WHERE item_id = ?", (item_id,)
                )
            ]
            return self._page(
                records,
                [job_id, item_id, "attempts"],
                query,
                job["revision"],
                lambda attempt: (attempt["attempt_number"],),
            )

    def _queue_view(self, connection):
        queue = self._queue_state(connection)
        active = None
        queued = 0
        for row in self._run_rows(connection):
            status = json.loads(row["metadata"])["status"]
            if status in ACTIVE:
                active = row
            queued += status == "queued"
        return {
            **queue,
            "active_job_id": active["job_id"] if active else None,
            "active_run_id": active["id"] if active else None,
            "queued_count": queued,
        }

    def queue(self):
        with self._transaction() as connection:
            return self._queue_view(connection)

    def queued_for_model(self, spec):
        with self._transaction() as connection:
            for row in self._run_rows(connection):
                if json.loads(row["metadata"])["status"] == "queued":
                    job = self._row(connection, "jobs", row["job_id"])
                    snapshot = json.loads(job["context"])["snapshot"]
                    if (snapshot["model_id"], snapshot["model_digest"]) != (
                        spec["model_id"],
                        spec["sha256"],
                    ):
                        return False
            return True

    def confirm_recovery(self, payload, scope):
        fingerprint = _fingerprint(payload)
        with self._transaction(True) as connection:
            replay = self.store.replay(connection, scope, fingerprint)
            if replay:
                return replay
            state = self._queue_state(connection)
            if (
                state["dispatch_state"] != "recovery_required"
                or state["recovery_generation"] != payload["recovery_generation"]
            ):
                raise AppError("RECOVERY_STATE_CHANGED", "恢复门禁已改变，请刷新队列。", 409)
            if state["revision"] != payload["expected_revision"]:
                raise AppError("REVISION_CONFLICT", "队列版本已改变，请重新确认。", 409)
            self._bump_queue(
                connection, dispatch_state="open", recovery_generation=None, interrupted_job_ids=[]
            )
            response = self._queue_view(connection)
            connection.execute(
                "INSERT INTO idempotency VALUES (?, ?, ?, ?)",
                (scope, fingerprint, 200, _dump(response)),
            )
            return 200, response, False

    def claim_run(self):
        with self._transaction(True) as connection:
            if self._queue_state(connection)["dispatch_state"] != "open":
                return None
            if any(
                json.loads(row["metadata"])["status"] in ACTIVE
                for row in self._run_rows(connection)
            ):
                return None
            waiting = self._waiting_runs(connection).fetchone()
            if waiting is None:
                return None
            row = self._row(connection, "job_runs", waiting["id"])
            run = json.loads(row["metadata"])
            run.update(
                status="preparing_model", started_at=run["started_at"] or _now(), _tick=_clock()
            )
            self._save(connection, "job_runs", row["id"], run)
            self._touch(connection, row["job_id"], status="preparing_model")
            context = json.loads(self._row(connection, "jobs", row["job_id"])["context"])
            selected = set(run["_item_ids"])
            items = [
                {"item_id": item["id"], "frozen": json.loads(item["frozen"])}
                for item in self._item_rows(connection, row["job_id"])
                if item["id"] in selected and json.loads(item["metadata"])["status"] == "pending"
            ]
            return {
                "job_id": row["job_id"],
                "run_id": row["id"],
                "context": context,
                "items": items,
            }

    def running(self, job_id):
        with self._transaction(True) as connection:
            row, run = self._assert_active(connection, job_id)
            if run["status"] == "cancelling":
                return False
            if run["status"] not in {"preparing_model", "running"}:
                raise AppError("INVALID_JOB_STATE", "当前轮次不能开始处理。", 409)
            self._checkpoint(run)
            run["status"] = "running"
            self._save(connection, "job_runs", row["id"], run)
            self._touch(connection, job_id, status="running")
            return True

    def start_item(self, job_id, item_id):
        """At the image boundary, start one attempt or return control to the scheduler."""
        with self._transaction(True) as connection:
            run_row, run = self._assert_active(connection, job_id)
            if run["status"] == "cancelling":
                self._finish(connection, job_id)
                return None
            row = self._owned_item(connection, job_id, item_id)
            item = json.loads(row["metadata"])
            if (
                run["status"] != "running"
                or item_id not in run["_item_ids"]
                or item["status"] != "pending"
                or any(
                    json.loads(other["metadata"])["status"] == "processing"
                    for other in self._item_rows(connection, job_id)
                )
            ):
                raise AppError("INVALID_JOB_STATE", "图片当前不能开始处理。", 409)
            if (
                self._preferences(connection)["single_priority"]
                and connection.execute(
                    """
                    SELECT 1 FROM jobs AS active JOIN jobs AS waiting
                    WHERE active.id = ? AND json_extract(active.metadata, '$.type') = 'folder'
                      AND json_extract(waiting.metadata, '$.status') = 'queued'
                      AND json_extract(waiting.metadata, '$.type') = 'single' LIMIT 1
                    """,
                    (job_id,),
                ).fetchone()
            ):
                # Yield inside the attempt transaction, keeping receipts, pending items and
                # reservations on this run. Reclaim selects only items still pending.
                self._checkpoint(run)
                run.update(status="queued", _tick=None)
                self._save(connection, "job_runs", run_row["id"], run)
                self._touch(connection, job_id, status="queued")
                return None
            attempt_id = identifier("att")
            tick = _clock()
            item.update(
                status="processing",
                stage="reading",
                attempt_count=item["attempt_count"] + 1,
                _stage_tick=tick,
                _pending_reason=None,
            )
            attempt = {
                "attempt_id": attempt_id,
                "run_id": run_row["id"],
                "attempt_number": item["attempt_count"],
                "status": "processing",
                "stage": "reading",
                "started_at": _now(),
                "finished_at": None,
                "elapsed_ms": None,
                "error": None,
                "_tick": tick,
                "_elapsed_ms": 0,
            }
            connection.execute(
                "INSERT INTO job_attempts VALUES (?, ?, ?, ?)",
                (attempt_id, item_id, run_row["id"], _dump(attempt)),
            )
            self._save(connection, "job_items", item_id, item)
            self._checkpoint(run)
            self._save(connection, "job_runs", run_row["id"], run)
            self._touch(connection, job_id)
            return attempt_id

    def _attempt(self, connection, item_id, attempt_id, allow_succeeded=False):
        item_row = self._row(connection, "job_items", item_id)
        attempt_row = self._row(connection, "job_attempts", attempt_id)
        attempt = json.loads(attempt_row["metadata"])
        item = json.loads(item_row["metadata"])
        _, run = self._assert_active(connection, item_row["job_id"])
        states = {"processing", "succeeded"} if allow_succeeded else {"processing"}
        if (
            attempt_row["item_id"] != item_id
            or attempt_row["run_id"] != run["run_id"]
            or attempt["attempt_number"] != item["attempt_count"]
            or attempt["status"] not in states
            or item["status"] not in states
        ):
            raise AppError("INVALID_JOB_STATE", "尝试不属于当前正在处理的图片。", 409)
        return item_row, item, attempt

    def stage(self, item_id, attempt_id, stage):
        if stage not in STAGES:
            raise AppError("VALIDATION_ERROR", "图片处理阶段无效。", 422)
        with self._transaction(True) as connection:
            row, item, attempt = self._attempt(connection, item_id, attempt_id)
            if STAGES.index(stage) < STAGES.index(item["stage"]):
                raise AppError("INVALID_JOB_STATE", "处理阶段不能倒退。", 409)
            if item["stage"] != stage:
                item["_stage_tick"] = _clock()
            item["stage"] = attempt["stage"] = stage
            self._checkpoint(attempt)
            self._save(connection, "job_items", item_id, item)
            self._save(connection, "job_attempts", attempt_id, attempt)
            self._checkpoint_run(connection, row["job_id"])
            self._touch(connection, row["job_id"])

    def record_intent(self, item_id, intent):
        with self._transaction(True) as connection:
            row = self._row(connection, "job_items", item_id)
            self._assert_active(connection, row["job_id"])
            if json.loads(row["metadata"])["status"] != "processing" or row["receipt"] is not None:
                raise AppError("INVALID_JOB_STATE", "图片当前不能登记提交意图。", 409)
            reservation = connection.execute(
                "SELECT path_key FROM output_reservations WHERE item_id = ?", (item_id,)
            ).fetchone()
            if reservation is None or _path_key(intent.get("target_path", "")) != _path_key(
                reservation["path_key"]
            ):
                raise AppError("OUTPUT_CONFLICT", "提交意图不属于此图片预留的目标。", 409)
            if row["intent"] is not None and json.loads(row["intent"]) != intent:
                raise AppError("OUTPUT_CONFLICT", "此图片已有不同的提交意图。", 409)
            connection.execute(
                "UPDATE job_items SET intent = ? WHERE id = ?", (_dump(intent), item_id)
            )
            self._checkpoint_run(connection, row["job_id"])
            self._touch(connection, row["job_id"])

    def _checkpoint_run(self, connection, job_id, advance=True):
        row, run = self._current_run(connection, job_id)
        self._checkpoint(run, advance)
        self._save(connection, "job_runs", row["id"], run)

    def succeed(self, item_id, attempt_id, receipt, input_info, output_info):
        _instant(receipt.get("committed_at"))
        with self._transaction(True) as connection:
            row, item, attempt = self._attempt(connection, item_id, attempt_id)
            intent = json.loads(row["intent"]) if row["intent"] else None
            if intent is None or any(
                receipt.get(key) != intent.get(key)
                for key in ("operation_id", "target_path", "sha256", "bytes", "temp_identity")
            ):
                raise AppError("OUTPUT_COMMIT_UNRECORDED", "成品回执与登记意图不一致。", 409)
            self._checkpoint(attempt)
            elapsed = self._elapsed(attempt, False)
            attempt.update(
                status="succeeded",
                stage=None,
                finished_at=receipt["committed_at"],
                elapsed_ms=elapsed,
                error=None,
            )
            item.update(
                status="succeeded",
                stage=None,
                last_finished_result="succeeded",
                elapsed_ms=elapsed,
                error=None,
            )
            item["input"] = {
                key: input_info[key]
                for key in ("width", "height", "thumbnail_media_id", "preview_media_id")
                if key in input_info
            }
            item["output"] = {
                key: output_info.get(key)
                for key in (
                    "width",
                    "height",
                    "format",
                    "relative_path",
                    "thumbnail_media_id",
                    "preview_media_id",
                    "content_media_id",
                )
            }
            item["output"].update(
                relative_path=json.loads(row["frozen"])["output_relative_path"], format="png"
            )
            self._save(connection, "job_items", item_id, item)
            self._save(connection, "job_attempts", attempt_id, attempt)
            connection.execute(
                "UPDATE job_items SET receipt = ? WHERE id = ?", (_dump(receipt), item_id)
            )
            self._checkpoint_run(connection, row["job_id"])
            self._touch(connection, row["job_id"])

    def _error(self, connection, job_id, error):
        context = json.loads(self._row(connection, "jobs", job_id)["context"])
        body = error.payload(context["request_id"])["error"]
        details = []
        allowed = {
            "field",
            "reason",
            "relative_path",
            "item_id",
            "expected_revision",
            "actual_revision",
            "job_id",
        }
        for detail in body["details"]:
            safe = {
                key: value
                for key, value in detail.items()
                if key in allowed and (value is None or type(value) in {str, int, bool})
            }
            if "relative_path" in safe:
                try:
                    validate_relative_path(safe["relative_path"])
                except (ValueError, TypeError):
                    safe.pop("relative_path")
            if safe:
                safe.setdefault("field", None)
                safe.setdefault("reason", error.code)
                details.append(safe)
        return {**body, "details": details}

    def _fail_attempt(self, connection, row, item, attempt, error, interrupted=False, advance=True):
        interrupted = (
            interrupted
            or row["intent"] is not None
            or row["receipt"] is not None
            or error.code == "OUTPUT_COMMIT_UNRECORDED"
            or any(detail.get("commit_may_exist") for detail in error.details)
        )
        status = "interrupted" if interrupted else "failed"
        body = self._error(connection, row["job_id"], error)
        self._checkpoint(attempt, advance)
        elapsed = self._elapsed(attempt, False)
        attempt.update(
            status=status, stage=None, finished_at=_now(), elapsed_ms=elapsed, error=body
        )
        item.update(
            status=status,
            stage=None,
            last_finished_result=status,
            elapsed_ms=elapsed,
            error=body,
            output=None,
            _pending_reason="interrupted" if interrupted else None,
        )
        self._save(connection, "job_items", row["id"], item)
        self._save(connection, "job_attempts", attempt["attempt_id"], attempt)

    def fail_item(self, item_id, attempt_id, error: AppError, interrupted=False):
        with self._transaction(True) as connection:
            row, item, attempt = self._attempt(
                connection, item_id, attempt_id, allow_succeeded=True
            )
            self._fail_attempt(connection, row, item, attempt, error, interrupted)
            self._checkpoint_run(connection, row["job_id"])
            self._touch(connection, row["job_id"])

    @staticmethod
    def _aggregate(items, run_status):
        counts = _counts(items)
        if counts["interrupted"] or any(
            item["status"] == "pending" and item.get("_pending_reason") != "system_failure"
            for item in items
        ):
            return "interrupted"
        if counts["pending"] or run_status == "failed":
            return "failed"
        if counts["cancelled"] or run_status == "cancelled":
            return "cancelled"
        if counts["failed"]:
            return "partial_failed" if counts["succeeded"] + counts["skipped"] else "failed"
        return "completed"

    @staticmethod
    def _release_unused(connection, job_id):
        connection.execute(
            "DELETE FROM output_reservations WHERE job_id = ? AND item_id IN (SELECT id FROM job_items WHERE job_id = ? AND intent IS NULL AND receipt IS NULL)",
            (job_id, job_id),
        )

    def _finish(self, connection, job_id, error=None, recovery=False):
        run_row, run = self._current_run(connection, job_id)
        if run["status"] not in ACTIVE:
            return  # A terminal run wins against a late finish/cancel callback.
        rows = self._item_rows(connection, job_id)
        selected = set(run["_item_ids"])
        cancelling = run["status"] == "cancelling"
        selected_items = [json.loads(row["metadata"]) for row in rows if row["id"] in selected]
        if (
            cancelling
            and error is None
            and any(item["status"] == "processing" for item in selected_items)
        ):
            return  # Cancellation never interrupts the currently claimed image.
        unfinished = any(
            item["status"] in {"processing", "interrupted"}
            or item["status"] == "pending"
            and not cancelling
            for item in selected_items
        )
        interrupted = (
            recovery
            or error is not None
            and (
                "INTERRUPTED" in error.code
                or error.code in {"SERVICE_STOPPING", "WORKER_UNAVAILABLE"}
            )
            or error is None
            and unfinished
        )
        if interrupted and error is None:
            error = AppError("WORKER_INTERRUPTED", "执行已中断，未开始的图片保持待处理。", 503)
        for row in rows:
            if row["id"] not in selected:
                continue
            item = json.loads(row["metadata"])
            if item["status"] == "processing":
                attempt_row = connection.execute(
                    "SELECT * FROM job_attempts WHERE item_id = ? AND run_id = ? ORDER BY rowid DESC LIMIT 1",
                    (row["id"], run_row["id"]),
                ).fetchone()
                self._fail_attempt(
                    connection,
                    row,
                    item,
                    json.loads(attempt_row["metadata"]),
                    error,
                    interrupted,
                    not recovery,
                )
            if item["status"] == "pending":
                if cancelling and not interrupted:
                    item.update(status="cancelled", stage=None, _pending_reason=None)
                else:
                    reason = "interrupted" if interrupted else "system_failure"
                    item["_pending_reason"] = reason
                    run["_unfinished_reasons"][row["id"]] = reason
                self._save(connection, "job_items", row["id"], item)
            elif item["status"] == "interrupted":
                run["_unfinished_reasons"][row["id"]] = "interrupted"
        items = [json.loads(row["metadata"]) for row in self._item_rows(connection, job_id)]
        selected_items = [item for item in items if item["item_id"] in selected]
        counts = _counts(selected_items)
        if interrupted:
            status = "interrupted"
        elif cancelling:
            status = "cancelled"
        elif error is not None:
            status = "failed"
        elif counts["failed"]:
            status = "partial_failed" if counts["succeeded"] + counts["skipped"] else "failed"
        else:
            status = "completed"
        self._checkpoint(run, not recovery)
        body = self._error(connection, job_id, error) if error else None
        run.update(
            status=status,
            finished_at=_now(),
            error=body,
            settled_count=counts["succeeded"] + counts["failed"] + counts["skipped"],
            _settled_frozen=True,
        )
        self._save(connection, "job_runs", run_row["id"], run)
        job_status = "interrupted" if recovery else self._aggregate(items, status)
        if (
            body is None
            and job_status in {"failed", "interrupted"}
            and any(
                item["item_id"] not in selected and item["status"] in {"pending", "interrupted"}
                for item in items
            )
        ):
            body = json.loads(self._row(connection, "jobs", job_id)["metadata"])["error"]
        self._touch(connection, job_id, status=job_status, error=body)
        self._release_unused(connection, job_id)
        products.restore_previous(connection, job_id)

    def finish_run(self, job_id, error: AppError | None = None):
        with self._transaction(True) as connection:
            self._finish(connection, job_id, error)

    def recover(self):
        with self._transaction(True) as connection:
            interrupted = []
            queued = False
            for row in self._run_rows(connection):
                status = json.loads(row["metadata"])["status"]
                queued |= status == "queued"
                if status in ACTIVE:
                    self._finish(
                        connection,
                        row["job_id"],
                        AppError("WORKER_INTERRUPTED", "执行器已退出，任务需要人工确认。", 503),
                        recovery=True,
                    )
                    interrupted.append(row["job_id"])
            if queued or interrupted:
                self._bump_queue(
                    connection,
                    dispatch_state="recovery_required",
                    recovery_generation=identifier("rec"),
                    interrupted_job_ids=interrupted,
                )
        from .reconciliation import reconcile

        reconcile(self)

    def register_media(self, item_id, kind, path: Path, metadata: dict):
        if kind not in MEDIA_KINDS:
            raise AppError("VALIDATION_ERROR", "媒体变体无效。", 422)
        max_bytes = (
            self.store.settings.output_pixels * 5 + 1024 * 1024
            if kind == "output_content"
            else 16 * 1024 * 1024
        )
        path = checked_local_path(path)
        content, _, identity = read_import(str(path), max_bytes, with_identity=True)
        stored = {
            **metadata,
            **identity,
            "sha256": hashlib.sha256(content).hexdigest(),
            "bytes": len(content),
            "identity": identity,
            "max_bytes": max_bytes,
        }
        media_id = identifier("med")
        with self._transaction(True) as connection:
            self._row(connection, "job_items", item_id)
            connection.execute(
                "INSERT INTO output_media VALUES (?, ?, ?, ?, ?)",
                (media_id, item_id, kind, str(path), _dump(stored)),
            )
        return media_id

    def stats_daily(self, date_value: str | None = None):
        try:
            selected = date.today() if date_value is None else date.fromisoformat(date_value)
            if date_value is not None and selected.isoformat() != date_value:
                raise ValueError
            start = datetime.combine(selected, daytime.min).astimezone(UTC)
            end = datetime.combine(selected + timedelta(days=1), daytime.min).astimezone(UTC)
        except (ValueError, TypeError, OverflowError):
            raise AppError("VALIDATION_ERROR", "统计日期必须为 YYYY-MM-DD。", 422) from None
        with self._transaction() as connection:
            latest = {}
            for row in connection.execute("SELECT item_id, metadata FROM job_attempts"):
                attempt = json.loads(row["metadata"])
                if (
                    attempt["status"] not in {"succeeded", "failed"}
                    or attempt["finished_at"] is None
                ):
                    continue
                finished = _instant(attempt["finished_at"])
                if start <= finished < end:
                    key = (finished, attempt["attempt_number"])
                    previous = latest.get(row["item_id"])
                    if previous is None or key > previous[0]:
                        latest[row["item_id"]] = (key, attempt["status"])
            succeeded = sum(result[1] == "succeeded" for result in latest.values())
            failed = len(latest) - succeeded
            return {
                "date": selected.isoformat(),
                "timezone": str(datetime.now().astimezone().tzinfo),
                "range_start_utc": start.isoformat().replace("+00:00", "Z"),
                "range_end_utc": end.isoformat().replace("+00:00", "Z"),
                "processed": len(latest),
                "succeeded": succeeded,
                "failed": failed,
                "generated_at": _now(),
            }
