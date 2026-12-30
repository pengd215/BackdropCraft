import json
import threading
import uuid
from contextlib import contextmanager
from copy import deepcopy
from io import BytesIO
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient
from PIL import Image, ImageDraw
from test_api import ORIGIN, authorize, image_bytes, post_file
from test_preparation_api import completed, plan_payload, post
from test_worker_api import READY

from backdropcraft import cloud, worker
from backdropcraft.app import create_app
from backdropcraft.capabilities import capabilities
from backdropcraft.cloud import cloud_spec
from backdropcraft.config import Settings
from backdropcraft.credentials import CloudCredentials
from backdropcraft.engines import require_model_runtime, save_active_engine
from backdropcraft.errors import AppError
from backdropcraft.images import LAYOUT_PROFILE
from backdropcraft.models import model_spec
from backdropcraft.processing import PIPELINE_VERSION
from backdropcraft.storage import Store
from backdropcraft.worker import WorkerRuntime


def engine_list(fal=True, photoroom=False, local=True):
    fal_spec, photo_spec = cloud_spec("fal"), cloud_spec("photoroom")
    return [
        {
            "id": "local",
            "label": "本机模型",
            "ready": local,
            "model_id": model_spec("u2netp")["model_id"],
            "model_digest": model_spec("u2netp")["sha256"],
            "reason": None if local else "MODEL_NOT_READY",
        },
        {
            "id": "fal",
            "label": fal_spec["label"],
            "ready": fal,
            "model_id": fal_spec["model_id"],
            "model_digest": fal_spec["digest"],
            "reason": None if fal else "API_KEY_MISSING",
        },
        {
            "id": "photoroom",
            "label": photo_spec["label"],
            "ready": photoroom,
            "model_id": photo_spec["model_id"],
            "model_digest": photo_spec["digest"],
            "reason": None if photoroom else "API_KEY_MISSING",
        },
    ]


def ready_state(fal=True, photoroom=False, local=True):
    return {
        **READY,
        "model_ready": local,
        "engines": engine_list(fal=fal, photoroom=photoroom, local=local),
    }


@contextmanager
def cloud_api(tmp_path, monkeypatch, ready):
    state = {"ready": deepcopy(ready)}
    monkeypatch.setattr(worker.WorkerRuntime, "snapshot", lambda self: deepcopy(state["ready"]))
    app = create_app(Settings(data_dir=tmp_path / "runtime"))
    with TestClient(app, base_url=ORIGIN) as client:
        authorize(app, client)
        yield app, client, state


class CloudSession:
    def __init__(self, provider="fal"):
        self.model = cloud_spec(provider)
        self.engine_id = provider

    def prepare(self):
        pass

    def cutout(self, image):
        return image.copy()


def test_cloud_engine_plan_snapshot_submit_and_worker_run(tmp_path, monkeypatch):
    with cloud_api(tmp_path, monkeypatch, ready_state(fal=True)) as (app, client, _state):
        upload = post_file(client).json()
        payload = plan_payload(tmp_path, {"kind": "single", "upload_id": upload["upload_id"]})
        payload["engine"] = "fal"
        plan = completed(app, client, post(client, "plans", payload))
        assert plan["status"] == "ready", plan
        snapshot = plan["snapshot"]
        assert snapshot["engine"] == "fal"
        assert snapshot["model_id"] == cloud_spec("fal")["model_id"]
        assert snapshot["model_digest"] == cloud_spec("fal")["digest"]

        accepted = post(
            client,
            "jobs",
            {
                "plan_id": plan["plan_id"],
                "expected_plan_revision": plan["revision"],
                "acknowledge_warning_ids": [],
            },
        )
        assert accepted.status_code == 201, accepted.text
        claimed = app.state.jobs.claim_run()
        assert claimed is not None
        worker.run_claimed(app.state.jobs, CloudSession("fal"), claimed, threading.Event())
        job = app.state.jobs.get(claimed["job_id"])
        assert job["status"] == "completed", job


def test_missing_cloud_key_blocks_plan_with_clear_issue(tmp_path, monkeypatch):
    with cloud_api(tmp_path, monkeypatch, ready_state(fal=False)) as (app, client, _state):
        upload = post_file(client).json()
        payload = plan_payload(tmp_path, {"kind": "single", "upload_id": upload["upload_id"]})
        payload["engine"] = "fal"
        plan = completed(app, client, post(client, "plans", payload))
        assert plan["status"] == "invalid"
        issues = client.get(f"/api/v1/plans/{plan['plan_id']}/issues").json()["items"]
        codes = {issue["code"] for issue in issues}
        assert "API_KEY_MISSING" in codes
        assert plan["snapshot"]["engine"] == "fal"


def test_cleared_key_after_plan_makes_submission_stale(tmp_path, monkeypatch):
    with cloud_api(tmp_path, monkeypatch, ready_state(fal=True, photoroom=True)) as (
        app,
        client,
        state,
    ):
        upload = post_file(client).json()
        payload = plan_payload(tmp_path, {"kind": "single", "upload_id": upload["upload_id"]})
        payload["engine"] = "photoroom"
        plan = completed(app, client, post(client, "plans", payload))
        assert plan["status"] == "ready", plan
        state["ready"] = ready_state(fal=True, photoroom=False)
        response = post(
            client,
            "jobs",
            {
                "plan_id": plan["plan_id"],
                "expected_plan_revision": plan["revision"],
                "acknowledge_warning_ids": [],
            },
        )
        assert response.status_code == 409
        assert response.json()["error"]["code"] == "MODEL_VERSION_UNAVAILABLE"


def test_worker_rejects_engine_mismatch(tmp_path, monkeypatch):
    with cloud_api(tmp_path, monkeypatch, ready_state(fal=True)) as (app, client, _state):
        upload = post_file(client).json()
        payload = plan_payload(tmp_path, {"kind": "single", "upload_id": upload["upload_id"]})
        payload["engine"] = "fal"
        plan = completed(app, client, post(client, "plans", payload))
        post(
            client,
            "jobs",
            {
                "plan_id": plan["plan_id"],
                "expected_plan_revision": plan["revision"],
                "acknowledge_warning_ids": [],
            },
        )
        claimed = app.state.jobs.claim_run()

        class LocalSession:
            model = model_spec("u2netp")
            engine_id = "local"

            def prepare(self):
                pass

            def cutout(self, image):
                return image.copy()

        worker.run_claimed(app.state.jobs, LocalSession(), claimed, threading.Event())
        job = app.state.jobs.get(claimed["job_id"])
        assert job["status"] == "failed"
        assert job["error"]["code"] == "MODEL_VERSION_UNAVAILABLE"


def test_preview_uses_cloud_provider_and_requires_key(tmp_path, monkeypatch):
    with cloud_api(tmp_path, monkeypatch, ready_state(fal=True)) as (app, client, _state):
        app.state.credentials.save("fal", "fal-key-123456")
        upload = post_file(client, data=image_bytes((120, 120, 120), (120, 120))).json()
        payload = plan_payload(tmp_path, {"kind": "single", "upload_id": upload["upload_id"]})
        payload["engine"] = "fal"
        plan = completed(app, client, post(client, "plans", payload))
        assert plan["status"] == "ready", plan

        calls = []

        def fake_provider(provider, key, image, mime):
            calls.append((provider, key, mime))
            returned = Image.new("RGBA", (32, 32), (0, 0, 0, 255))
            ImageDraw.Draw(returned).rectangle((4, 4, 28, 28), fill=(0, 0, 0, 255))
            buffer = BytesIO()
            returned.save(buffer, format="PNG")
            return buffer.getvalue()

        monkeypatch.setattr(cloud, "call_provider", fake_provider)
        base = f"/api/v1/plans/{plan['plan_id']}/brightness-preview"
        response = client.get(base, params={"brightness": 100})
        assert response.status_code == 200, response.text
        with Image.open(BytesIO(response.content)) as image:
            assert image.getpixel((image.width // 2, image.height // 2)) == (120, 120, 120, 255)
        assert calls == [("fal", "fal-key-123456", "image/jpeg")]

        app.state.preview.release()
        app.state.credentials.clear("fal")
        failed = client.get(base, params={"brightness": 100})
        assert failed.status_code == 409
        assert failed.json()["error"]["code"] == "PREVIEW_UNAVAILABLE"


def test_credential_api_test_replay_and_clear(tmp_path, monkeypatch):
    ensure = Mock()
    monkeypatch.setattr(worker.WorkerRuntime, "ensure_worker", ensure)
    tested = []
    monkeypatch.setattr(
        cloud, "test_connection", lambda provider, key: tested.append((provider, key)) or 21
    )
    state = {"ready": ready_state(fal=False)}
    monkeypatch.setattr(worker.WorkerRuntime, "snapshot", lambda self: deepcopy(state["ready"]))
    app = create_app(Settings(data_dir=tmp_path / "runtime"))
    with TestClient(app, base_url=ORIGIN) as client:
        authorize(app, client)
        listed = client.get("/api/v1/cloud-credentials")
        assert listed.status_code == 200
        providers = {item["id"]: item for item in listed.json()["providers"]}
        assert providers["fal"]["configured"] is False
        assert providers["fal"]["terms_url"].startswith("https://")

        headers = {"Idempotency-Key": str(uuid.uuid4())}
        first = client.post(
            "/api/v1/cloud-credentials/test",
            headers=headers,
            json={"provider": "fal", "api_key": "fal-key-123456"},
        )
        assert first.status_code == 200, first.text
        body = first.json()
        assert body["ok"] is True and body["latency_ms"] == 21
        assert "fal-key-123456" not in json.dumps(body)
        fal = next(item for item in body["credentials"]["providers"] if item["id"] == "fal")
        assert fal["configured"] is True and fal["last4"] == "3456"
        assert tested == [("fal", "fal-key-123456")]

        replay = client.post(
            "/api/v1/cloud-credentials/test",
            headers=headers,
            json={"provider": "fal", "api_key": "fal-key-123456"},
        )
        assert replay.status_code == 200
        assert replay.headers.get("Idempotency-Replayed") == "true"
        assert tested == [("fal", "fal-key-123456")]
        assert ensure.call_count == 1

        cleared = client.post(
            "/api/v1/cloud-credentials/clear",
            headers={"Idempotency-Key": str(uuid.uuid4())},
            json={"provider": "fal"},
        )
        assert cleared.status_code == 200, cleared.text
        assert cleared.json()["cleared"] is True
        after = client.get("/api/v1/cloud-credentials").json()
        assert all(item["configured"] is False for item in after["providers"])


def test_runtime_snapshot_lists_cloud_engines_without_exposing_keys(tmp_path):
    store = Store(Settings(data_dir=tmp_path / "runtime"))
    CloudCredentials(store).save("fal", "fal-key-123456")
    runtime = object.__new__(WorkerRuntime)
    runtime.store = store
    runtime.process = None
    runtime._lock = threading.Lock()
    runtime._changing = threading.RLock()
    runtime._model_check = None
    runtime._local_reason = "MODEL_NOT_READY"
    runtime.credentials = CloudCredentials(store)
    runtime._status = capabilities(store.settings)["runtime"]
    snapshot = runtime._snapshot()
    engines = {item["id"]: item for item in snapshot["engines"]}
    assert engines["local"]["ready"] is False
    assert engines["fal"]["ready"] is True
    assert engines["fal"]["model_id"] == cloud_spec("fal")["model_id"]
    assert engines["photoroom"]["ready"] is False
    assert engines["photoroom"]["reason"] == "API_KEY_MISSING"
    assert "fal-key-123456" not in json.dumps(snapshot)


def test_require_model_runtime_cloud_errors():
    snapshot = {
        "engine": "fal",
        "model_id": cloud_spec("fal")["model_id"],
        "model_digest": cloud_spec("fal")["digest"],
    }
    missing = {"worker_ready": True, "engines": engine_list(fal=False)}
    with pytest.raises(AppError) as caught:
        require_model_runtime(missing, snapshot)
    assert caught.value.code == "MODEL_VERSION_UNAVAILABLE"
    changed = {"worker_ready": True, "engines": engine_list(fal=True)}
    changed["engines"][1]["model_id"] = "other"
    with pytest.raises(AppError) as caught:
        require_model_runtime(changed, snapshot)
    assert caught.value.code == "MODEL_VERSION_UNAVAILABLE"
    require_model_runtime({"worker_ready": True, "engines": engine_list(fal=True)}, snapshot)


def test_engine_sessions_reads_current_key_for_each_cloud_job(tmp_path, monkeypatch):
    store = Store(Settings(data_dir=tmp_path / "runtime"))
    credentials = CloudCredentials(store)
    credentials.save("fal", "fal-key-111111")
    sessions = worker.EngineSessions(store, store.settings)
    spec = cloud_spec("fal")
    snapshot = {
        "engine": "fal",
        "model_id": spec["model_id"],
        "model_digest": spec["digest"],
        "pipeline_version": PIPELINE_VERSION,
        "layout_profile": LAYOUT_PROFILE,
    }
    seen = []

    def fake_provider(provider, key, image, mime):
        seen.append((provider, key))
        returned = Image.new("RGBA", (32, 32), (0, 0, 0, 0))
        ImageDraw.Draw(returned).rectangle((4, 4, 28, 28), fill=(0, 0, 0, 255))
        buffer = BytesIO()
        returned.save(buffer, format="PNG")
        return buffer.getvalue()

    monkeypatch.setattr(cloud, "call_provider", fake_provider)
    image = Image.new("RGBA", (48, 32), (10, 20, 30, 255))
    sessions.for_snapshot(snapshot).cutout(image).close()
    credentials.save("fal", "fal-key-222222")
    sessions.for_snapshot(snapshot).cutout(image).close()
    assert seen == [("fal", "fal-key-111111"), ("fal", "fal-key-222222")]


def test_engine_sessions_rejects_snapshot_mismatch(tmp_path):
    store = Store(Settings(data_dir=tmp_path / "runtime"))
    sessions = worker.EngineSessions(store, store.settings)
    snapshot = {
        "engine": "fal",
        "model_id": "other",
        "model_digest": "other",
        "pipeline_version": PIPELINE_VERSION,
        "layout_profile": LAYOUT_PROFILE,
    }
    with pytest.raises(AppError) as caught:
        sessions.for_snapshot(snapshot)
    assert caught.value.code == "MODEL_VERSION_UNAVAILABLE"


def test_active_model_endpoint_switches_and_clearing_key_reverts_to_local(tmp_path, monkeypatch):
    ensure = Mock()
    monkeypatch.setattr(worker.WorkerRuntime, "ensure_worker", ensure)
    monkeypatch.setattr(cloud, "test_connection", lambda provider, key: 19)
    ready = ready_state(fal=True)
    monkeypatch.setattr(worker.WorkerRuntime, "snapshot", lambda self: deepcopy(ready))
    app = create_app(Settings(data_dir=tmp_path / "runtime"))
    with TestClient(app, base_url=ORIGIN) as client:
        authorize(app, client)

        def post_route(route, payload):
            return client.post(
                f"/api/v1/{route}",
                headers={"Idempotency-Key": str(uuid.uuid4())},
                json=payload,
            )

        initial = client.get("/api/v1/cloud-credentials").json()
        assert initial["active_engine"] == "local"
        missing = post_route("models/active", {"engine": "fal"})
        assert missing.status_code == 422
        assert missing.json()["error"]["code"] == "API_KEY_MISSING"

        tested = post_route(
            "cloud-credentials/test", {"provider": "fal", "api_key": "fal-key-123456"}
        )
        assert tested.status_code == 200, tested.text
        activated = post_route("models/active", {"engine": "fal"})
        assert activated.status_code == 200, activated.text
        assert activated.json()["active_engine"] == "fal"
        assert client.get("/api/v1/cloud-credentials").json()["active_engine"] == "fal"

        cleared = post_route("cloud-credentials/clear", {"provider": "fal"})
        assert cleared.status_code == 200, cleared.text
        assert client.get("/api/v1/cloud-credentials").json()["active_engine"] == "local"


def test_active_local_requires_ready_local_engine(tmp_path, monkeypatch):
    ready = ready_state(fal=True, local=False)
    monkeypatch.setattr(worker.WorkerRuntime, "snapshot", lambda self: deepcopy(ready))
    app = create_app(Settings(data_dir=tmp_path / "runtime"))
    with TestClient(app, base_url=ORIGIN) as client:
        authorize(app, client)
        response = client.post(
            "/api/v1/models/active",
            headers={"Idempotency-Key": str(uuid.uuid4())},
            json={"engine": "local"},
        )
        assert response.status_code == 409
        assert response.json()["error"]["code"] == "MODEL_NOT_READY"


def test_runtime_active_engine_resolves_configured_provider_only(tmp_path):
    store = Store(Settings(data_dir=tmp_path / "runtime"))
    credentials = CloudCredentials(store)
    credentials.save("fal", "fal-key-123456")
    save_active_engine(store, "fal")
    runtime = object.__new__(WorkerRuntime)
    runtime.store = store
    runtime.process = None
    runtime._lock = threading.Lock()
    runtime._changing = threading.RLock()
    runtime._model_check = None
    runtime._local_reason = "MODEL_NOT_READY"
    runtime.credentials = CloudCredentials(store)
    runtime._status = capabilities(store.settings)["runtime"]
    assert runtime._snapshot()["active_engine"] == "fal"
    credentials.clear("fal")
    assert runtime._snapshot()["active_engine"] == "local"
