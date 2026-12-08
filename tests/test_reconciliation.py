import json
import multiprocessing
import os
import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import uuid4

import pytest
from PIL import Image
from test_jobs import READY, metadata, submit, update_metadata

from backdropcraft import outputs, reconciliation
from backdropcraft.config import Settings
from backdropcraft.errors import AppError
from backdropcraft.jobs import JobService
from backdropcraft.reconciliation import cleanup_recorded_temps, reconcile, record_publication
from backdropcraft.storage import Store

pytest_plugins = ["test_jobs"]


class Crash(BaseException):
    pass


def prepare_retry(service, job_id, ids):
    with service._transaction(True) as connection:
        rows = [service._owned_item(connection, job_id, item_id) for item_id in ids]
        reconciliation.prepare_retry(service, connection, job_id, rows, archive=True)
    cleanup_recorded_temps(service, job_id)


def publication(service, claimed, *, persist=True, commit_time=None):
    selected = claimed["items"][0]
    item_id = selected["item_id"]
    attempt_id = service.start_item(claimed["job_id"], item_id)
    if commit_time:
        update_metadata(
            service.store,
            "job_attempts",
            attempt_id,
            started_at=(commit_time - timedelta(seconds=1)).isoformat(),
        )
    target = (
        Path(claimed["context"]["request"]["output_root"])
        / selected["frozen"]["output_relative_path"]
    )
    input_info = {"width": 8, "height": 6, "thumbnail_media_id": None}
    output_info = {
        "width": 8,
        "height": 6,
        "format": "png",
        "relative_path": target.name,
        "thumbnail_media_id": None,
        "preview_media_id": None,
    }

    def committed(receipt):
        if commit_time:
            receipt["committed_at"] = commit_time.isoformat()
        if persist:
            record_publication(service, item_id, attempt_id, receipt, input_info, output_info)
        raise Crash()

    with Image.new("RGBA", (8, 6), "white") as image, pytest.raises(Crash):
        outputs.write_png_no_replace(
            image,
            target,
            operation_id=uuid4().hex,
            record_intent=lambda intent: service.record_intent(item_id, intent),
            record_committed=committed,
        )
    return item_id, attempt_id, target


def started(service, plans):
    job = submit(service, plans())
    claimed = service.claim_run()
    service.running(job["job_id"])
    return job, claimed


def test_durable_receipt_repairs_without_new_attempt(service, plans):
    job, claimed = started(service, plans)
    item_id, attempt_id, target = publication(service, claimed)
    with service.store.connect() as connection:
        journal = json.loads(connection.execute("SELECT receipt FROM output_commits").fetchone()[0])
    service.recover()
    reconcile(service)
    result = service.get(job["job_id"])
    assert result["status"] == "completed" and result["counts"]["succeeded"] == 1
    assert service.queue()["dispatch_state"] == "recovery_required"
    item = service.get_item(job["job_id"], item_id)
    assert item["attempt_count"] == 1 and item["output"]["content_media_id"]
    assert (
        metadata(service.store, "job_attempts", attempt_id)["finished_at"]
        == journal["committed_at"]
    )
    assert target.exists() and not Path(journal["temp_path"]).exists()
    assert reconcile(service) == []
    assert service.stats_daily()["succeeded"] == 1


def test_receipt_uses_actual_date_not_restart_date(service, plans):
    job, claimed = started(service, plans)
    yesterday = datetime.now(UTC).astimezone().replace(
        hour=12, minute=0, second=0, microsecond=0
    ) - timedelta(days=1)
    item_id, _, _ = publication(service, claimed, commit_time=yesterday)
    service.recover()
    reconcile(service)
    assert service.get_item(job["job_id"], item_id)["status"] == "succeeded"
    assert service.stats_daily()["processed"] == 0
    assert service.stats_daily(yesterday.date().isoformat())["succeeded"] == 1


@pytest.mark.parametrize(
    "change",
    [
        "content",
        "identity",
        "missing",
        "fingerprint",
        "timestamp",
        "intent",
        "dimensions",
        "directory",
    ],
)
def test_incomplete_or_changed_evidence_never_guesses_success(service, plans, change):
    job, claimed = started(service, plans)
    item_id, attempt_id, target = publication(service, claimed)
    original = target.read_bytes()
    if change == "content":
        target.write_bytes(b"unknown")
    elif change == "identity":
        target.unlink()
        target.write_bytes(original)
    elif change == "missing":
        target.unlink()
    elif change == "directory":
        target.parent.rename(target.parent.with_name(target.parent.name + "-moved"))
        target.parent.mkdir()
        target.write_bytes(original)
    else:
        with service.store.connect() as connection:
            row = connection.execute(
                "SELECT * FROM output_commits WHERE attempt_id = ?", (attempt_id,)
            ).fetchone()
            if change == "fingerprint":
                connection.execute("UPDATE output_commits SET fingerprint = 'different'")
            elif change == "intent":
                intent = json.loads(row["intent"])
                intent["operation_id"] = uuid4().hex
                connection.execute("UPDATE output_commits SET intent = ?", (json.dumps(intent),))
            else:
                receipt = json.loads(row["receipt"])
                receipt["committed_at" if change == "timestamp" else "width"] = (
                    "no-time" if change == "timestamp" else 999
                )
                connection.execute("UPDATE output_commits SET receipt = ?", (json.dumps(receipt),))
    service.recover()
    assert reconcile(service) == []
    assert service.get_item(job["job_id"], item_id)["status"] == "interrupted"
    assert service.stats_daily()["processed"] == 0
    with pytest.raises(AppError):
        prepare_retry(service, job["job_id"], [item_id])
    if change == "content":
        assert target.read_bytes() == b"unknown"


def test_file_without_durable_end_time_remains_interrupted(service, plans):
    job, claimed = started(service, plans)
    item_id, _, target = publication(service, claimed, persist=False)
    service.recover()
    assert reconcile(service) == []
    assert service.get(job["job_id"])["status"] == "interrupted"
    with pytest.raises(AppError, match="缺少可核对"):
        prepare_retry(service, job["job_id"], [item_id])
    assert target.exists()


@pytest.mark.parametrize("cleanup_fails", [False, True])
def test_unpublished_intent_is_archived_before_retry(service, plans, monkeypatch, cleanup_fails):
    job, claimed = started(service, plans)
    item_id = claimed["items"][0]["item_id"]
    attempt_id = service.start_item(job["job_id"], item_id)
    target = Path(job["output_root"]) / "product.png.png"
    original_record = service.record_intent
    seen = []

    def stop_after_intent(item, intent):
        original_record(item, intent)
        seen.append(intent)
        raise Crash()

    with Image.new("RGBA", (8, 6), "white") as image, pytest.raises(Crash):
        outputs.write_png_no_replace(
            image,
            target,
            operation_id=uuid4().hex,
            record_intent=lambda intent: stop_after_intent(item_id, intent),
            record_committed=lambda _: None,
        )
    assert Path(seen[0]["temp_path"]).exists() and not target.exists()
    service.recover()
    with monkeypatch.context() as patch:
        if cleanup_fails:
            patch.setattr(reconciliation, "_cleanup_temp", lambda *args: True)
        prepare_retry(service, job["job_id"], [item_id])
    if cleanup_fails:
        assert Path(seen[0]["temp_path"]).exists()
        reconcile(service)
    with service.store.connect() as connection:
        row = connection.execute(
            "SELECT intent, receipt FROM job_items WHERE id = ?", (item_id,)
        ).fetchone()
        archived = connection.execute(
            "SELECT * FROM output_commits WHERE attempt_id = ?", (attempt_id,)
        ).fetchone()
    assert tuple(row) == (None, None)
    assert json.loads(archived["intent"]) == seen[0] and archived["receipt"] is None
    assert not Path(seen[0]["temp_path"]).exists()
    assert service.get_item(job["job_id"], item_id)["attempt_count"] == 1


def _crash_process(data_dir, point):
    service = JobService(Store(Settings(data_dir=Path(data_dir))), lambda: READY)
    claimed = service.claim_run()
    service.running(claimed["job_id"])
    selected = claimed["items"][0]
    item_id = selected["item_id"]
    attempt_id = service.start_item(claimed["job_id"], item_id)
    target = (
        Path(claimed["context"]["request"]["output_root"])
        / selected["frozen"]["output_relative_path"]
    )
    input_info = {"width": 8, "height": 6, "thumbnail_media_id": None}
    output_info = {
        "width": 8,
        "height": 6,
        "format": "png",
        "relative_path": target.name,
        "thumbnail_media_id": None,
        "preview_media_id": None,
    }

    def record(intent):
        if point == "before_intent":
            os._exit(73)
        service.record_intent(item_id, intent)
        if point == "after_intent":
            os._exit(73)

    def committed(receipt):
        if point == "after_link":
            os._exit(73)
        record_publication(service, item_id, attempt_id, receipt, input_info, output_info)
        if point == "after_journal":
            os._exit(73)
        service.succeed(item_id, attempt_id, receipt, input_info, output_info)
        os._exit(73)

    with Image.new("RGBA", (8, 6), "white") as image:
        outputs.write_png_no_replace(
            image,
            target,
            operation_id=uuid4().hex,
            record_intent=record,
            record_committed=committed,
        )


@pytest.mark.parametrize(
    "point", ["before_intent", "after_intent", "after_link", "after_journal", "after_success"]
)
def test_abrupt_process_exit_at_publication_boundaries(service, plans, point):
    job = submit(service, plans())
    process = multiprocessing.get_context("spawn").Process(
        target=_crash_process, args=(str(service.store.root), point)
    )
    process.start()
    process.join(30)
    assert not process.is_alive() and process.exitcode == 73
    restarted = JobService(Store(service.store.settings))
    restarted.recover()
    reconcile(restarted)
    item = restarted.list_items(job["job_id"])["items"][0]
    expected = "succeeded" if point in {"after_journal", "after_success"} else "interrupted"
    assert item["status"] == expected
    assert item["attempt_count"] == 1
    assert restarted.stats_daily()["succeeded"] == (expected == "succeeded")
    if expected == "succeeded":
        assert restarted.get(job["job_id"])["status"] == "completed"
        assert restarted.list_runs(job["job_id"])["items"][0]["status"] == "completed"
    assert restarted.queue()["dispatch_state"] == "recovery_required"


def test_upgrade_backs_up_v4_and_preserves_history_and_refs(service, plans):
    job = submit(service, plans())
    with service.store.connect() as connection:
        connection.execute("DROP TABLE output_commits")
        connection.execute("PRAGMA user_version = 4")
        before = {
            table: connection.execute(f"SELECT * FROM {table}").fetchall()
            for table in ["jobs", "job_items", "resources", "preparation_refs", "idempotency"]
        }
    upgraded = Store(service.store.settings)
    backups = list(upgraded.root.glob("backdropcraft.schema-v4-*.sqlite3"))
    assert len(backups) == 1
    with sqlite3.connect(backups[0]) as connection:
        assert connection.execute("PRAGMA user_version").fetchone()[0] == 4
        assert connection.execute("SELECT id FROM jobs").fetchone()[0] == job["job_id"]
    with upgraded.connect() as connection:
        assert connection.execute("PRAGMA user_version").fetchone()[0] == 5
        for table, rows in before.items():
            assert connection.execute(f"SELECT * FROM {table}").fetchall() == rows
    Store(service.store.settings)
    assert list(upgraded.root.glob("backdropcraft.schema-v4-*.sqlite3")) == backups


def test_retry_archival_and_enqueue_are_one_idempotent_transaction(service, plans, monkeypatch):
    job, claim = started(service, plans)
    item_id = claim["items"][0]["item_id"]
    service.start_item(job["job_id"], item_id)
    target = Path(job["output_root"]) / claim["items"][0]["frozen"]["output_relative_path"]
    recorded = []

    def stop_after_intent(intent):
        service.record_intent(item_id, intent)
        recorded.append(intent)
        raise Crash()

    with Image.new("RGBA", (8, 6), "white") as image, pytest.raises(Crash):
        outputs.write_png_no_replace(
            image,
            target,
            operation_id=uuid4().hex,
            record_intent=stop_after_intent,
            record_committed=lambda _: None,
        )
    service.recover()
    payload = {
        "expected_revision": service.get(job["job_id"])["revision"],
        "selection": {"kind": "unfinished"},
    }

    def fail_response(*args):
        raise RuntimeError("transaction rollback")

    with monkeypatch.context() as patch:
        patch.setattr(service, "_command_response", fail_response)
        with pytest.raises(RuntimeError, match="transaction rollback"):
            service.retry(job["job_id"], payload, "atomic-recovery")
    with service.store.connect() as connection:
        assert connection.execute(
            "SELECT intent FROM job_items WHERE id = ?", (item_id,)
        ).fetchone()[0]
        assert connection.execute("SELECT COUNT(*) FROM output_commits").fetchone()[0] == 0
        assert connection.execute("SELECT COUNT(*) FROM job_runs").fetchone()[0] == 1
    accepted = service.retry(job["job_id"], payload, "atomic-recovery")
    assert accepted[0] == 202 and accepted[1]["current_run"]["kind"] == "recovery"
    assert service.retry(job["job_id"], payload, "atomic-recovery") == (202, accepted[1], True)
    assert not Path(recorded[0]["temp_path"]).exists()
    assert service.get_item(job["job_id"], item_id)["attempt_count"] == 1
    assert service.queue()["dispatch_state"] == "recovery_required"


def test_changed_after_validation_cannot_be_promoted(service, plans, monkeypatch):
    job, claim = started(service, plans)
    item_id, _, target = publication(service, claim)
    inspect = reconciliation._inspect_png

    def change_after_inspect(*args, **kwargs):
        verified = inspect(*args, **kwargs)
        with Image.new("RGBA", (8, 6), "black") as changed:
            changed.save(target)
        return verified

    monkeypatch.setattr(reconciliation, "_inspect_png", change_after_inspect)
    service.recover()
    assert service.get_item(job["job_id"], item_id)["status"] == "interrupted"
    assert service.stats_daily()["processed"] == 0


@pytest.mark.parametrize("field", ["receipt", "input_info", "output_info"])
def test_null_evidence_does_not_stop_recovery(service, plans, field):
    job, claim = started(service, plans)
    item_id, _, _ = publication(service, claim)
    with service.store.connect() as connection:
        connection.execute(f"UPDATE output_commits SET {field} = 'null'")
    service.recover()
    assert service.get_item(job["job_id"], item_id)["status"] == "interrupted"
    assert service.stats_daily()["processed"] == 0


def test_successful_reconciliation_retries_owned_temp_cleanup(service, plans, monkeypatch):
    job, claim = started(service, plans)
    item_id, _, _ = publication(service, claim)
    with service.store.connect() as connection:
        receipt = json.loads(connection.execute("SELECT receipt FROM output_commits").fetchone()[0])
    temp = Path(receipt["temp_path"])
    with monkeypatch.context() as patch:
        patch.setattr(reconciliation, "_cleanup_temp", lambda *args: True)
        service.recover()
    assert service.get_item(job["job_id"], item_id)["status"] == "succeeded"
    assert temp.exists()
    reconcile(service)
    assert not temp.exists()


def test_cancellation_survives_crash_after_last_publication(service, plans):
    job, claim = started(service, plans)
    service.cancel(
        job["job_id"], {"expected_revision": service.get(job["job_id"])["revision"]}, "cancel-last"
    )
    # Start was already granted before cancellation in the real worker.
    update_metadata(service.store, "job_runs", claim["run_id"], status="running")
    item_id, _, _ = publication(service, claim)
    update_metadata(service.store, "job_runs", claim["run_id"], status="cancelling")
    service.recover()
    result = service.get(job["job_id"])
    assert result["status"] == "cancelled"
    assert result["current_run"]["status"] == "cancelled"
    assert service.get_item(job["job_id"], item_id)["status"] == "succeeded"


def test_newer_database_refuses_downgrade(store):
    with store.connect() as connection:
        connection.execute("PRAGMA user_version = 99")
    with pytest.raises(AppError, match="不能降级"):
        Store(store.settings)
    with store.connect() as connection:
        assert connection.execute("PRAGMA user_version").fetchone()[0] == 99
