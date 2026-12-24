import io
import json
import os
import shutil
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path

import pytest
from PIL import Image

from backdropcraft import jobs
from backdropcraft.config import Settings
from backdropcraft.errors import AppError
from backdropcraft.jobs import JobService
from backdropcraft.outputs import write_png_no_replace
from backdropcraft.planning import build_plan
from backdropcraft.scanning import scan_directory
from backdropcraft.storage import Store, identifier

READY = {
    "worker_ready": True,
    "model_ready": True,
    "model_id": "test-only",
    "model_digest": "a" * 64,
    "pipeline_version": "test-pipeline",
    "blocking_reasons": [],
}


def image_bytes(color="white"):
    with Image.new("RGB", (8, 6), color) as image:
        stream = io.BytesIO()
        image.save(stream, format="PNG")
        return stream.getvalue()


def metadata(store, table, resource_id):
    with store.connect() as connection:
        return json.loads(
            connection.execute(
                f"SELECT metadata FROM {table} WHERE id = ?", (resource_id,)
            ).fetchone()[0]
        )


def update_metadata(store, table, resource_id, **changes):
    data = metadata(store, table, resource_id)
    data.update(changes)
    with store.connect() as connection:
        connection.execute(
            f"UPDATE {table} SET metadata = ? WHERE id = ?", (json.dumps(data), resource_id)
        )


def count(store, table):
    with store.connect() as connection:
        return connection.execute(f"SELECT count(*) FROM {table}").fetchone()[0]


def reservation_states(store, targets):
    with store.connect() as connection:
        return jobs.reservation_states(connection, targets)


@pytest.fixture
def store(tmp_path):
    return Store(Settings(data_dir=tmp_path / "data"))


@pytest.fixture
def service(store):
    return JobService(store, lambda: dict(READY))


@pytest.fixture
def plans(store, tmp_path):
    def make(*, root=None, output=None, name="product.png", logo=False):
        resources = {}
        scan = None
        if root is None:
            upload = store.save_input(image_bytes(), name, None, identifier("upload_scope"))[1]
            resources[upload["upload_id"]] = upload
            source = {"kind": "single", "upload_id": upload["upload_id"]}
        else:
            scan = scan_directory(root)
            scan_id = identifier("scn")
            source = {"kind": "folder", "scan_id": scan_id}
            with store.connect() as connection:
                connection.execute(
                    "INSERT INTO preparations VALUES (?, 'scan', ?, ?, ?, ?)",
                    (
                        scan_id,
                        json.dumps(
                            {
                                "scan_id": scan_id,
                                "status": "completed",
                                "input_root": str(root),
                                "expires_at": "2999-01-01T00:00:00Z",
                            }
                        ),
                        json.dumps({"request": {"input_root": str(root)}}),
                        json.dumps(asdict(scan)),
                        "req_test",
                    ),
                )
        payload = {
            "source": source,
            "output_root": str(output or tmp_path / identifier("output")),
            "material_mode": "uniform",
            "globals": {
                "background": {"kind": "solid", "color": "#FFFFFF"},
                "logo": None,
                "watermark": None,
            },
            "overrides": [],
            "ratio": "original",
            "output_format": "png",
            "skip_policy": "never",
            "expected_capabilities_revision": 1,
        }
        if logo:
            asset = store.save_input(
                image_bytes("red"), "logo.png", "logo", identifier("asset_scope")
            )[1]
            resources[asset["asset_id"]] = asset
            payload["globals"]["logo"] = {"asset_id": asset["asset_id"]}
        result = build_plan(
            payload,
            settings=store.settings,
            scan=scan,
            input_root=str(root) if root else None,
            resources=resources,
            read_resource=store.read_resource,
            runtime=READY,
        )
        assert not [issue for issue in result["issues"] if issue["severity"] == "blocking"], result[
            "issues"
        ]
        plan_id = identifier("pln")
        plan = {
            "plan_id": plan_id,
            "status": "ready",
            "revision": 3,
            "source": source,
            "output_root": payload["output_root"],
            "material_mode": "uniform",
            "created_at": "2026-01-01T00:00:00Z",
            "ready_at": "2026-01-01T00:00:01Z",
            "expires_at": "2999-01-01T00:00:00Z",
            "summary": result["summary"],
            "snapshot": result["snapshot"],
            "issue_counts": {
                severity: sum(issue["severity"] == severity for issue in result["issues"])
                for severity in ("blocking", "warning", "info")
            },
            "error": None,
            "job_id": None,
        }
        with store.connect() as connection:
            connection.execute(
                "INSERT INTO preparations VALUES (?, 'plan', ?, ?, ?, ?)",
                (
                    plan_id,
                    json.dumps(plan),
                    json.dumps({"request": payload, "resources": resources, "runtime": READY}),
                    json.dumps(result),
                    "req_test",
                ),
            )
            connection.executemany(
                "INSERT INTO preparation_refs VALUES (?, ?)",
                [(plan_id, resource_id) for resource_id in resources],
            )
        return {
            "plan_id": plan_id,
            "expected_plan_revision": 3,
            "acknowledge_warning_ids": [
                issue["issue_id"] for issue in result["issues"] if issue["severity"] == "warning"
            ],
        }

    return make


@pytest.fixture
def folder(tmp_path):
    root = tmp_path / "source"
    root.mkdir()
    (root / "1.png").write_bytes(image_bytes())
    (root / "2.png").write_bytes(image_bytes("blue"))
    (root / "group").mkdir()
    (root / "group" / "3.png").write_bytes(image_bytes("green"))
    return root


def submit(service, payload, scope=None):
    return service.submit(payload, scope or identifier("job_scope"), "req_submit")[1]


def test_submission_filesystem_review_does_not_hold_writer(service, plans, folder, monkeypatch):
    payload = plans(root=folder)
    original = jobs.scan_directory
    observed = []

    def scan_while_worker_checkpoints(*args, **kwargs):
        with service.store.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            connection.execute(
                "UPDATE application_metadata SET value = value WHERE key = 'queue_state'"
            )
            observed.append(True)
        return original(*args, **kwargs)

    monkeypatch.setattr(jobs, "scan_directory", scan_while_worker_checkpoints)
    assert submit(service, payload)["status"] == "queued"
    assert observed == [True]


def succeed(service, claim, index=0, committed_at=None):
    item = claim["items"][index]
    item_id = item["item_id"]
    attempt_id = service.start_item(claim["job_id"], item_id)
    service.stage(item_id, attempt_id, "removing_background")
    service.stage(item_id, attempt_id, "compositing")
    service.stage(item_id, attempt_id, "saving")
    target = (
        Path(claim["context"]["request"]["output_root"]) / item["frozen"]["output_relative_path"]
    )

    def committed(receipt):
        if committed_at:
            receipt["committed_at"] = committed_at
        media_id = service.register_media(item_id, "output_content", target, {"format": "png"})
        service.succeed(
            item_id,
            attempt_id,
            receipt,
            {"width": 8, "height": 6, "thumbnail_media_id": None},
            {
                "width": 8,
                "height": 6,
                "content_media_id": media_id,
                "path": "do-not-expose",
            },
        )

    with Image.new("RGBA", (8, 6), "white") as image:
        write_png_no_replace(
            image,
            target,
            operation_id=identifier("op").split("_")[1],
            record_intent=lambda intent: service.record_intent(item_id, intent),
            record_committed=committed,
        )
    return item_id, attempt_id


def assert_error(code, action):
    with pytest.raises(AppError) as caught:
        action()
    assert caught.value.code == code
    return caught.value


def test_schema_migration_keeps_existing_resources(store):
    upload = store.save_input(image_bytes(), "p.png", None, "upload")[1]
    restarted = Store(store.settings)
    assert restarted.read_resource(upload["upload_id"]) == image_bytes()
    with restarted.connect() as connection:
        assert connection.execute("PRAGMA user_version").fetchone()[0] == 5
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []
    assert JobService(restarted).queue() == {
        "revision": 1,
        "dispatch_state": "open",
        "recovery_generation": None,
        "interrupted_job_ids": [],
        "active_job_id": None,
        "active_run_id": None,
        "queued_count": 0,
    }


def test_submit_consumes_plan_and_persists_original_replay(service, store, plans):
    payload = plans(logo=True)
    accepted = service.submit(payload, "submit-key", "req_submit")
    job = accepted[1]
    assert accepted[0] == 201 and accepted[2] is False
    assert job["status"] == "queued" and job["counts"]["pending"] == 1
    assert job["current_run"]["queue_position"] == 1
    assert job["can_cancel"] and not job["can_retry"] and not job["can_recover"]
    assert "context" not in job
    plan = metadata(store, "preparations", payload["plan_id"])
    assert job["snapshot"] == plan["snapshot"]
    assert (
        plan["status"] == "consumed" and plan["revision"] == 4 and plan["job_id"] == job["job_id"]
    )
    assert_error("PLAN_ALREADY_CONSUMED", lambda: submit(service, payload))
    assert_error(
        "IDEMPOTENCY_KEY_REUSED",
        lambda: service.submit({**payload, "expected_plan_revision": 20}, "submit-key", "new"),
    )
    claim = service.claim_run()
    assert claim["context"]["snapshot"] == plan["snapshot"]
    assert claim["context"]["input_root"] is None and claim["items"][0]["frozen"]["sequence"] == 1
    assert service.get(job["job_id"])["status"] == "preparing_model"
    restarted = JobService(Store(store.settings))
    assert restarted.submit(payload, "submit-key", "another-request") == (201, job, True)
    assert count(store, "jobs") == count(store, "job_runs") == count(store, "job_items") == 1
    with store.connect() as connection:
        asset = connection.execute("SELECT id FROM resources WHERE kind = 'asset'").fetchone()[0]
    assert store.get_asset(asset)["expires_at"] is None


def test_default_runtime_rejects_and_does_not_consume_key(store, service, plans):
    payload = plans()
    error = assert_error(
        "WORKER_UNAVAILABLE", lambda: JobService(store).submit(payload, "job", "req")
    )
    assert error.status == 503 and count(store, "jobs") == 0
    assert service.submit(payload, "job", "req")[0] == 201


@pytest.mark.parametrize(
    "change,code",
    [
        ({"worker_ready": False}, "WORKER_UNAVAILABLE"),
        ({"model_ready": False}, "MODEL_NOT_READY"),
        ({"blocking_reasons": ["DEPENDENCY_MISSING"]}, "MODEL_NOT_READY"),
        ({"model_digest": "b" * 64}, "MODEL_VERSION_UNAVAILABLE"),
        ({"model_id": "other"}, "MODEL_VERSION_UNAVAILABLE"),
        ({"pipeline_version": "other"}, "PLAN_STALE"),
    ],
)
def test_current_runtime_revalidation(store, plans, change, code):
    payload = plans()
    assert_error(
        code, lambda: JobService(store, lambda: {**READY, **change}).submit(payload, "job", "req")
    )
    assert count(store, "jobs") == 0
    assert metadata(store, "preparations", payload["plan_id"])["status"] == "ready"


def test_plan_revision_expiry_warnings_and_resources(service, store, plans):
    payload = plans(logo=True)
    assert_error(
        "REVISION_CONFLICT", lambda: submit(service, {**payload, "expected_plan_revision": 2})
    )
    for warnings in ([], ["unknown"], payload["acknowledge_warning_ids"] * 2):
        assert_error(
            "WARNINGS_NOT_ACKNOWLEDGED",
            lambda warnings=warnings: submit(
                service, {**payload, "acknowledge_warning_ids": warnings}
            ),
        )
    update_metadata(store, "preparations", payload["plan_id"], expires_at="2000-01-01T00:00:00Z")
    assert_error("PLAN_EXPIRED", lambda: submit(service, payload))
    update_metadata(
        store,
        "preparations",
        payload["plan_id"],
        expires_at="2999-01-01T00:00:00Z",
        status="invalid",
    )
    assert_error("PLAN_NOT_READY", lambda: submit(service, payload))
    update_metadata(store, "preparations", payload["plan_id"], status="ready")
    with store.connect() as connection:
        filename = connection.execute(
            "SELECT original_path FROM resources WHERE kind = 'asset'"
        ).fetchone()[0]
    (store.blobs / filename).write_bytes(image_bytes("yellow"))
    assert_error("RESOURCE_UNAVAILABLE", lambda: submit(service, payload))
    assert count(store, "jobs") == 0


@pytest.mark.parametrize("change", ["new_image", "new_directory", "changed_image", "deleted_image"])
def test_submit_rechecks_original_scan(service, store, plans, folder, change):
    payload = plans(root=folder)
    if change == "new_image":
        (folder / "new.png").write_bytes(image_bytes())
    elif change == "new_directory":
        (folder / "empty").mkdir()
    elif change == "changed_image":
        (folder / "1.png").write_bytes(image_bytes("red"))
    else:
        (folder / "1.png").unlink()
    assert_error("SCAN_STALE", lambda: submit(service, payload))
    assert count(store, "jobs") == 0


def test_frozen_warning_ids_and_structure_are_not_rebuilt(service, store, plans, folder):
    (folder / "broken.png").write_bytes(b"invalid PNG")
    payload = plans(root=folder)
    original = metadata(store, "preparations", payload["plan_id"])
    job = submit(service, payload)
    assert job["counts"]["total"] == 4
    assert payload["acknowledge_warning_ids"]
    with store.connect() as connection:
        result = json.loads(
            connection.execute(
                "SELECT result FROM preparations WHERE id = ?", (payload["plan_id"],)
            ).fetchone()[0]
        )
    assert [
        issue["issue_id"] for issue in result["issues"] if issue["severity"] == "warning"
    ] == payload["acknowledge_warning_ids"]
    assert original["snapshot"] == metadata(store, "preparations", payload["plan_id"])["snapshot"]
    assert (
        service.list_attempts(
            job["job_id"], service.list_items(job["job_id"])["items"][0]["item_id"]
        )["total"]
        == 0
    )


def test_reservations_are_exclusive_across_jobs_and_parent_paths(
    service, store, plans, folder, tmp_path
):
    output = tmp_path / "output"
    first = plans(output=output, name="file.png")
    same = plans(output=output, name="file.png")
    (folder / "file.png").mkdir()
    (folder / "file.png" / "child.png").write_bytes(image_bytes())
    nested = plans(root=folder, output=output)
    job = submit(service, first)
    assert_error("OUTPUT_CONFLICT", lambda: submit(service, same))
    assert_error("OUTPUT_CONFLICT", lambda: submit(service, nested))
    assert count(store, "jobs") == 1 and count(store, "output_reservations") == 1
    assert not (output / "file.png").exists()
    service.claim_run()
    service.finish_run(job["job_id"], AppError("MODEL_LOAD_FAILED", "无法载入模型。", 503))
    assert count(store, "output_reservations") == 0
    assert submit(service, same)["status"] == "queued"


def test_deleting_a_published_output_releases_only_that_reservation(
    service, store, plans, tmp_path
):
    output = tmp_path / "output"
    blocked = plans(output=output)
    first = submit(service, plans(output=output))
    claim = service.claim_run()
    service.running(first["job_id"])
    item_id, _ = succeed(service, claim)
    service.finish_run(first["job_id"])
    target = output / "product.png"
    assert service.get(first["job_id"])["status"] == "completed"
    assert target.exists() and count(store, "output_reservations") == 1
    assert_error("OUTPUT_CONFLICT", lambda: submit(service, blocked))
    target.unlink()
    second = submit(service, plans(output=output))
    assert second["status"] == "queued"
    assert count(store, "jobs") == 2 and count(store, "output_reservations") == 1
    with store.connect() as connection:
        holder = connection.execute("SELECT item_id FROM output_reservations").fetchone()[0]
        evidence = connection.execute(
            "SELECT receipt, intent FROM job_items WHERE id = ?", (item_id,)
        ).fetchone()
    assert holder != item_id
    assert evidence["receipt"] is not None and evidence["intent"] is not None
    assert service.get_item(first["job_id"], item_id)["status"] == "succeeded"


def test_deleting_the_whole_output_directory_releases_reservations(
    service, store, plans, folder, tmp_path
):
    output = tmp_path / "output"
    first = submit(service, plans(root=folder, output=output))
    claim = service.claim_run()
    service.running(first["job_id"])
    for index in range(3):
        succeed(service, claim, index)
    service.finish_run(first["job_id"])
    assert count(store, "output_reservations") == 3
    assert (output / "group" / "3.png").exists()
    shutil.rmtree(output)
    assert reservation_states(store, [output / "1.png", output / "group" / "3.png"]) == [
        "stale",
        "stale",
    ]
    assert submit(service, plans(root=folder, output=output))["status"] == "queued"
    assert count(store, "jobs") == 2 and count(store, "output_reservations") == 3
    assert service.get(first["job_id"])["status"] == "completed"


def test_reservation_states_separates_live_claims_from_stale_ones(service, store, plans, tmp_path):
    output = tmp_path / "output"
    product = output / "product.png"
    assert reservation_states(store, [product, output / "other.png"]) == ["free", "free"]
    job = submit(service, plans(output=output, name="product.png"))
    claim = service.claim_run()
    service.running(job["job_id"])
    assert reservation_states(store, [product]) == ["occupied"]
    succeed(service, claim)
    service.finish_run(job["job_id"])
    assert reservation_states(store, [product, output / "other.png"]) == ["occupied", "free"]
    assert reservation_states(store, [product / "child.png"]) == ["occupied"]
    product.unlink()
    assert reservation_states(store, [product, product / "child.png"]) == ["stale", "stale"]


def test_no_overwrite_after_preflight(service, plans, tmp_path):
    output = tmp_path / "output"
    payload = plans(output=output)
    output.mkdir()
    target = output / "product.png"
    target.write_bytes(b"user content")
    assert_error("OUTPUT_CONFLICT", lambda: submit(service, payload))
    assert target.read_bytes() == b"user content"


def test_windows_short_path_alias_reservation(service, plans, tmp_path):
    if os.name != "nt":
        pytest.skip("Windows 8.3 aliases only")
    import ctypes

    output = tmp_path / "long output directory name"
    output.mkdir()
    buffer = ctypes.create_unicode_buffer(32768)
    size = ctypes.windll.kernel32.GetShortPathNameW(str(output), buffer, len(buffer))
    if not size or os.path.normcase(buffer.value) == os.path.normcase(str(output)):
        pytest.skip("8.3 short names are unavailable on this volume")
    first = plans(output=output)
    alias = plans(output=Path(buffer.value))
    submit(service, first)
    assert_error("OUTPUT_CONFLICT", lambda: submit(service, alias))


def test_acceptance_transaction_rolls_back_every_queue_fact(service, store, plans):
    payload = plans()
    before = service.queue()
    with store.connect() as connection:
        connection.executescript(
            "CREATE TRIGGER reject_jobs_idempotency BEFORE INSERT ON idempotency BEGIN SELECT RAISE(ABORT, 'test failure'); END;"
        )
    with pytest.raises(sqlite3.IntegrityError):
        submit(service, payload, "submit-key")
    for table in ("jobs", "job_items", "job_runs", "output_reservations"):
        assert count(store, table) == 0
    assert service.queue() == before
    plan = metadata(store, "preparations", payload["plan_id"])
    assert plan["status"] == "ready" and plan["revision"] == 3
    assert list(Path(plan["output_root"]).iterdir()) == []
    with store.connect() as connection:
        connection.execute("DROP TRIGGER reject_jobs_idempotency")
    assert service.submit(payload, "submit-key", "req")[0] == 201


def test_cross_connection_submit_and_claim_are_serialized(service, store, plans):
    payload = plans()
    other = JobService(Store(store.settings), lambda: dict(READY))
    with ThreadPoolExecutor(2) as executor:
        accepted = list(
            executor.map(
                lambda instance: instance.submit(payload, "same-key", "req"), (service, other)
            )
        )
    assert sorted(result[2] for result in accepted) == [False, True]
    assert accepted[0][1] == accepted[1][1]
    with ThreadPoolExecutor(2) as executor:
        claimed = list(executor.map(lambda instance: instance.claim_run(), (service, other)))
    assert sum(result is not None for result in claimed) == 1


def test_fifo_attempts_progress_partial_failure_and_media(service, store, plans, folder):
    service.save_preferences({"language": "zh-CN", "single_priority": False}, "fifo")
    first = submit(service, plans(root=folder))
    second = submit(service, plans())
    assert second["current_run"]["queue_sequence"] > first["current_run"]["queue_sequence"]
    assert second["current_run"]["queue_position"] == 2
    claim = service.claim_run()
    assert claim["job_id"] == first["job_id"] and service.claim_run() is None
    assert service.queue()["active_run_id"] == claim["run_id"]
    assert service.get(second["job_id"])["current_run"]["queue_position"] == 1
    service.running(first["job_id"])
    successful_id, successful_attempt = succeed(service, claim)
    failed_id = claim["items"][1]["item_id"]
    attempt_id = service.start_item(first["job_id"], failed_id)
    assert service.get(first["job_id"])["current_item"]["stage"] == "reading"
    assert_error(
        "INVALID_JOB_STATE",
        lambda: service.start_item(first["job_id"], claim["items"][2]["item_id"]),
    )
    error = AppError(
        "INVALID_IMAGE",
        "图片损坏。",
        422,
        [
            {
                "field": None,
                "reason": "decode_failed",
                "relative_path": "2.png",
                "temp_path": "private-path",
            }
        ],
        retryable=True,
    )
    service.fail_item(failed_id, attempt_id, error)
    succeed(service, claim, 2)
    service.finish_run(first["job_id"])
    result = service.get(first["job_id"])
    assert result["status"] == result["current_run"]["status"] == "partial_failed"
    assert result["counts"]["succeeded"] == 2 and result["counts"]["failed"] == 1
    assert result["progress"] == {"settled": 3, "total": 3, "fraction": 1}
    assert result["current_item"] is None and result["current_run"]["finished_at"]
    failed = service.get_item(first["job_id"], failed_id)
    assert failed["error"]["code"] == "INVALID_IMAGE" and failed["error"]["retryable"] is True
    assert failed["error"]["details"] == [
        {"field": None, "reason": "decode_failed", "relative_path": "2.png"}
    ]
    item = service.get_item(first["job_id"], successful_id)
    assert item["attempt_count"] == 1 and item["last_finished_result"] == "succeeded"
    assert "path" not in item["output"] and "receipt" not in item and "intent" not in item
    attempt = service.list_attempts(first["job_id"], successful_id)["items"][0]
    assert attempt["attempt_id"] == successful_attempt and attempt["status"] == "succeeded"
    assert attempt["stage"] is None and attempt["elapsed_ms"] >= 0
    with store.connect() as connection:
        media = connection.execute(
            "SELECT * FROM output_media WHERE id = ?", (item["output"]["content_media_id"],)
        ).fetchone()
        info = json.loads(media["metadata"])
        assert info["bytes"] > 0 and info["max_bytes"] >= info["bytes"]
        assert info["sha256"] and info["identity"]["inode"]
        receipt = json.loads(
            connection.execute(
                "SELECT receipt FROM job_items WHERE id = ?", (successful_id,)
            ).fetchone()[0]
        )
    assert attempt["finished_at"] == receipt["committed_at"]
    assert count(store, "output_reservations") == 3
    assert service.claim_run()["job_id"] == second["job_id"]


@pytest.mark.parametrize("mode", ["all_failed", "model_failure", "system_during_item", "completed"])
def test_terminal_aggregation_and_no_invented_attempts(service, store, plans, folder, mode):
    job = submit(service, plans(root=folder))
    claim = service.claim_run()
    if mode == "model_failure":
        service.finish_run(job["job_id"], AppError("MODEL_LOAD_FAILED", "模型加载失败。", 503))
    else:
        service.running(job["job_id"])
        if mode == "system_during_item":
            service.start_item(job["job_id"], claim["items"][0]["item_id"])
            service.finish_run(job["job_id"], AppError("DISK_FULL", "磁盘空间不足。", 507))
        else:
            for index, item in enumerate(claim["items"]):
                if mode == "completed":
                    succeed(service, claim, index)
                else:
                    attempt = service.start_item(job["job_id"], item["item_id"])
                    service.fail_item(
                        item["item_id"], attempt, AppError("INPUT_CHANGED", "来源已改变。", 409)
                    )
            service.finish_run(job["job_id"])
    result = service.get(job["job_id"])
    assert result["status"] == ("completed" if mode == "completed" else "failed")
    expected_attempts = 0 if mode == "model_failure" else 1 if mode == "system_during_item" else 3
    assert count(store, "job_attempts") == expected_attempts
    assert result["counts"]["pending"] == 3 - expected_attempts
    assert result["counts"]["processing"] == 0
    assert result["progress"]["settled"] == expected_attempts


def test_recover_preserves_receipts_intents_fifo_and_confirm_replay(service, store, plans, folder):
    service.save_preferences({"language": "zh-CN", "single_priority": False}, "fifo")
    first = submit(service, plans(root=folder))
    second = submit(service, plans())
    claim = service.claim_run()
    service.running(first["job_id"])
    succeeded_id, _ = succeed(service, claim)
    interrupted_id = claim["items"][1]["item_id"]
    attempt_id = service.start_item(first["job_id"], interrupted_id)
    target = (
        Path(claim["context"]["request"]["output_root"])
        / claim["items"][1]["frozen"]["output_relative_path"]
    )
    intent = {
        "target_path": str(target),
        "operation_id": "test-intent",
        "sha256": "b" * 64,
        "bytes": 1,
    }
    service.record_intent(interrupted_id, intent)
    target.write_bytes(b"unknown committed file")
    restarted = JobService(Store(store.settings), lambda: dict(READY))
    restarted.recover()
    result = restarted.get(first["job_id"])
    assert result["status"] == result["current_run"]["status"] == "interrupted"
    assert (
        result["counts"]["succeeded"]
        == result["counts"]["interrupted"]
        == result["counts"]["pending"]
        == 1
    )
    assert result["progress"]["fraction"] == 1 / 3
    assert metadata(store, "job_attempts", attempt_id)["status"] == "interrupted"
    assert restarted.get_item(first["job_id"], interrupted_id)["output"] is None
    with store.connect() as connection:
        assert (
            json.loads(
                connection.execute(
                    "SELECT intent FROM job_items WHERE id = ?", (interrupted_id,)
                ).fetchone()[0]
            )
            == intent
        )
        assert connection.execute(
            "SELECT receipt FROM job_items WHERE id = ?", (succeeded_id,)
        ).fetchone()[0]
    assert count(store, "output_reservations") == 3
    assert restarted.claim_run() is None
    queue = restarted.queue()
    assert queue["dispatch_state"] == "recovery_required" and queue["queued_count"] == 1
    assert queue["interrupted_job_ids"] == [first["job_id"]]
    assert (
        restarted.get(second["job_id"])["current_run"]["queue_sequence"]
        == second["current_run"]["queue_sequence"]
    )
    confirm = {
        "expected_revision": queue["revision"],
        "recovery_generation": queue["recovery_generation"],
    }
    assert_error(
        "REVISION_CONFLICT",
        lambda: restarted.confirm_recovery({**confirm, "expected_revision": 0}, "bad-revision"),
    )
    assert_error(
        "RECOVERY_STATE_CHANGED",
        lambda: restarted.confirm_recovery(
            {**confirm, "recovery_generation": "wrong"}, "bad-generation"
        ),
    )
    accepted = restarted.confirm_recovery(confirm, "confirm")
    assert accepted[0] == 200 and accepted[1]["dispatch_state"] == "open"
    assert restarted.claim_run()["job_id"] == second["job_id"]
    assert JobService(Store(store.settings)).confirm_recovery(confirm, "confirm") == (
        200,
        accepted[1],
        True,
    )
    assert_error(
        "IDEMPOTENCY_KEY_REUSED",
        lambda: restarted.confirm_recovery({**confirm, "expected_revision": 1}, "confirm"),
    )
    assert restarted.get(first["job_id"])["status"] == "interrupted"
    assert target.read_bytes() == b"unknown committed file"


def test_new_submissions_cannot_bypass_recovery_generation(service, plans):
    first = submit(service, plans())
    service.recover()
    queue = service.queue()
    confirm = {
        "expected_revision": queue["revision"],
        "recovery_generation": queue["recovery_generation"],
    }
    second = submit(service, plans())
    assert service.claim_run() is None
    assert_error("REVISION_CONFLICT", lambda: service.confirm_recovery(confirm, "confirm-old"))
    service.recover()
    refreshed = service.queue()
    assert refreshed["recovery_generation"] != confirm["recovery_generation"]
    assert_error(
        "RECOVERY_STATE_CHANGED",
        lambda: service.confirm_recovery(confirm, "confirm-old-generation"),
    )
    service.confirm_recovery(
        {
            "expected_revision": refreshed["revision"],
            "recovery_generation": refreshed["recovery_generation"],
        },
        "confirm-new",
    )
    assert service.claim_run()["job_id"] == first["job_id"]
    assert service.get(second["job_id"])["status"] == "queued"


def test_uncertain_commit_remains_interrupted_and_public_errors_are_safe(service, store, plans):
    job = submit(service, plans())
    claim = service.claim_run()
    service.running(job["job_id"])
    item_id, attempt_id = succeed(service, claim)
    service.fail_item(
        item_id,
        attempt_id,
        AppError(
            "OUTPUT_COMMIT_UNRECORDED",
            "成品提交情况不明。",
            500,
            [
                {
                    "target_path": "private-root",
                    "temp_path": "private-temp",
                    "commit_may_exist": True,
                }
            ],
        ),
    )
    service.finish_run(job["job_id"])
    item = service.get_item(job["job_id"], item_id)
    assert item["status"] == "interrupted" and item["stage"] is None and item["output"] is None
    assert item["error"] == {
        "code": "OUTPUT_COMMIT_UNRECORDED",
        "message": "成品提交情况不明。",
        "request_id": "req_submit",
        "retryable": False,
        "details": [],
    }
    assert service.get(job["job_id"])["status"] == "interrupted"
    assert service.stats_daily()["processed"] == 0
    assert count(store, "output_reservations") == 1


def test_stop_after_current_item_leaves_pending_without_attempts(service, store, plans, folder):
    job = submit(service, plans(root=folder))
    claim = service.claim_run()
    service.running(job["job_id"])
    succeed(service, claim)
    service.finish_run(job["job_id"], AppError("WORKER_INTERRUPTED", "服务停止。", 503))
    result = service.get(job["job_id"])
    assert result["status"] == "interrupted" and result["counts"]["pending"] == 2
    assert count(store, "job_attempts") == 1
    assert count(store, "output_reservations") == 1


def test_signed_keyset_pages_filters_directories_and_resource_binding(
    service, store, plans, folder
):
    job = submit(service, plans(root=folder))
    job_id = job["job_id"]
    page = service.list_items(job_id, limit=1)
    assert page["total"] == 3 and page["next_cursor"]
    cursor = page["next_cursor"]
    claim = service.claim_run()
    service.running(job_id)
    succeed(service, claim)
    other = submit(service, plans())
    next_page = JobService(Store(store.settings)).list_items(job_id, cursor=cursor, limit=2)
    assert [item["sequence"] for item in next_page["items"]] == [2, 3]
    assert next_page["revision"] > page["revision"] and next_page["next_cursor"] is None
    assert_error("INVALID_CURSOR", lambda: service.list_items(other["job_id"], cursor=cursor))
    assert_error(
        "INVALID_CURSOR", lambda: service.list_items(job_id, cursor=cursor, status=["pending"])
    )
    assert_error("INVALID_CURSOR", lambda: service.list_directories(job_id, cursor=cursor))
    assert_error("INVALID_CURSOR", lambda: service.list_items(job_id, cursor="tampered" + cursor))
    assert service.list_items(job_id, directory=".")["total"] == 2
    assert service.list_items(job_id, directory=".", include_descendants=True)["total"] == 3
    assert service.list_items(job_id, directory="group", status=["pending"])["total"] == 1
    assert service.list_items(job_id, status=["failed", "pending"])["total"] == 2
    directories = service.list_directories(job_id)["items"]
    assert (
        directories[0]["direct_counts"]["total"] == 2
        and directories[0]["subtree_counts"]["total"] == 3
    )
    assert directories[0]["subtree_counts"]["succeeded"] == 1
    assert service.list_directories(job_id, parent_path=".")["items"][0]["relative_path"] == "group"
    assert service.list_directories(other["job_id"])["items"][0]["relative_path"] == "."
    runs = service.list_runs(job_id)
    assert runs["items"][0]["created_at"] and runs["items"][0]["error"] is None
    assert service.list_jobs(type="folder", status=["running"])["total"] == 1
    assert service.list_jobs(status=["queued"])["items"][0]["job_id"] == other["job_id"]
    jobs_page = service.list_jobs(limit=1)
    assert (
        service.list_jobs(limit=1, cursor=jobs_page["next_cursor"])["items"][0]["job_id"]
        != jobs_page["items"][0]["job_id"]
    )
    summary = jobs_page["items"][0]
    assert "input_root" not in summary and "current_item" not in summary
    assert service.list_jobs(created_from="2999-01-01T00:00:00Z")["total"] == 0
    assert service.list_jobs(created_before="2000-01-01T00:00:00Z")["total"] == 0
    item_id = page["items"][0]["item_id"]
    assert_error("RESOURCE_NOT_FOUND", lambda: service.get_item(other["job_id"], item_id))
    assert_error("RESOURCE_NOT_FOUND", lambda: service.list_attempts(other["job_id"], item_id))


@pytest.mark.parametrize(
    "query",
    [
        {"limit": 0},
        {"limit": 201},
        {"limit": True},
        {"directory": "../escape"},
        {"directory": "group\\child"},
        {"include_descendants": False},
        {"status": "pending"},
        {"status": ["invalid"]},
        {"unknown": True},
    ],
)
def test_invalid_list_queries(service, plans, query):
    job = submit(service, plans())
    assert_error("VALIDATION_ERROR", lambda: service.list_items(job["job_id"], **query))


def test_daily_uses_last_finished_attempt_per_item_and_preserves_previous_day(
    service, store, plans
):
    job = submit(service, plans())
    claim = service.claim_run()
    service.running(job["job_id"])
    item_id = claim["items"][0]["item_id"]
    attempt = service.start_item(job["job_id"], item_id)
    service.fail_item(item_id, attempt, AppError("INVALID_IMAGE", "坏图。"))
    day = "2026-12-07"
    interval = service.stats_daily(day)
    start = datetime.fromisoformat(interval["range_start_utc"])
    finish = (start + timedelta(hours=2)).isoformat().replace("+00:00", "Z")
    update_metadata(store, "job_attempts", attempt, finished_at=finish)
    assert service.stats_daily(day)["failed"] == 1
    for number, status, finished in [
        (2, "succeeded", finish),
        (3, "processing", None),
        (4, "interrupted", finish),
    ]:
        data = {
            **metadata(store, "job_attempts", attempt),
            "attempt_id": f"test-{number}",
            "attempt_number": number,
            "status": status,
            "finished_at": finished,
        }
        with store.connect() as connection:
            connection.execute(
                "INSERT INTO job_attempts VALUES (?, ?, ?, ?)",
                (data["attempt_id"], item_id, claim["run_id"], json.dumps(data)),
            )
    today = service.stats_daily(day)
    assert (today["processed"], today["succeeded"], today["failed"]) == (1, 1, 0)
    next_day = "2026-12-08"
    next_start = service.stats_daily(next_day)["range_start_utc"]
    data = {
        **metadata(store, "job_attempts", attempt),
        "attempt_id": "test-next",
        "attempt_number": 5,
        "status": "failed",
        "finished_at": next_start,
    }
    with store.connect() as connection:
        connection.execute(
            "INSERT INTO job_attempts VALUES (?, ?, ?, ?)",
            (data["attempt_id"], item_id, claim["run_id"], json.dumps(data)),
        )
    assert service.stats_daily(day)["succeeded"] == 1
    assert service.stats_daily(next_day)["failed"] == 1
    assert service.stats_daily("2026-12-06")["processed"] == 0
    assert_error("VALIDATION_ERROR", lambda: service.stats_daily("20261207"))
    assert_error("VALIDATION_ERROR", lambda: service.stats_daily("2026-02-30"))


@pytest.mark.parametrize(
    "day,start_offset,end_offset,hours", [("2026-03-08", -5, -4, 23), ("2026-11-01", -4, -5, 25)]
)
def test_daily_converts_each_local_midnight_independently(
    service, monkeypatch, day, start_offset, end_offset, hours
):
    class LocalDateTime(datetime):
        def astimezone(self, tz=None):
            if self.tzinfo is None:
                offset = start_offset if self.date().isoformat() == day else end_offset
                return self.replace(tzinfo=timezone(timedelta(hours=offset))).astimezone(tz or UTC)
            return super().astimezone(tz)

    monkeypatch.setattr(jobs, "datetime", LocalDateTime)
    result = service.stats_daily(day)
    start, end = map(datetime.fromisoformat, (result["range_start_utc"], result["range_end_utc"]))
    assert (end - start).total_seconds() == hours * 3600


def test_job_list_uses_one_read_snapshot_during_worker_updates(
    service, store, plans, folder, monkeypatch
):
    job = submit(service, plans(root=folder))
    claim = service.claim_run()
    service.running(job["job_id"])
    original_job = service.get(job["job_id"])
    writer = JobService(Store(store.settings), lambda: dict(READY))
    original_view = service._job_view

    def concurrent_view(connection, row):
        writer.start_item(job["job_id"], claim["items"][0]["item_id"])
        return original_view(connection, row)

    monkeypatch.setattr(service, "_job_view", concurrent_view)
    page = service.list_jobs()
    assert page["items"][0]["revision"] == original_job["revision"]
    assert page["items"][0]["counts"]["pending"] == 3
    assert page["items"][0]["counts"]["processing"] == 0
    assert writer.get(job["job_id"])["counts"]["processing"] == 1
    assert page["revision"] < writer.queue()["revision"]


def test_corrupt_frozen_structure_is_not_silently_replanned(service, store, plans, folder):
    payload = plans(root=folder)
    with store.connect() as connection:
        row = connection.execute(
            "SELECT result FROM preparations WHERE id = ?", (payload["plan_id"],)
        ).fetchone()
        frozen = json.loads(row["result"])
        frozen["items"][0]["sequence"] = 99
        connection.execute(
            "UPDATE preparations SET result = ? WHERE id = ?",
            (json.dumps(frozen), payload["plan_id"]),
        )
    assert_error("PLAN_STALE", lambda: submit(service, payload))
    assert metadata(store, "preparations", payload["plan_id"])["status"] == "ready"
    assert count(store, "jobs") == count(store, "output_reservations") == 0


def test_attempt_pages_bind_item_and_keep_stable_attempt_order(service, store, plans):
    job = submit(service, plans())
    claim = service.claim_run()
    service.running(job["job_id"])
    item_id = claim["items"][0]["item_id"]
    attempt_id = service.start_item(job["job_id"], item_id)
    service.fail_item(item_id, attempt_id, AppError("INVALID_IMAGE", "坏图。"))
    original = metadata(store, "job_attempts", attempt_id)
    for number in (2, 3):
        attempt = {**original, "attempt_id": f"historic-{number}", "attempt_number": number}
        with store.connect() as connection:
            connection.execute(
                "INSERT INTO job_attempts VALUES (?, ?, ?, ?)",
                (attempt["attempt_id"], item_id, claim["run_id"], json.dumps(attempt)),
            )
    first = service.list_attempts(job["job_id"], item_id, limit=1)
    assert first["total"] == 3
    following = service.list_attempts(job["job_id"], item_id, cursor=first["next_cursor"])
    assert [attempt["attempt_number"] for attempt in following["items"]] == [2, 3]
    assert_error(
        "INVALID_CURSOR", lambda: service.list_runs(job["job_id"], cursor=first["next_cursor"])
    )


def test_media_records_verified_hash_identity_and_enforces_kind(service, store, plans, tmp_path):
    job = submit(service, plans())
    item_id = service.list_items(job["job_id"])["items"][0]["item_id"]
    path = tmp_path / "preview.png"
    path.write_bytes(image_bytes())
    media_id = service.register_media(
        item_id,
        "output_preview",
        path,
        {"sha256": "forged", "identity": {}, "device": -1, "inode": -1, "max_bytes": 1},
    )
    with store.connect() as connection:
        row = connection.execute("SELECT * FROM output_media WHERE id = ?", (media_id,)).fetchone()
        info = json.loads(row["metadata"])
    assert info["sha256"] != "forged" and info["identity"]["inode"]
    assert info["identity"] == {"device": info["device"], "inode": info["inode"]}
    assert info["device"] != -1 and info["inode"] != -1
    assert info["max_bytes"] > len(image_bytes()) and info["bytes"] == len(image_bytes())
    assert_error("VALIDATION_ERROR", lambda: service.register_media(item_id, "arbitrary", path, {}))
    assert_error(
        "RESOURCE_NOT_FOUND", lambda: service.register_media("other", "output_preview", path, {})
    )
