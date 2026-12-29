import hashlib
import json
import os
import threading
import time
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from test_api import ORIGIN, authorize, image_bytes, post_file
from test_preparation_api import completed, folder, plan_payload, post

from backdropcraft import models, worker
from backdropcraft.app import create_app
from backdropcraft.config import Settings
from backdropcraft.errors import AppError
from backdropcraft.models import model_spec
from backdropcraft.processing import PIPELINE_VERSION

READY = {
    "model_ready": True,
    "worker_ready": True,
    "model_id": model_spec("u2netp")["model_id"],
    "model_digest": model_spec("u2netp")["sha256"],
    "pipeline_version": PIPELINE_VERSION,
    "blocking_reasons": [],
}


class Session:
    model = model_spec("u2netp")

    def prepare(self):
        pass

    def cutout(self, image):
        return image.copy()


@pytest.fixture
def api(tmp_path, monkeypatch):
    monkeypatch.setattr(worker.WorkerRuntime, "snapshot", lambda self: dict(READY))
    app = create_app(Settings(data_dir=tmp_path / "runtime"))
    with TestClient(app, base_url=ORIGIN) as client:
        authorize(app, client)
        yield app, client


def enqueue(app, client, tmp_path, source=None):
    if source is None:
        upload = post_file(client).json()
        source = {"kind": "single", "upload_id": upload["upload_id"]}
    plan = completed(app, client, post(client, "plans", plan_payload(tmp_path, source)))
    assert plan["status"] == "ready", plan
    response = post(
        client,
        "jobs",
        {
            "plan_id": plan["plan_id"],
            "expected_plan_revision": plan["revision"],
            "acknowledge_warning_ids": [],
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


def execute(app, session=None):
    jobs = app.state.jobs
    claimed = jobs.claim_run()
    assert claimed is not None
    worker.run_claimed(jobs, session or Session(), claimed, threading.Event())
    return jobs.get(claimed["job_id"])


def test_batch_brightness_reaches_compositor(api, tmp_path, monkeypatch):
    app, client = api
    upload = post_file(client).json()
    payload = plan_payload(tmp_path, {"kind": "single", "upload_id": upload["upload_id"]})
    payload["brightness"] = 150
    plan = completed(app, client, post(client, "plans", payload))
    assert plan["status"] == "ready", plan
    assert plan["snapshot"]["brightness"] == 150
    response = post(
        client,
        "jobs",
        {
            "plan_id": plan["plan_id"],
            "expected_plan_revision": plan["revision"],
            "acknowledge_warning_ids": [],
        },
    )
    assert response.status_code == 201, response.text
    recorded = []
    original = worker.compose

    def spy(*args, **kwargs):
        recorded.append(kwargs.get("brightness"))
        return original(*args, **kwargs)

    monkeypatch.setattr(worker, "compose", spy)
    jobs = app.state.jobs
    claimed = jobs.claim_run()
    assert claimed is not None
    worker.run_claimed(jobs, Session(), claimed, threading.Event())
    assert recorded == [1.5]
    assert jobs.get(claimed["job_id"])["status"] == "completed"


def test_real_writer_job_media_stats_and_history(api, tmp_path):
    app, client = api
    accepted = enqueue(app, client, tmp_path)
    assert accepted["status"] == "queued"
    result = execute(app)
    assert result["status"] == "completed", result
    assert result["snapshot"] == accepted["snapshot"]
    assert result["snapshot"]["ratio"] == "4:3"
    summary = client.get("/api/v1/jobs").json()["items"][0]
    assert "snapshot" not in summary
    assert result["progress"]["fraction"] == 1
    item = client.get(f"/api/v1/jobs/{result['job_id']}/items").json()["items"][0]
    assert item["status"] == "succeeded"
    assert item["attempt_count"] == 1
    assert (item["output"]["width"], item["output"]["height"]) == (12, 9)
    assert summary["display_name"] == item["relative_path"]
    assert summary["thumbnail_media_id"] == item["output"]["thumbnail_media_id"]
    original_url = f"/api/v1/media/{item['input']['preview_media_id']}"
    assert client.get(original_url).status_code == 200
    assert client.get(original_url + "?download=true").status_code == 422
    for kind in ["thumbnail_media_id", "preview_media_id", "content_media_id"]:
        url = f"/api/v1/media/{item['output'][kind]}"
        response = client.get(url)
        assert response.status_code == 200, response.text
        assert response.headers["cache-control"] == "private, no-cache"
        assert (
            client.get(url, headers={"If-None-Match": response.headers["etag"]}).status_code == 304
        )
    full_url = f"/api/v1/media/{item['output']['content_media_id']}"
    download = client.get(full_url + "?download=true")
    assert download.headers["content-disposition"].startswith("attachment;")
    assert "filename*=UTF-8''" in download.headers["content-disposition"]
    assert (
        client.get(f"/api/v1/media/{item['output']['preview_media_id']}?download=true").status_code
        == 422
    )
    assert client.get("/api/v1/stats/daily").json()["succeeded"] == 1
    assert (
        client.get(f"/api/v1/jobs/{result['job_id']}/runs").json()["items"][0]["status"]
        == "completed"
    )
    detail_url = f"/api/v1/jobs/{result['job_id']}/items/{item['item_id']}"
    assert client.get(detail_url).json() == item
    assert client.get(detail_url + "/attempts").json()["items"][0]["status"] == "succeeded"
    output = Path(result["output_root"]) / item["output"]["relative_path"]
    output.write_bytes(b"changed")
    assert (
        client.get(full_url, headers={"If-None-Match": download.headers["etag"]}).status_code == 410
    )
    assert client.get(f"/api/v1/jobs/{result['job_id']}").json()["status"] == "completed"
    client.cookies.clear()
    assert (
        client.get(full_url, headers={"If-None-Match": download.headers["etag"]}).status_code == 401
    )


def test_model_failure_does_not_fabricate_attempts(api, tmp_path):
    app, client = api
    job = enqueue(app, client, tmp_path)

    class Broken(Session):
        def prepare(self):
            raise AppError("MODEL_LOAD_FAILED", "模型加载失败", 503)

    result = execute(app, Broken())
    assert result["status"] == "failed"
    item = app.state.jobs.list_items(job["job_id"])["items"][0]
    assert item["status"] == "pending" and item["attempt_count"] == 0
    assert not app.state.jobs.list_attempts(job["job_id"], item["item_id"])["items"]
    assert client.get("/api/v1/stats/daily").json()["processed"] == 0


def test_folder_changed_item_fails_but_following_images_continue(api, tmp_path):
    app, client = api
    root = folder(tmp_path)
    original = {path: hashlib.sha256(path.read_bytes()).hexdigest() for path in root.rglob("*.png")}
    scan = completed(app, client, post(client, "scans", {"input_root": str(root)}))
    job = enqueue(app, client, tmp_path, {"kind": "folder", "scan_id": scan["scan_id"]})
    changed = root / "1.png"
    changed.write_bytes(image_bytes("black"))
    result = execute(app)
    assert result["status"] == "partial_failed", result
    assert result["counts"]["succeeded"] == 4 and result["counts"]["failed"] == 1
    items = app.state.jobs.list_items(job["job_id"])["items"]
    assert items[0]["error"]["code"] == "INPUT_CHANGED"
    for path, digest in original.items():
        if path != changed:
            assert hashlib.sha256(path.read_bytes()).hexdigest() == digest
    assert not (Path(result["output_root"]) / "1.png").exists()


@pytest.mark.parametrize("failure", ["disk_full", "permission"])
def test_preview_storage_failure_stops_unstarted_items(api, tmp_path, monkeypatch, failure):
    import errno

    app, client = api
    root = folder(tmp_path)
    scan = completed(app, client, post(client, "scans", {"input_root": str(root)}))
    job = enqueue(app, client, tmp_path, {"kind": "folder", "scan_id": scan["scan_id"]})
    original = Path.open

    def failing_open(path, *args, **kwargs):
        if path.parent.name == "previews":
            raise OSError(errno.ENOSPC if failure == "disk_full" else errno.EACCES, "injected")
        return original(path, *args, **kwargs)

    monkeypatch.setattr(Path, "open", failing_open)
    result = execute(app)
    assert result["status"] == "failed"
    assert result["counts"]["pending"] == 4 and result["counts"]["failed"] == 1
    assert result["error"]["code"] == (
        "DISK_FULL" if failure == "disk_full" else "OUTPUT_UNWRITABLE"
    )
    assert (
        sum(item["attempt_count"] for item in app.state.jobs.list_items(job["job_id"])["items"])
        == 1
    )


def test_publication_conflict_with_intent_closes_gate(api, tmp_path, monkeypatch):
    from backdropcraft import outputs

    app, client = api
    enqueue(app, client, tmp_path)

    def conflict(*args, **kwargs):
        raise FileExistsError("injected competing target")

    monkeypatch.setattr(outputs.os, "link", conflict)
    assert execute(app)["status"] == "interrupted"
    assert app.state.jobs.queue()["dispatch_state"] == "recovery_required"


def test_parent_death_prevents_publication_and_requires_recovery(api, tmp_path, monkeypatch):
    app, client = api
    job = enqueue(app, client, tmp_path)

    class ParentDies(Session):
        def cutout(self, image):
            monkeypatch.setattr(worker, "parent_alive", lambda: False)
            return image.copy()

    result = execute(app, ParentDies())
    assert result["status"] == "interrupted"
    assert result["progress"]["fraction"] == 0
    assert not list((tmp_path / "成品").glob("*.png"))
    item = app.state.jobs.list_items(job["job_id"])["items"][0]
    assert item["last_finished_result"] == "interrupted"


def test_commit_uncertainty_keeps_receipt_and_stops_queue(api, tmp_path, monkeypatch):
    app, client = api
    job = enqueue(app, client, tmp_path)
    original = worker.write_png_no_replace

    def changed_after_commit(*args, **kwargs):
        original(*args, **kwargs)
        args[1].write_bytes(b"changed after publication")
        raise AppError("OUTPUT_CHANGED", "成品发布后改变", 409)

    monkeypatch.setattr(worker, "write_png_no_replace", changed_after_commit)
    result = execute(app)
    assert result["status"] == "interrupted", result
    with app.state.store.connect() as connection:
        row = connection.execute(
            "SELECT receipt FROM job_items WHERE job_id = ?", (job["job_id"],)
        ).fetchone()
    assert json.loads(row["receipt"])["sha256"]
    assert app.state.jobs.queue()["dispatch_state"] == "recovery_required"


def test_static_shell_is_public_but_api_and_host_are_protected(tmp_path):
    dist = tmp_path / "dist"
    (dist / "assets").mkdir(parents=True)
    (dist / "index.html").write_text("<html><body>工作台</body></html>", encoding="utf-8")
    (dist / "assets" / "index-test.js").write_text("console.log('local')", encoding="utf-8")
    settings = Settings(data_dir=tmp_path / "runtime", frontend_dir=dist)
    with TestClient(create_app(settings), base_url=ORIGIN) as client:
        for route in ["/", "/workbench", "/dashboard", "/jobs", "/jobs/job_test"]:
            response = client.get(route)
            assert response.status_code == 200
            assert "script-src 'self'" in response.headers["content-security-policy"]
        assert client.get("/assets/index-test.js").status_code == 200
        assert client.head("/workbench").status_code == 200
        assert client.get("/assets/%2e%2e%2findex.html").status_code == 404
        assert client.get("/assets/unknown.js").status_code == 404
        assert client.get("/", headers={"Host": "evil.test"}).status_code == 403
        assert client.get("/api/v1/jobs").status_code == 401
    with TestClient(
        create_app(replace(settings, frontend_dir=tmp_path / "missing")), base_url=ORIGIN
    ) as client:
        assert client.get("/").status_code == 503


def test_service_and_worker_leases_refuse_second_runtime(tmp_path):
    settings = Settings(data_dir=tmp_path / "runtime")
    with (
        TestClient(create_app(settings), base_url=ORIGIN),
        pytest.raises(AppError, match="已有本机服务"),
        TestClient(create_app(settings), base_url=ORIGIN),
    ):
        pass
    lock = worker.InstanceLock(settings.data_dir, "worker.lock")
    try:
        with pytest.raises(AppError), TestClient(create_app(settings), base_url=ORIGIN):
            pass
    finally:
        lock.close()
    with TestClient(create_app(settings), base_url=ORIGIN) as client:
        assert client.get("/api/v1/health").status_code == 200


@pytest.mark.parametrize(
    "query",
    ["limit=0", "unknown=x", "type=bad", "status=bad", "created_from=not-time", "limit=1&limit=2"],
)
def test_job_query_validation(api, query):
    _, client = api
    assert client.get("/api/v1/jobs?" + query).status_code == 422


def test_commands_require_strict_bodies_and_strict_queries(api):
    _, client = api
    for command in ["cancel", "retry"]:
        response = post(client, "jobs/job_missing/" + command, {})
        assert response.status_code == 422
        assert response.json()["error"]["code"] == "INVALID_REQUEST"
    assert client.get("/api/v1/jobs?status=queued&status=running").status_code == 200
    assert client.get("/api/v1/stats/daily?date=2026-02-30").status_code == 422
    assert client.get("/api/v1/stats/daily?timezone=UTC").status_code == 422


def test_recovery_confirmation_api_preserves_fifo_and_replays(api, tmp_path):
    app, client = api
    first = enqueue(app, client, tmp_path / "first")
    second = enqueue(app, client, tmp_path / "second")
    app.state.jobs.recover()
    queue = client.get("/api/v1/queue").json()
    assert queue["dispatch_state"] == "recovery_required" and queue["queued_count"] == 2
    assert app.state.jobs.claim_run() is None
    payload = {
        "expected_revision": queue["revision"],
        "recovery_generation": queue["recovery_generation"],
    }
    import uuid

    key = str(uuid.uuid4())
    response = post(client, "queue/confirm-recovery", payload, key)
    assert response.status_code == 200 and response.json()["dispatch_state"] == "open"
    replay = post(client, "queue/confirm-recovery", payload, key)
    assert replay.json() == response.json() and replay.headers["Idempotency-Replayed"] == "true"
    assert execute(app)["job_id"] == first["job_id"]
    assert execute(app)["job_id"] == second["job_id"]


def test_warning_cannot_be_bypassed_or_change_after_acceptance(api, tmp_path):
    app, client = api
    upload = post_file(client).json()
    logo = post_file(client, "assets", role="logo").json()
    payload = plan_payload(tmp_path, {"kind": "single", "upload_id": upload["upload_id"]})
    payload["globals"]["logo"] = {"asset_id": logo["asset_id"]}
    plan = completed(app, client, post(client, "plans", payload))
    issues = client.get(f"/api/v1/plans/{plan['plan_id']}/issues").json()["items"]
    warnings = [item["issue_id"] for item in issues if item["severity"] == "warning"]
    assert warnings
    values = {
        "plan_id": plan["plan_id"],
        "expected_plan_revision": plan["revision"],
        "acknowledge_warning_ids": [],
    }
    assert post(client, "jobs", values).status_code == 409
    values["acknowledge_warning_ids"] = warnings
    assert post(client, "jobs", values).status_code == 201
    assert post(client, "jobs", values).status_code == 409
    assert execute(app)["status"] == "completed"


def test_real_spawned_cpu_worker_completes_api_job(tmp_path):
    model_dir = os.environ.get("BACKDROPCRAFT_TEST_MODEL_DIR")
    if not model_dir:
        pytest.skip("Set BACKDROPCRAFT_TEST_MODEL_DIR for explicit local-model integration")
    settings = Settings(
        data_dir=tmp_path / "runtime",
        model_selection="u2netp",
        model_dir=Path(model_dir),
        acknowledge_experimental=True,
    )
    app = create_app(settings)
    with TestClient(app, base_url=ORIGIN) as client:
        authorize(app, client)
        deadline = time.monotonic() + 120
        while not client.get("/api/v1/capabilities").json()["runtime"]["worker_ready"]:
            assert time.monotonic() < deadline, app.state.runtime.snapshot()
            time.sleep(0.05)
        upload = post_file(client, data=bottle_bytes()).json()
        job = enqueue(app, client, tmp_path, {"kind": "single", "upload_id": upload["upload_id"]})
        while True:
            result = client.get(f"/api/v1/jobs/{job['job_id']}").json()
            if result["status"] not in {"queued", "preparing_model", "running"}:
                break
            assert time.monotonic() < deadline, result
            time.sleep(0.05)
        assert result["status"] == "completed", result
        assert client.get("/api/v1/stats/daily").json()["succeeded"] == 1
        assert app.state.runtime.process.pid != os.getpid()


def bottle_bytes():
    from io import BytesIO

    from PIL import Image, ImageDraw

    with Image.new("RGB", (180, 240), "#dddddd") as image:
        draw = ImageDraw.Draw(image)
        draw.rounded_rectangle((55, 75, 130, 220), radius=15, fill="#3455aa")
        draw.rectangle((77, 40, 105, 100), fill="#3455aa")
        draw.rectangle((75, 35, 107, 50), fill="#222222")
        stream = BytesIO()
        image.save(stream, "PNG")
        return stream.getvalue()


class StubRuntime:
    """Exercises the polling cache without a database, lock, or spawned process."""

    _model_identity = worker.WorkerRuntime._model_identity
    _reverify_model = worker.WorkerRuntime._reverify_model

    def __init__(self, settings):
        self.store = SimpleNamespace(settings=settings)
        self._model_check = None


@pytest.fixture
def pinned_weight(tmp_path, monkeypatch):
    data = b"runtime-poll-weight"
    monkeypatch.setitem(models.MODEL_SPECS["u2netp"], "bytes", len(data))
    monkeypatch.setitem(models.MODEL_SPECS["u2netp"], "sha256", hashlib.sha256(data).hexdigest())
    root = tmp_path / "models"
    root.mkdir()
    (root / "u2netp.onnx").write_bytes(data)
    return root, data


def poll_settings(tmp_path, root):
    return Settings(
        data_dir=tmp_path / "journal",
        model_dir=root,
        model_selection="u2netp",
        acknowledge_experimental=True,
    )


def counting_verification(monkeypatch, original):
    calls = []

    def counting(model_dir, selection):
        calls.append(selection)
        return original(model_dir, selection)

    monkeypatch.setattr(worker, "verified_model_bytes", counting)
    return calls


def test_capabilities_polling_does_not_rehash_the_weight(tmp_path, pinned_weight, monkeypatch):
    root, _ = pinned_weight
    calls = counting_verification(monkeypatch, worker.verified_model_bytes)
    runtime = StubRuntime(poll_settings(tmp_path, root))
    runtime._reverify_model()
    for _ in range(30):
        runtime._reverify_model()
    assert calls == ["u2netp"]


def test_replaced_weight_is_hashed_again_at_once(tmp_path, pinned_weight, monkeypatch):
    root, _ = pinned_weight
    calls = counting_verification(monkeypatch, worker.verified_model_bytes)
    runtime = StubRuntime(poll_settings(tmp_path, root))
    runtime._reverify_model()
    (root / "u2netp.onnx").write_bytes(b"a swapped weight with another length")
    with pytest.raises(AppError) as caught:
        runtime._reverify_model()
    assert caught.value.code == "MODEL_INTEGRITY_FAILED"
    assert len(calls) == 2


def test_same_size_swap_is_caught_when_the_cache_expires(tmp_path, pinned_weight, monkeypatch):
    root, data = pinned_weight
    calls = counting_verification(monkeypatch, worker.verified_model_bytes)
    monkeypatch.setattr(worker, "MODEL_REVERIFY_SECONDS", 5)
    runtime = StubRuntime(poll_settings(tmp_path, root))
    runtime._reverify_model()
    target = root / "u2netp.onnx"
    stamp = target.stat()
    target.write_bytes(bytes(len(data)))
    os.utime(target, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
    runtime._reverify_model()  # identity unchanged and the cache is still young
    assert calls == ["u2netp"]
    monkeypatch.setattr(worker, "MODEL_REVERIFY_SECONDS", 0)
    with pytest.raises(AppError) as caught:
        runtime._reverify_model()
    assert caught.value.code == "MODEL_INTEGRITY_FAILED"
    assert len(calls) == 2
