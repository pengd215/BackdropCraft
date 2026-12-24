import uuid

import pytest
import test_jobs as job_fixtures
import test_worker_api as worker_fixtures
from test_jobs import assert_error, count, submit, succeed
from test_preparation_api import completed, post
from test_preparation_api import folder as sample_folder
from test_worker_api import Session, enqueue, execute

from backdropcraft import jobs
from backdropcraft.errors import AppError
from backdropcraft.jobs import JobService
from backdropcraft.storage import Store

api = worker_fixtures.api
folder = job_fixtures.folder
plans = job_fixtures.plans
service = job_fixtures.service
store = job_fixtures.store

DEFAULTS = {"language": "zh-CN", "single_priority": True}
FIFO = {"language": "en", "single_priority": False}


def test_preferences_api_is_strict_persistent_and_replay_safe(api):
    app, client = api
    endpoint = "/api/v1/preferences"
    assert client.get(endpoint).json() == DEFAULTS
    assert client.post(endpoint, json=FIFO).status_code == 422
    for invalid in (
        {"language": "fr"},
        {**FIFO, "language": "zh"},
        {**FIFO, "single_priority": 1},
        {**FIFO, "single_priority": "false"},
        {**FIFO, "other": "foo"},
    ):
        assert post(client, "preferences", invalid).status_code == 422
    key = str(uuid.uuid4())
    assert post(client, "preferences", FIFO, key).json() == FIFO
    assert JobService(Store(app.state.store.settings)).preferences() == FIFO
    assert post(client, "preferences", DEFAULTS, key).status_code == 409
    assert post(client, "preferences", DEFAULTS).json() == DEFAULTS
    replay = post(client, "preferences", FIFO, key)
    assert replay.json() == FIFO and replay.headers["Idempotency-Replayed"] == "true"
    assert client.get(endpoint).json() == DEFAULTS
    client.cookies.clear()
    assert client.get(endpoint).status_code == 401


def test_dispatch_positions_follow_preferences_and_preserve_order_within_type(
    service, plans, folder
):
    order = [
        submit(service, plans(root=folder))["job_id"],
        submit(service, plans())["job_id"],
        submit(service, plans(root=folder))["job_id"],
        submit(service, plans())["job_id"],
    ]

    def positions():
        return [service.get(job_id)["current_run"]["queue_position"] for job_id in order]

    assert positions() == [3, 1, 4, 2]
    service.save_preferences(FIFO, "fifo")
    assert positions() == [1, 2, 3, 4]
    service.save_preferences(DEFAULTS, "restore")
    for index in (1, 3, 0, 2):
        assert positions()[index] == 1
        claim = service.claim_run()
        assert claim["job_id"] == order[index]
        assert service.claim_run() is None
        service.running(claim["job_id"])
        for item_index in range(len(claim["items"])):
            succeed(service, claim, item_index)
        service.finish_run(claim["job_id"])
    assert service.claim_run() is None


@pytest.mark.parametrize("priority", [True, False])
def test_enqueue_during_cutout_yields_only_after_save_and_resumes_once(
    api, tmp_path, monkeypatch, priority
):
    app, client = api
    root = sample_folder(tmp_path)
    scan = completed(app, client, post(client, "scans", {"input_root": str(root)}))
    batch = enqueue(app, client, tmp_path, {"kind": "folder", "scan_id": scan["scan_id"]})
    if not priority:
        assert post(client, "preferences", FIFO).json() == FIFO
    now = 1_000_000_000
    monkeypatch.setattr(jobs, "_clock", lambda: now)
    service = app.state.jobs

    class SubmitWhileBusy(Session):
        single = None

        def cutout(self, image):
            nonlocal now
            if self.single is None:
                self.single = enqueue(app, client, tmp_path / "urgent")
                assert service.queue()["active_job_id"] == batch["job_id"]
                assert service.claim_run() is None
                now += 20_000_000
            return super().cutout(image)

    session = SubmitWhileBusy()
    after = execute(app, session)
    assert after["counts"]["succeeded"] == (1 if priority else 5)
    assert after["status"] == ("queued" if priority else "completed")
    assert (tmp_path / "成品" / "1.png").is_file()
    if priority:
        assert after["current_run"]["queue_position"] == 2
        assert after["current_run"]["settled_count"] == 1
        assert after["current_run"]["active_elapsed_ms"] == 20
        assert count(app.state.store, "output_reservations") == 6
    single = execute(app)
    assert single["job_id"] == session.single["job_id"] and single["status"] == "completed"
    now += 7_000_000_000
    final = execute(app) if priority else after
    assert final["status"] == "completed" and final["counts"]["succeeded"] == 5
    assert final["current_run"]["started_at"] == after["current_run"]["started_at"]
    assert final["current_run"]["active_elapsed_ms"] == 20
    assert final["current_run"]["run_id"] == batch["current_run"]["run_id"]
    assert all(item["attempt_count"] == 1 for item in service.list_items(batch["job_id"])["items"])
    assert service.claim_run() is None


def yield_first_batch(service, plans, folder):
    batch = submit(service, plans(root=folder))
    claim = service.claim_run()
    service.running(batch["job_id"])
    succeed(service, claim)
    single = submit(service, plans())
    assert service.start_item(batch["job_id"], claim["items"][1]["item_id"]) is None
    assert service.get(batch["job_id"])["status"] == "queued"
    return claim, single


def test_cancel_yielded_batch_preserves_results_and_leaves_single_queued(service, plans, folder):
    claim, single = yield_first_batch(service, plans, folder)
    batch = service.get(claim["job_id"])
    result = service.cancel(batch["job_id"], {"expected_revision": batch["revision"]}, "cancel")[1]
    assert result["status"] == "cancelled"
    assert result["counts"]["succeeded"] == 1 and result["counts"]["cancelled"] == 2
    assert service.claim_run()["job_id"] == single["job_id"]


def test_local_failure_before_yield_and_failed_single_do_not_block_batch(api, tmp_path):
    app, client = api
    scan = completed(
        app, client, post(client, "scans", {"input_root": str(sample_folder(tmp_path))})
    )
    batch = enqueue(app, client, tmp_path, {"kind": "folder", "scan_id": scan["scan_id"]})

    class BrokenImage(Session):
        def cutout(self, image):
            raise AppError("INVALID_IMAGE", "测试图片损坏")

    class SubmitThenFail(BrokenImage):
        def cutout(self, image):
            self.single = enqueue(app, client, tmp_path / "urgent")
            return super().cutout(image)

    interrupted = SubmitThenFail()
    waiting = execute(app, interrupted)
    assert waiting["status"] == "queued" and waiting["counts"]["failed"] == 1
    failed_single = execute(app, BrokenImage())
    assert failed_single["job_id"] == interrupted.single["job_id"]
    assert failed_single["status"] == "failed"
    final = execute(app)
    assert final["job_id"] == batch["job_id"]
    assert final["status"] == "partial_failed" and final["counts"]["succeeded"] == 4
    assert final["counts"]["failed"] == 1 and final["current_run"]["settled_count"] == 5


def test_product_groups_keep_numbers_and_skipped_outputs_during_priority_job(api, tmp_path):
    from test_products import add, plan_batch, scan_batch
    from test_products import submit as submit_batch

    app, client = api
    root = tmp_path / "产品"
    add(root, "鞋子/1.jpg")
    add(root, "箱包/8.jpg")
    add(root, "箱包/9.jpg")
    scan, _ = scan_batch(api, root, start_number=101)
    submit_batch(api, plan_batch(api, root, scan, ["鞋子"]))
    assert execute(app)["counts"]["succeeded"] == 1
    first = root / "鞋子/产品成图/102-01.png"
    identity = first.stat()
    scan, _ = scan_batch(api, root)
    batch = submit_batch(api, plan_batch(api, root, scan), "skip")

    class InsertSingle(Session):
        def cutout(self, image):
            self.single = enqueue(app, client, tmp_path / "急单")
            return super().cutout(image)

    session = InsertSingle()
    waiting = execute(app, session)
    assert waiting["status"] == "queued"
    assert waiting["counts"]["succeeded"] == waiting["counts"]["skipped"] == 1
    assert [group["settled"] for group in waiting["product_groups"]] == [1, 1]
    assert execute(app)["job_id"] == session.single["job_id"]
    result = execute(app)
    assert result["job_id"] == batch["job_id"]
    assert result["counts"]["succeeded"] == 2 and result["counts"]["skipped"] == 1
    assert [group["settled"] for group in result["product_groups"]] == [2, 1]
    assert (
        first.stat().st_ino == identity.st_ino and first.stat().st_mtime_ns == identity.st_mtime_ns
    )
    assert sorted(path.name for path in (root / "箱包/产品成图").glob("*.png")) == [
        "101-01.png",
        "101-02.png",
    ]


def test_restart_requires_confirmation_and_reclaims_only_pending_items(
    service, plans, folder, store
):
    claim, single = yield_first_batch(service, plans, folder)
    restarted = JobService(Store(store.settings))
    restarted.recover()
    queue = restarted.queue()
    assert queue["queued_count"] == 2 and not queue["interrupted_job_ids"]
    assert restarted.claim_run() is None
    payload = {
        "expected_revision": queue["revision"],
        "recovery_generation": queue["recovery_generation"],
    }
    restarted.save_preferences(FIFO, "change-priority")
    assert_error("REVISION_CONFLICT", lambda: restarted.confirm_recovery(payload, "old"))
    payload["expected_revision"] = restarted.queue()["revision"]
    restarted.confirm_recovery(payload, "new")
    resumed = restarted.claim_run()
    assert resumed["run_id"] == claim["run_id"]
    assert resumed["items"] == claim["items"][1:]
    assert restarted.get(single["job_id"])["current_run"]["queue_position"] == 1
