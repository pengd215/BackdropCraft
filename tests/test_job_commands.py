import json
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from pathlib import Path

import pytest
import test_jobs as job_fixtures
import test_worker_api as worker_fixtures
from test_jobs import (
    READY,
    assert_error,
    count,
    image_bytes,
    metadata,
    submit,
    succeed,
    update_metadata,
)
from test_preparation_api import completed, post
from test_worker_api import Session, enqueue, execute

from backdropcraft import jobs, worker
from backdropcraft.errors import AppError
from backdropcraft.jobs import JobService
from backdropcraft.storage import Store, identifier

folder = job_fixtures.folder
plans = job_fixtures.plans
service = job_fixtures.service
store = job_fixtures.store
api = worker_fixtures.api


def cancel(service, job_id, scope=None, revision=None):
    return service.cancel(
        job_id,
        {"expected_revision": revision or service.get(job_id)["revision"]},
        scope or identifier("cancel"),
    )


def retry(service, job_id, kind="failed", ids=None, scope=None, revision=None):
    selection = {"kind": kind}
    if ids is not None:
        selection["item_ids"] = ids
    return service.retry(
        job_id,
        {
            "expected_revision": revision or service.get(job_id)["revision"],
            "selection": selection,
        },
        scope or identifier("retry"),
    )


def fail(service, claim, index=0):
    item_id = claim["items"][index]["item_id"]
    attempt_id = service.start_item(claim["job_id"], item_id)
    service.fail_item(item_id, attempt_id, AppError("INVALID_IMAGE", "测试失败。", 422))
    return item_id, attempt_id


def failed_job(service, plans, root=None):
    job = submit(service, plans(root=root))
    claim = service.claim_run()
    service.running(job["job_id"])
    for index in range(len(claim["items"])):
        fail(service, claim, index)
    service.finish_run(job["job_id"])
    return service.get(job["job_id"]), claim


def test_queued_cancel_replay_releases_and_does_not_make_attempts(service, store, plans, folder):
    job = submit(service, plans(root=folder))
    second = submit(service, plans())
    response = cancel(service, job["job_id"], "cancel-key")
    assert response[0] == 200 and response[1]["status"] == "cancelled"
    assert response[1]["counts"]["cancelled"] == 3
    assert response[1]["current_run"]["started_at"] is None
    assert response[1]["current_run"]["settled_count"] == 0
    assert count(store, "job_attempts") == 0 and count(store, "output_reservations") == 1
    assert service.claim_run()["job_id"] == second["job_id"]
    assert cancel(service, job["job_id"], "cancel-key", job["revision"]) == (200, response[1], True)
    assert cancel(service, job["job_id"])[1]["revision"] == response[1]["revision"]
    assert_error("REVISION_CONFLICT", lambda: cancel(service, job["job_id"], revision=1))
    assert_error("IDEMPOTENCY_KEY_REUSED", lambda: cancel(service, job["job_id"], "cancel-key"))
    assert_error("NOTHING_TO_RETRY", lambda: retry(service, job["job_id"]))
    assert_error("INVALID_JOB_STATE", lambda: retry(service, job["job_id"], "unfinished"))


def test_active_cancel_finishes_current_and_never_claims_next(service, store, plans, folder):
    job = submit(service, plans(root=folder))
    claim = service.claim_run()
    service.running(job["job_id"])
    item_id = claim["items"][0]["item_id"]
    attempt = service.start_item(job["job_id"], item_id)
    response = cancel(service, job["job_id"])
    assert response[0] == 202 and response[1]["status"] == "cancelling"
    assert cancel(service, job["job_id"])[1]["revision"] == response[1]["revision"]
    service.finish_run(job["job_id"])
    assert service.get(job["job_id"])["status"] == "cancelling"
    assert service.start_item(job["job_id"], claim["items"][1]["item_id"]) is None
    service.fail_item(item_id, attempt, AppError("INVALID_IMAGE", "图片失败。"))
    service.finish_run(job["job_id"])
    result = service.get(job["job_id"])
    assert result["status"] == "cancelled" and result["counts"]["failed"] == 1
    assert result["counts"]["cancelled"] == 2 and result["can_retry"]
    assert not result["can_recover"] and count(store, "job_attempts") == 1
    assert service.stats_daily()["failed"] == 1
    retry(service, job["job_id"])
    new = service.claim_run()
    service.running(job["job_id"])
    succeed(service, new)
    service.finish_run(job["job_id"])
    result = service.get(job["job_id"])
    assert result["status"] == "cancelled" and result["current_run"]["status"] == "completed"
    assert result["counts"]["cancelled"] == 2


@pytest.mark.parametrize("at", ["prepare", "cutout"])
def test_worker_cancel_safe_points_and_real_current_output(api, tmp_path, at):
    from test_preparation_api import folder as api_folder

    app, client = api
    root = api_folder(tmp_path)
    scan = completed(app, client, post(client, "scans", {"input_root": str(root)}))
    job = enqueue(app, client, tmp_path, {"kind": "folder", "scan_id": scan["scan_id"]})

    class Cancels(Session):
        def prepare(self):
            if at == "prepare":
                cancel(app.state.jobs, job["job_id"])

        def cutout(self, image):
            assert at == "cutout"
            cancel(app.state.jobs, job["job_id"])
            return super().cutout(image)

    result = execute(app, Cancels())
    assert result["status"] == "cancelled"
    succeeded = 0 if at == "prepare" else 1
    assert result["counts"]["succeeded"] == succeeded
    assert result["counts"]["cancelled"] == 5 - succeeded
    assert count(app.state.store, "job_attempts") == succeeded
    assert app.state.jobs.stats_daily()["succeeded"] == succeeded


@pytest.mark.parametrize("failure", [False, True])
def test_stop_during_model_prepare_takes_recovery_priority(api, tmp_path, failure):
    app, client = api
    job = enqueue(app, client, tmp_path)
    stop = threading.Event()

    class Stops(Session):
        def prepare(self):
            cancel(app.state.jobs, job["job_id"])
            stop.set()
            if failure:
                raise AppError("MODEL_LOAD_FAILED", "模型加载失败。", 503)

    worker.run_claimed(app.state.jobs, Stops(), app.state.jobs.claim_run(), stop)
    result = app.state.jobs.get(job["job_id"])
    assert result["status"] == "interrupted" and result["counts"]["pending"] == 1
    assert result["can_recover"] and not result["can_retry"]
    assert app.state.jobs.queue()["dispatch_state"] == "recovery_required"


def test_cancel_and_final_finish_race_does_not_rewrite_terminal(service, store, plans):
    job = submit(service, plans())
    claim = service.claim_run()
    service.running(job["job_id"])
    succeed(service, claim)
    before = service.get(job["job_id"])
    other = JobService(Store(store.settings), lambda: dict(READY))
    barrier = threading.Barrier(2)

    def cancelling():
        barrier.wait()
        try:
            return cancel(other, job["job_id"], revision=before["revision"])
        except AppError as error:
            return error.code

    def finishing():
        barrier.wait()
        service.finish_run(job["job_id"])

    with ThreadPoolExecutor(2) as pool:
        future = pool.submit(cancelling)
        pool.submit(finishing).result()
        accepted = future.result()
    result = service.get(job["job_id"])
    assert result["counts"]["succeeded"] == 1
    assert result["status"] in {"completed", "cancelled"}
    if result["status"] == "completed":
        assert accepted == "REVISION_CONFLICT"
        assert_error("JOB_NOT_CANCELLABLE", lambda: cancel(service, job["job_id"]))
    else:
        assert accepted[0] == 202
    service.finish_run(job["job_id"], AppError("WORKER_INTERRUPTED", "过期回调。"))
    assert service.get(job["job_id"]) == result


def test_subset_retry_fifo_frozen_history_last_result_and_totals(service, store, plans, folder):
    job, claim = failed_job(service, plans, folder)
    before_items = service.list_items(job["job_id"])["items"]
    history = service.list_runs(job["job_id"])["items"]
    second = submit(service, plans())
    selected = claim["items"][1]["item_id"]
    response = retry(service, job["job_id"], "items", [selected])
    assert response[0] == 202 and response[1]["current_run"]["kind"] == "retry"
    assert response[1]["current_run"]["target_count"] == 1
    assert response[1]["current_run"]["settled_count"] == 0
    assert response[1]["current_run"]["queue_position"] == 2
    assert not response[1]["can_retry"] and not response[1]["can_recover"]
    assert service.list_runs(job["job_id"])["items"][0] == history[0]
    item = service.get_item(job["job_id"], selected)
    assert item["status"] == "pending" and item["last_finished_result"] == "failed"
    assert item["attempt_count"] == 1 and item["error"] == before_items[1]["error"]
    assert item["elapsed_ms"] == before_items[1]["elapsed_ms"]
    assert service.claim_run()["job_id"] == second["job_id"]
    service.finish_run(second["job_id"], AppError("MODEL_LOAD_FAILED", "测试。"))
    claim_retry = service.claim_run()
    assert [item["item_id"] for item in claim_retry["items"]] == [selected]
    assert claim_retry["context"] == claim["context"]
    assert claim_retry["items"][0]["frozen"] == claim["items"][1]["frozen"]
    service.running(job["job_id"])
    succeed(service, claim_retry)
    service.finish_run(job["job_id"])
    result = service.get(job["job_id"])
    assert result["status"] == "partial_failed" and result["current_run"]["status"] == "completed"
    assert result["counts"]["total"] == 3 and result["counts"]["failed"] == 2
    assert service.list_runs(job["job_id"])["items"][0] == history[0]
    assert [item["item_id"] for item in service.list_items(job["job_id"])["items"]] == [
        item["item_id"] for item in before_items
    ]
    assert count(store, "job_items") == 4


@pytest.mark.parametrize("cancel_subset", [False, True])
@pytest.mark.parametrize("interruption", [False, True])
def test_subset_preserves_unselected_unfinished_reasons_and_job_error(
    service, store, plans, folder, cancel_subset, interruption
):
    job = submit(service, plans(root=folder))
    claim = service.claim_run()
    service.running(job["job_id"])
    failed, _ = fail(service, claim)
    if interruption:
        service.start_item(job["job_id"], claim["items"][1]["item_id"])
        service.recover()
        queue = service.queue()
        service.confirm_recovery(
            {
                "expected_revision": queue["revision"],
                "recovery_generation": queue["recovery_generation"],
            },
            "confirm",
        )
    else:
        service.finish_run(job["job_id"], AppError("DISK_FULL", "磁盘满。", 503))
    previous = service.get(job["job_id"])
    old_history = service.list_runs(job["job_id"])["items"]
    untouched = [metadata(store, "job_items", item["item_id"]) for item in claim["items"][1:]]
    retry(service, job["job_id"], "items", [failed])
    if cancel_subset:
        cancel(service, job["job_id"])
    else:
        new = service.claim_run()
        service.running(job["job_id"])
        succeed(service, new)
        service.finish_run(job["job_id"])
    result = service.get(job["job_id"])
    assert result["status"] == ("interrupted" if interruption else "failed")
    assert result["current_run"]["status"] == ("cancelled" if cancel_subset else "completed")
    assert result["error"] == previous["error"]
    assert result["can_recover"] and result["recoverable_unfinished_count"] == 2
    assert not result["can_retry"]
    assert untouched == [
        metadata(store, "job_items", item["item_id"]) for item in claim["items"][1:]
    ]
    assert service.list_runs(job["job_id"])["items"][0] == old_history[0]
    accepted = retry(service, job["job_id"], "unfinished")[1]
    assert accepted["current_run"]["kind"] == "recovery"
    assert accepted["current_run"]["target_count"] == 2


def test_retry_validation_no_work_revision_ownership_and_selection(service, store, plans, folder):
    job, claim = failed_job(service, plans, folder)
    item_id = claim["items"][0]["item_id"]
    other = submit(service, plans())
    foreign = service.list_items(other["job_id"])["items"][0]["item_id"]
    assert_error("REVISION_CONFLICT", lambda: retry(service, job["job_id"], revision=1))
    assert_error("VALIDATION_ERROR", lambda: retry(service, job["job_id"], "items", []))
    assert_error("VALIDATION_ERROR", lambda: retry(service, job["job_id"], "items", [item_id] * 2))
    for ids in ([foreign], [item_id, "missing"]):
        assert_error(
            "RESOURCE_NOT_FOUND", lambda ids=ids: retry(service, job["job_id"], "items", ids)
        )
    assert_error("INVALID_JOB_STATE", lambda: retry(service, other["job_id"]))
    successful_claim = service.claim_run()
    service.running(other["job_id"])
    # A real successful item cannot be selected by either retry mode.
    owned, _ = succeed(service, successful_claim)
    service.finish_run(other["job_id"])
    assert_error("INVALID_JOB_STATE", lambda: retry(service, other["job_id"], "items", [owned]))
    assert_error("NOTHING_TO_RETRY", lambda: retry(service, other["job_id"]))
    assert count(store, "job_runs") == 2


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
def test_retry_revalidates_runtime_but_flags_remain_visible(service, store, plans, change, code):
    job, _ = failed_job(service, plans)
    other = JobService(store, lambda: {**READY, **change})
    assert other.get(job["job_id"])["can_retry"] and other.get(job["job_id"])["can_recover"]
    assert_error(code, lambda: retry(other, job["job_id"]))
    assert count(store, "job_runs") == 1


@pytest.mark.parametrize("field", ["layout_profile", "ratio", "frozen"])
def test_retry_rejects_changed_frozen_configuration(service, store, plans, field):
    job, claim = failed_job(service, plans)
    with store.connect() as connection:
        if field == "frozen":
            value = {**claim["items"][0]["frozen"], "output_width": 500}
            connection.execute("UPDATE job_items SET frozen = ?", (json.dumps(value),))
        else:
            value = claim["context"]
            value["snapshot"][field] = {} if field == "layout_profile" else "4:3"
            connection.execute("UPDATE jobs SET context = ?", (json.dumps(value),))
    assert_error("PLAN_STALE", lambda: retry(service, job["job_id"]))


def test_legacy_stacked_output_name_stays_retryable(service, store, plans):
    job, claim = failed_job(service, plans)
    legacy = {**claim["items"][0]["frozen"], "output_relative_path": "product.png.png"}
    with store.connect() as connection:
        connection.execute(
            "UPDATE job_items SET frozen = ? WHERE id = ?",
            (json.dumps(legacy), claim["items"][0]["item_id"]),
        )
        plan_id = json.loads(
            connection.execute(
                "SELECT metadata FROM jobs WHERE id = ?", (job["job_id"],)
            ).fetchone()[0]
        )["plan_id"]
        result = json.loads(
            connection.execute(
                "SELECT result FROM preparations WHERE id = ?", (plan_id,)
            ).fetchone()[0]
        )
        result["items"][0]["output_relative_path"] = "product.png.png"
        connection.execute(
            "UPDATE preparations SET result = ? WHERE id = ?", (json.dumps(result), plan_id)
        )
    assert retry(service, job["job_id"])[1]["status"] == "queued"


def test_ready_plan_with_a_legacy_stacked_name_requires_recheck(service, store, plans):
    payload = plans()
    with store.connect() as connection:
        result = json.loads(
            connection.execute(
                "SELECT result FROM preparations WHERE id = ?", (payload["plan_id"],)
            ).fetchone()[0]
        )
        assert result["items"][0]["output_relative_path"] == "product.png"
        result["items"][0]["output_relative_path"] = "product.png.png"
        connection.execute(
            "UPDATE preparations SET result = ? WHERE id = ?",
            (json.dumps(result), payload["plan_id"]),
        )
    assert "命名规则" in assert_error("PLAN_STALE", lambda: submit(service, payload)).message


@pytest.mark.parametrize("conflict", ["existing", "reserved", "intent", "receipt"])
def test_retry_output_evidence_is_never_overwritten(service, store, plans, tmp_path, conflict):
    output = tmp_path / "out"
    job = submit(service, plans(output=output))
    claim = service.claim_run()
    service.running(job["job_id"])
    item_id, _ = fail(service, claim)
    service.finish_run(job["job_id"])
    target = output / "product.png"
    if conflict == "existing":
        target.write_bytes(b"untouched")
    elif conflict == "reserved":
        submit(service, plans(output=output))
    else:
        with store.connect() as connection:
            connection.execute(
                f"UPDATE job_items SET {conflict} = ? WHERE id = ?", ('{"evidence":true}', item_id)
            )
    assert_error(
        "OUTPUT_RECONCILIATION_REQUIRED"
        if conflict in {"intent", "receipt"}
        else "OUTPUT_CONFLICT",
        lambda: retry(service, job["job_id"]),
    )
    if conflict == "existing":
        assert target.read_bytes() == b"untouched"
    elif conflict in {"intent", "receipt"}:
        with store.connect() as connection:
            assert json.loads(
                connection.execute(
                    f"SELECT {conflict} FROM job_items WHERE id = ?", (item_id,)
                ).fetchone()[0]
            ) == {"evidence": True}


def test_retry_slow_review_does_not_hold_writer_and_write_phase_rechecks(
    service, plans, monkeypatch
):
    job, _ = failed_job(service, plans)
    original = jobs._writable_directory
    calls = []

    def changed(directory):
        with service.store.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            connection.execute(
                "UPDATE application_metadata SET value = value WHERE key = 'queue_state'"
            )
        calls.append(True)
        result = original(directory)
        (directory / "product.png").write_bytes(b"racing output")
        return result

    monkeypatch.setattr(jobs, "_writable_directory", changed)
    assert_error("OUTPUT_CONFLICT", lambda: retry(service, job["job_id"]))
    assert calls and count(service.store, "job_runs") == 1


def test_retry_multithread_idempotency_and_original_response(service, store, plans):
    job, _ = failed_job(service, plans)
    other = JobService(Store(store.settings), lambda: dict(READY))
    payload = {"expected_revision": job["revision"], "selection": {"kind": "failed"}}
    with ThreadPoolExecutor(2) as pool:
        responses = list(
            pool.map(lambda svc: svc.retry(job["job_id"], payload, "same"), (service, other))
        )
    assert sorted(response[2] for response in responses) == [False, True]
    assert responses[0][1] == responses[1][1]
    assert count(store, "job_runs") == 2
    claim = service.claim_run()
    service.running(job["job_id"])
    succeed(service, claim)
    service.finish_run(job["job_id"])
    assert other.retry(job["job_id"], payload, "same") == (202, responses[0][1], True)
    assert_error("IDEMPOTENCY_KEY_REUSED", lambda: retry(service, job["job_id"], scope="same"))


@pytest.mark.parametrize("cross_day", [False, True])
def test_real_retry_attempts_daily_latest_result(service, store, plans, cross_day):
    job, claim = failed_job(service, plans)
    item_id = claim["items"][0]["item_id"]
    first = service.list_attempts(job["job_id"], item_id)["items"][0]
    day = "2026-12-07"
    start = datetime.fromisoformat(service.stats_daily(day)["range_start_utc"])
    finished = (start + timedelta(hours=2)).isoformat()
    update_metadata(store, "job_attempts", first["attempt_id"], finished_at=finished)
    retry(service, job["job_id"])
    new = service.claim_run()
    service.running(job["job_id"])
    assert service.stats_daily(day)["failed"] == 1
    finished_retry = (start + timedelta(days=int(cross_day), hours=3)).isoformat()
    succeed(service, new, committed_at=finished_retry)
    service.finish_run(job["job_id"])
    stats = service.stats_daily(day)
    assert stats["processed"] == 1
    assert stats["failed"] == int(cross_day) and stats["succeeded"] == int(not cross_day)
    if cross_day:
        assert service.stats_daily("2026-12-08")["succeeded"] == 1
    assert service.get_item(job["job_id"], item_id)["attempt_count"] == 2
    assert service.list_attempts(job["job_id"], item_id)["items"][0]["finished_at"] == finished


@pytest.mark.parametrize("command", ["cancel", "retry"])
@pytest.mark.parametrize("revision", [0, -1, True, "1", 1.5, None])
def test_command_api_strict_revision(api, command, revision):
    _, client = api
    payload = {"expected_revision": revision}
    if command == "retry":
        payload["selection"] = {"kind": "failed"}
    response = post(client, "jobs/missing/" + command, payload)
    assert response.status_code == 422 and response.json()["error"]["code"] == "INVALID_REQUEST"


@pytest.mark.parametrize(
    "selection",
    [
        {},
        {"kind": "other"},
        {"kind": "failed", "item_ids": []},
        {"kind": "unfinished", "extra": True},
        {"kind": "items", "item_ids": []},
        {"kind": "items", "item_ids": ["a", "a"]},
        {"kind": "items", "item_ids": [1]},
    ],
)
def test_command_api_strict_selection(api, selection):
    _, client = api
    response = post(client, "jobs/missing/retry", {"expected_revision": 1, "selection": selection})
    assert response.status_code == 422


def test_command_api_replay_headers_notify_and_unknown_fields(api, tmp_path, monkeypatch):
    app, client = api
    job = enqueue(app, client, tmp_path)
    path = f"jobs/{job['job_id']}/cancel"
    payload = {"expected_revision": job["revision"]}
    notified = []
    monkeypatch.setattr(app.state.runtime, "notify", lambda: notified.append(True))
    assert post(client, path, {**payload, "selection": {"kind": "failed"}}).status_code == 422
    key = str(uuid.uuid4())
    first = post(client, path, payload, key)
    assert first.status_code == 200
    replay = post(client, path, payload, key)
    assert replay.json() == first.json() and replay.headers["Idempotency-Replayed"] == "true"
    assert replay.headers["Cache-Control"] == "no-store" and replay.headers["X-Request-ID"]
    assert len(notified) == 2
    assert post(client, "jobs/missing/cancel", {"expected_revision": 1}).status_code == 404
    assert (
        post(
            client, "jobs/missing/retry", {"expected_revision": 1, "selection": {"kind": "failed"}}
        ).status_code
        == 404
    )


def test_retry_api_changed_source_fails_without_replacing_frozen_input(api, tmp_path):
    from test_preparation_api import folder as api_folder

    app, client = api
    root = api_folder(tmp_path)
    scan = completed(app, client, post(client, "scans", {"input_root": str(root)}))
    job = enqueue(app, client, tmp_path, {"kind": "folder", "scan_id": scan["scan_id"]})
    (root / "1.png").write_bytes(image_bytes("red"))
    initial = execute(app)
    assert initial["counts"]["failed"] == 1
    failed_item = app.state.jobs.list_items(job["job_id"], status=["failed"])["items"][0]
    payload = {"expected_revision": initial["revision"], "selection": {"kind": "failed"}}
    key = str(uuid.uuid4())
    response = post(client, f"jobs/{job['job_id']}/retry", payload, key)
    assert response.status_code == 202
    result = execute(app)
    assert result["counts"]["failed"] == 1 and result["counts"]["succeeded"] == 4
    item = app.state.jobs.get_item(job["job_id"], failed_item["item_id"])
    assert item["attempt_count"] == 2 and item["error"]["code"] == "INPUT_CHANGED"
    replay = post(client, f"jobs/{job['job_id']}/retry", payload, key)
    assert replay.json() == response.json() and replay.headers["Idempotency-Replayed"] == "true"
    assert not (Path(result["output_root"]) / "1.png").exists()


def test_cancel_multithread_idempotency(service, store, plans):
    job = submit(service, plans())
    other = JobService(Store(store.settings), lambda: dict(READY))
    payload = {"expected_revision": job["revision"]}
    with ThreadPoolExecutor(2) as pool:
        responses = list(
            pool.map(lambda svc: svc.cancel(job["job_id"], payload, "cancel"), (service, other))
        )
    assert sorted(response[2] for response in responses) == [False, True]
    assert responses[0][1] == responses[1][1]
    assert responses[0][1]["revision"] == 2
    assert count(store, "job_attempts") == count(store, "output_reservations") == 0


@pytest.mark.parametrize("change", ["revision", "selection", "reservation"])
def test_retry_write_phase_rechecks_after_slow_review(service, store, plans, monkeypatch, change):
    job, claim = failed_job(service, plans)
    original = jobs._writable_directory
    other = submit(service, plans())
    foreign = service.list_items(other["job_id"])["items"][0]["item_id"]
    target = Path(job["output_root"]) / claim["items"][0]["frozen"]["output_relative_path"]

    def changed(directory):
        if change == "revision":
            update_metadata(store, "jobs", job["job_id"], revision=job["revision"] + 1)
        elif change == "selection":
            update_metadata(store, "job_items", claim["items"][0]["item_id"], status="cancelled")
        else:
            with store.connect() as connection:
                connection.execute(
                    "UPDATE output_reservations SET path_key = ? WHERE item_id = ?",
                    (jobs._path_key(target), foreign),
                )
        return original(directory)

    monkeypatch.setattr(jobs, "_writable_directory", changed)
    assert_error(
        {
            "revision": "REVISION_CONFLICT",
            "selection": "NOTHING_TO_RETRY",
            "reservation": "OUTPUT_CONFLICT",
        }[change],
        lambda: retry(service, job["job_id"]),
    )
    assert count(store, "job_runs") == 2


def test_retry_legacy_terminal_counts_freeze_before_reset(service, store, plans):
    job, _ = failed_job(service, plans)
    old_run = job["current_run"]["run_id"]
    update_metadata(store, "job_runs", old_run, settled_count=0, _settled_frozen=False)
    assert service.list_runs(job["job_id"])["items"][0]["settled_count"] == 1
    retry(service, job["job_id"])
    assert service.list_runs(job["job_id"])["items"][0]["settled_count"] == 1
    assert service.get(job["job_id"])["current_run"]["settled_count"] == 0


def test_recovery_retry_obeys_existing_gate_without_failed_items(service, plans, folder):
    job = submit(service, plans(root=folder))
    service.claim_run()
    service.recover()
    before = service.get(job["job_id"])
    assert before["can_recover"] and not before["can_retry"]
    gate = service.queue()
    accepted = retry(service, job["job_id"], "unfinished")[1]
    assert accepted["current_run"]["target_count"] == 3
    assert service.queue()["recovery_generation"] == gate["recovery_generation"]
    assert service.claim_run() is None
    queue = service.queue()
    service.confirm_recovery(
        {
            "expected_revision": queue["revision"],
            "recovery_generation": queue["recovery_generation"],
        },
        "confirm",
    )
    claim = service.claim_run()
    assert claim["job_id"] == job["job_id"]
    service.running(job["job_id"])
    for index in range(len(claim["items"])):
        succeed(service, claim, index)
    service.finish_run(job["job_id"])
    assert service.get(job["job_id"])["status"] == "completed"
    assert service.get(job["job_id"])["error"] is None


def test_retry_keeps_asset_digest_and_rejects_changed_asset_at_execution(api, tmp_path):
    from test_api import post_file
    from test_preparation_api import plan_payload

    app, client = api
    upload = post_file(client).json()
    logo = post_file(client, "assets", role="logo").json()
    payload = plan_payload(tmp_path, {"kind": "single", "upload_id": upload["upload_id"]})
    payload["globals"]["logo"] = {"asset_id": logo["asset_id"]}
    plan = completed(app, client, post(client, "plans", payload))
    issues = client.get(f"/api/v1/plans/{plan['plan_id']}/issues").json()["items"]
    response = post(
        client,
        "jobs",
        {
            "plan_id": plan["plan_id"],
            "expected_plan_revision": plan["revision"],
            "acknowledge_warning_ids": [
                item["issue_id"] for item in issues if item["severity"] == "warning"
            ],
        },
    )
    assert response.status_code == 201
    job = response.json()
    claim = app.state.jobs.claim_run()
    app.state.jobs.running(job["job_id"])
    fail(app.state.jobs, claim)
    app.state.jobs.finish_run(job["job_id"])
    with app.state.store.connect() as connection:
        name = connection.execute(
            "SELECT original_path FROM resources WHERE id = ?", (logo["asset_id"],)
        ).fetchone()[0]
    (app.state.store.blobs / name).write_bytes(image_bytes("black"))
    retry(app.state.jobs, job["job_id"])
    result = execute(app)
    item = app.state.jobs.list_items(job["job_id"])["items"][0]
    assert item["error"]["code"] == "RESOURCE_UNAVAILABLE"
    assert item["attempt_count"] == 2 and item["last_finished_result"] == "failed"
    assert result["snapshot"] == job["snapshot"]
    assert not list(Path(result["output_root"]).glob("*.png"))


def test_stop_during_system_failure_still_closes_gate(api, tmp_path):
    app, client = api
    job = enqueue(app, client, tmp_path)
    stop = threading.Event()

    class StopsWithFailure(Session):
        def cutout(self, image):
            stop.set()
            raise AppError("DISK_FULL", "磁盘满。", 503)

    worker.run_claimed(app.state.jobs, StopsWithFailure(), app.state.jobs.claim_run(), stop)
    result = app.state.jobs.get(job["job_id"])
    assert result["status"] == "interrupted" and result["counts"]["failed"] == 1
    assert app.state.jobs.queue()["dispatch_state"] == "recovery_required"


def test_retry_refuses_orphan_processing_before_creating_a_new_run(service, store, plans, folder):
    job, claim = failed_job(service, plans, folder)
    update_metadata(store, "job_items", claim["items"][0]["item_id"], status="processing")
    assert_error("OUTPUT_RECONCILIATION_REQUIRED", lambda: retry(service, job["job_id"]))
    assert count(store, "job_runs") == 1
