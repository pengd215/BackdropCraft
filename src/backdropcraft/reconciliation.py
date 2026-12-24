import hashlib
import json
import os
import re
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath

from .errors import AppError
from .outputs import _check_directories, _cleanup_temp, _fingerprint, _inspect_png, _owned_info
from .paths import checked_local_path
from .storage import identifier


def _dump(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _configuration(context, frozen):
    return hashlib.sha256(
        _dump({"snapshot": context["snapshot"], "item": frozen}).encode()
    ).hexdigest()


def _target(context, frozen):
    return checked_local_path(
        Path(context["request"]["output_root"]).joinpath(
            *PurePosixPath(frozen["output_relative_path"]).parts
        ),
        must_exist=False,
    )


def _evidence_paths(context, frozen, intent):
    target = _target(context, frozen)
    if os.path.normcase(str(target)) != os.path.normcase(intent["target_path"]):
        raise AppError("OUTPUT_CHANGED", "提交证据不属于冻结的输出位置。", 409)
    operation = intent["operation_id"]
    if not isinstance(operation, str) or not re.fullmatch(r"[0-9a-fA-F]{32}", operation):
        raise AppError("OUTPUT_CHANGED", "提交证据中的操作编号无效。", 409)
    temp = target.with_name(f".backdropcraft-{operation}.tmp")
    if os.path.normcase(str(temp)) != os.path.normcase(intent["temp_path"]):
        raise AppError("OUTPUT_CHANGED", "临时文件证据与操作编号不一致。", 409)
    directories = {
        Path(entry["path"]): entry["identity"] for entry in intent["directory_identities"]
    }
    if set(directories) != {*target.parent.parents, target.parent}:
        raise AppError("OUTPUT_CHANGED", "输出目录归属证据不完整。", 409)
    _check_directories(directories, intent)
    return target, temp, directories


def _receipt_matches(intent, receipt, frozen, started_at):
    if not isinstance(intent, dict) or not isinstance(receipt, dict):
        raise AppError("OUTPUT_CHANGED", "成品提交证据格式无效。", 409)
    fields = (
        "operation_id",
        "target_path",
        "temp_path",
        "temp_identity",
        "sha256",
        "bytes",
        "width",
        "height",
        "mode",
        "format",
        "directory_identities",
    )
    if any(receipt.get(key) != intent.get(key) for key in fields):
        raise AppError("OUTPUT_CHANGED", "成品回执与提交意图不一致。", 409)
    if (
        receipt.get("target_identity") != intent["temp_identity"]
        or not intent["temp_identity"]["inode"]
        or receipt["width"] != frozen["output_width"]
        or receipt["height"] != frozen["output_height"]
        or receipt["mode"] != "RGBA"
        or receipt["format"] != "PNG"
    ):
        raise AppError("OUTPUT_CHANGED", "成品身份或尺寸与冻结配置不一致。", 409)
    ended = datetime.fromisoformat(receipt["committed_at"])
    started = datetime.fromisoformat(started_at)
    if ended.tzinfo is None or started.tzinfo is None or not started <= ended <= datetime.now(UTC):
        raise AppError("OUTPUT_CHANGED", "缺少可靠的实际成品提交时间，不能补记成功。", 409)


def record_publication(jobs, item_id, attempt_id, receipt, input_info, output_info):
    with jobs._transaction(True) as connection:
        row, _, attempt = jobs._attempt(connection, item_id, attempt_id)
        intent = json.loads(row["intent"]) if row["intent"] else None
        frozen = json.loads(row["frozen"])
        context = json.loads(jobs._row(connection, "jobs", row["job_id"])["context"])
        if intent is None:
            raise AppError("OUTPUT_COMMIT_UNRECORDED", "成品缺少已登记的提交意图。", 409)
        _receipt_matches(intent, receipt, frozen, attempt["started_at"])
        _evidence_paths(context, frozen, intent)
        previous = connection.execute(
            "SELECT * FROM output_commits WHERE attempt_id = ?", (attempt_id,)
        ).fetchone()
        values = (
            attempt_id,
            item_id,
            _configuration(context, frozen),
            _dump(intent),
            _dump(receipt),
            _dump(input_info),
            _dump(output_info),
        )
        if previous is not None:
            if tuple(previous) != values:
                raise AppError("OUTPUT_CHANGED", "本次尝试已有不同的成品提交证据。", 409)
            return
        if frozen.get("previous") and receipt.get("previous_path"):
            backup = Path(receipt["target_path"]).with_name(
                f".backdropcraft-{receipt['operation_id']}.bak"
            )
            if str(backup) != receipt["previous_path"]:
                raise AppError("OUTPUT_CHANGED", "历史成图备份位置异常。", 409)
            connection.execute(
                "UPDATE output_media SET path=? WHERE item_id=? AND kind='output_content' AND path=?",
                (str(backup), frozen["previous"]["item_id"], receipt["target_path"]),
            )
        connection.execute("INSERT INTO output_commits VALUES (?, ?, ?, ?, ?, ?, ?)", values)


def _verify(jobs, row, journal, attempt, context):
    frozen = json.loads(row["frozen"])
    intent = json.loads(row["intent"])
    receipt = json.loads(journal["receipt"])
    if (
        journal["item_id"] != row["id"]
        or journal["fingerprint"] != _configuration(context, frozen)
        or json.loads(journal["intent"]) != intent
        or row["receipt"] is not None
        and json.loads(row["receipt"]) != receipt
    ):
        raise AppError("OUTPUT_CHANGED", "提交证据与图片及配置指纹不一致。", 409)
    _receipt_matches(intent, receipt, frozen, attempt["started_at"])
    if (
        type(receipt["bytes"]) is not int
        or not 0 < receipt["bytes"] <= jobs.store.settings.output_pixels * 5 + 1024 * 1024
    ):
        raise AppError("OUTPUT_CHANGED", "成品大小超出可验证范围。", 409)
    input_info = json.loads(journal["input_info"])
    output_info = json.loads(journal["output_info"])
    if (
        not isinstance(input_info, dict)
        or not isinstance(output_info, dict)
        or any(
            type(input_info.get(key)) is not int or input_info[key] < 1
            for key in ("width", "height")
        )
        or output_info.get("width") != frozen["output_width"]
        or output_info.get("height") != frozen["output_height"]
        or output_info.get("format") != "png"
        or output_info.get("relative_path") != frozen["output_relative_path"]
    ):
        raise AppError("OUTPUT_CHANGED", "成品尺寸或媒体证据不完整。", 409)
    target, temp, directories = _evidence_paths(context, frozen, intent)
    identity = receipt["target_identity"]
    _, verified_fingerprint = _inspect_png(
        target,
        identity,
        (frozen["output_width"], frozen["output_height"]),
        directories,
        intent,
        expected=receipt,
    )
    return (
        receipt,
        target,
        temp,
        directories,
        verified_fingerprint,
    )


def reconcile(jobs, job_id=None):
    with jobs._transaction() as connection:
        rows = connection.execute(
            "SELECT * FROM job_items" + (" WHERE job_id = ?" if job_id else ""),
            (job_id,) if job_id else (),
        ).fetchall()
    repaired = []
    for row in rows:
        if json.loads(row["metadata"])["status"] != "interrupted" or row["intent"] is None:
            continue
        with jobs._transaction() as connection:
            job_row = jobs._row(connection, "jobs", row["job_id"])
            _, current_run = jobs._current_run(connection, row["job_id"])
            if current_run["status"] in {"queued", "preparing_model", "running", "cancelling"}:
                continue
            attempt_row = connection.execute(
                "SELECT * FROM job_attempts WHERE item_id = ? ORDER BY rowid DESC LIMIT 1",
                (row["id"],),
            ).fetchone()
            if attempt_row is None:
                continue
            attempt = json.loads(attempt_row["metadata"])
            journal = connection.execute(
                "SELECT * FROM output_commits WHERE attempt_id = ?", (attempt_row["id"],)
            ).fetchone()
            if journal is None or journal["receipt"] is None or attempt["status"] != "interrupted":
                continue
            context = json.loads(job_row["context"])
        try:
            receipt, target, temp, directories, identity = _verify(
                jobs, row, journal, attempt, context
            )
        except (AppError, OSError, ValueError, KeyError, TypeError):
            continue
        with jobs._transaction(True) as connection:
            latest = jobs._row(connection, "job_items", row["id"])
            latest_attempt = jobs._row(connection, "job_attempts", attempt_row["id"])
            _, run = jobs._current_run(connection, row["job_id"])
            if (
                dict(latest) != dict(row)
                or dict(latest_attempt) != dict(attempt_row)
                or run["status"] in {"queued", "preparing_model", "running", "cancelling"}
                or jobs._row(connection, "jobs", row["job_id"])["context"] != job_row["context"]
            ):
                continue
            try:
                if (
                    _fingerprint(
                        _owned_info(target, receipt["target_identity"], directories, receipt)
                    )
                    != identity
                ):
                    continue
            except (AppError, OSError):
                continue
            item = json.loads(row["metadata"])
            output = json.loads(journal["output_info"])
            media_id = identifier("med")
            media = {
                "sha256": receipt["sha256"],
                "bytes": receipt["bytes"],
                **receipt["target_identity"],
                "identity": receipt["target_identity"],
                "max_bytes": jobs.store.settings.output_pixels * 5 + 1024 * 1024,
                "width": receipt["width"],
                "height": receipt["height"],
                "filename": target.name,
            }
            connection.execute(
                "INSERT INTO output_media VALUES (?, ?, 'output_content', ?, ?)",
                (media_id, row["id"], str(target), _dump(media)),
            )
            output.update(content_media_id=media_id)
            elapsed = jobs._elapsed(attempt, False)
            item.update(
                status="succeeded",
                stage=None,
                last_finished_result="succeeded",
                error=None,
                elapsed_ms=elapsed,
                input=json.loads(journal["input_info"]),
                output=output,
                _pending_reason=None,
            )
            attempt.update(
                status="succeeded",
                stage=None,
                finished_at=receipt["committed_at"],
                error=None,
                elapsed_ms=elapsed,
            )
            jobs._save(connection, "job_items", row["id"], item)
            jobs._save(connection, "job_attempts", attempt_row["id"], attempt)
            connection.execute(
                "UPDATE job_items SET receipt = ? WHERE id = ?", (_dump(receipt), row["id"])
            )
            run_row = jobs._row(connection, "job_runs", attempt_row["run_id"])
            repaired_run = json.loads(run_row["metadata"])
            repaired_run["_unfinished_reasons"].pop(row["id"], None)
            run_attempts = [
                json.loads(entry["metadata"])
                for entry in connection.execute(
                    "SELECT metadata FROM job_attempts WHERE run_id = ?", (run_row["id"],)
                )
            ]
            repaired_run["settled_count"] = sum(
                entry["status"] in {"succeeded", "failed"} for entry in run_attempts
            )
            if repaired_run["settled_count"] == repaired_run["target_count"]:
                failures = sum(entry["status"] == "failed" for entry in run_attempts)
                repaired_run.update(
                    status="cancelled"
                    if repaired_run.get("_cancel_requested")
                    else "failed"
                    if failures == len(run_attempts)
                    else "partial_failed"
                    if failures
                    else "completed",
                    error=None,
                    finished_at=max(entry["finished_at"] for entry in run_attempts),
                )
            jobs._save(connection, "job_runs", run_row["id"], repaired_run)
            _, last_run = jobs._current_run(connection, row["job_id"])
            items = [
                json.loads(entry["metadata"])
                for entry in jobs._item_rows(connection, row["job_id"])
            ]
            status = jobs._aggregate(items, last_run["status"])
            error = json.loads(jobs._row(connection, "jobs", row["job_id"])["metadata"])["error"]
            jobs._touch(
                connection,
                row["job_id"],
                status=status,
                error=error if status in {"failed", "interrupted"} else None,
            )
            repaired.append(row["id"])
        _cleanup_temp(temp, receipt["temp_identity"], directories, receipt)
    _settle_finished_runs(jobs, job_id)
    cleanup_recorded_temps(jobs, job_id)
    return repaired


def _settle_finished_runs(jobs, job_id):
    with jobs._transaction(True) as connection:
        rows = connection.execute(
            "SELECT * FROM jobs" + (" WHERE id = ?" if job_id else ""),
            (job_id,) if job_id else (),
        ).fetchall()
        for row in rows:
            run_row, run = jobs._current_run(connection, row["id"])
            if run["status"] != "interrupted":
                continue
            items = [
                json.loads(item["metadata"]) for item in jobs._item_rows(connection, row["id"])
            ]
            selected = [item for item in items if item["item_id"] in run["_item_ids"]]
            if not selected or any(
                item["status"] not in {"succeeded", "failed", "skipped"} for item in selected
            ):
                continue
            attempts = [
                json.loads(entry["metadata"])
                for entry in connection.execute(
                    "SELECT metadata FROM job_attempts WHERE run_id = ?", (run_row["id"],)
                )
            ]
            if not any(attempt["status"] == "succeeded" for attempt in attempts) or any(
                attempt["status"] not in {"succeeded", "failed"} for attempt in attempts
            ):
                continue
            failures = sum(item["status"] == "failed" for item in selected)
            run_status = (
                "cancelled"
                if run.get("_cancel_requested")
                else "failed"
                if failures == len(selected)
                else "partial_failed"
                if failures
                else "completed"
            )
            run.update(
                status=run_status,
                settled_count=len(selected),
                error=None,
                finished_at=max(
                    (attempt["finished_at"] for attempt in attempts), key=datetime.fromisoformat
                ),
                _unfinished_reasons={},
            )
            jobs._save(connection, "job_runs", run_row["id"], run)
            status = jobs._aggregate(items, run_status)
            error = json.loads(row["metadata"])["error"]
            jobs._touch(
                connection,
                row["id"],
                status=status,
                error=error if status in {"failed", "interrupted"} else None,
            )


def prepare_retry(jobs, connection, job_id, rows, *, archive=False):
    context = json.loads(jobs._row(connection, "jobs", job_id)["context"])
    for row in rows:
        if row["intent"] is None and row["receipt"] is None:
            continue
        if row["receipt"] is not None:
            raise AppError(
                "OUTPUT_RECONCILIATION_REQUIRED",
                "此图片已有成品回执，但未能完成对账，请保留证据并检查原输出。",
                409,
            )
        frozen = json.loads(row["frozen"])
        target = _target(context, frozen)
        try:
            intent = json.loads(row["intent"])
            operation = intent["operation_id"]
            if (
                not isinstance(operation, str)
                or not re.fullmatch(r"[0-9a-fA-F]{32}", operation)
                or os.path.normcase(intent["target_path"]) != os.path.normcase(str(target))
                or os.path.normcase(intent["temp_path"])
                != os.path.normcase(str(target.with_name(f".backdropcraft-{operation}.tmp")))
                or not intent["temp_identity"]["inode"]
            ):
                raise ValueError
        except (ValueError, KeyError, TypeError):
            raise AppError(
                "OUTPUT_RECONCILIATION_REQUIRED", "提交意图不完整，不能安全归档或重试。", 409
            ) from None
        if os.path.lexists(target):
            raise AppError(
                "OUTPUT_RECONCILIATION_REQUIRED",
                "输出已存在但缺少可核对的完整提交回执，不能覆盖或猜测成功。",
                409,
            )
        attempt_row = connection.execute(
            "SELECT * FROM job_attempts WHERE item_id = ? ORDER BY rowid DESC LIMIT 1",
            (row["id"],),
        ).fetchone()
        journal = (
            connection.execute(
                "SELECT * FROM output_commits WHERE attempt_id = ?", (attempt_row["id"],)
            ).fetchone()
            if attempt_row
            else None
        )
        if attempt_row is None or journal is not None and journal["receipt"] is not None:
            raise AppError(
                "OUTPUT_RECONCILIATION_REQUIRED", "提交证据尚未完成对账，不能重新执行。", 409
            )
        if archive:
            if journal is None:
                connection.execute(
                    "INSERT INTO output_commits VALUES (?, ?, ?, ?, NULL, NULL, NULL)",
                    (attempt_row["id"], row["id"], _configuration(context, frozen), row["intent"]),
                )
            connection.execute("UPDATE job_items SET intent = NULL WHERE id = ?", (row["id"],))


def cleanup_recorded_temps(jobs, job_id=None):
    with jobs._transaction() as connection:
        records = connection.execute(
            "SELECT c.*, i.frozen, i.job_id, i.intent AS active_intent, a.metadata AS attempt, j.context "
            "FROM output_commits c JOIN job_items i ON c.item_id = i.id "
            "JOIN job_attempts a ON c.attempt_id = a.id JOIN jobs j ON i.job_id = j.id"
            + (" WHERE i.job_id = ?" if job_id else ""),
            (job_id,) if job_id else (),
        ).fetchall()
    for record in records:
        try:
            status = json.loads(record["attempt"])["status"]
            if status != "succeeded" and not (
                status in {"failed", "interrupted"}
                and record["receipt"] is None
                and record["active_intent"] != record["intent"]
            ):
                continue
            context, frozen = json.loads(record["context"]), json.loads(record["frozen"])
            if record["fingerprint"] != _configuration(context, frozen):
                continue
            intent = json.loads(record["intent"])
            _, temp, directories = _evidence_paths(context, frozen, intent)
            _cleanup_temp(temp, intent["temp_identity"], directories, intent)
        except (AppError, OSError, KeyError, ValueError, TypeError):
            continue
