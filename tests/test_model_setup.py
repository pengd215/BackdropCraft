import hashlib
import io
import threading
import time
import uuid
from dataclasses import replace
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient

from backdropcraft import models, startup
from backdropcraft.app import create_app
from backdropcraft.config import Settings

BASE = "/api/v1/models"


@pytest.fixture
def api(tmp_path, monkeypatch):
    settings = Settings(data_dir=tmp_path / "用户", show_model_setup=True)
    for name, spec in models.MODEL_SPECS.items():
        monkeypatch.setitem(spec, "bytes", len(name))
        monkeypatch.setitem(spec, "sha256", hashlib.sha256(name.encode()).hexdigest())
    monkeypatch.setattr(models.urllib.request, "urlopen", Mock(side_effect=AssertionError))
    app = create_app(settings)
    with TestClient(app, base_url=settings.origin) as client:
        assert client.get(BASE).status_code == 401
        client.headers["Origin"] = settings.origin
        response = client.post(
            "/api/v1/session/exchange",
            json={"bootstrap_token": app.state.sessions.issue_bootstrap()},
        )
        client.headers["X-CSRF-Token"] = response.json()["csrf_token"]
        runtime = app.state.runtime

        def switch(name, directory):
            runtime.store.settings = replace(settings, model_selection=name, model_dir=directory)
            runtime._status.update(
                model_ready=bool(name),
                worker_ready=bool(name),
                model_id=models.model_spec(name)["model_id"] if name else None,
            )

        monkeypatch.setattr(runtime, "change_model", Mock(side_effect=switch))
        monkeypatch.setattr(runtime, "_reverify_model", lambda: None)
        yield client, app.state, settings.data_dir


def post(client, data, path="/choice", key=None):
    return client.post(
        BASE + path, json=data, headers={"Idempotency-Key": key or str(uuid.uuid4())}
    )


def wait(state):
    state.models._thread.join(timeout=5)
    assert not state.models._thread.is_alive()
    return state.models.snapshot()


def choose(directory=None):
    return {
        "selection": "u2netp",
        "directory": str(directory) if directory else None,
        "download": directory is None,
        "acknowledge_experimental": True,
    }


def test_directory_ignored_until_verified_and_chosen(api, tmp_path):
    client, state, root = api
    custom = tmp_path / "自定义"
    custom.mkdir()
    path = custom / "u2netp.onnx"
    path.write_bytes(b"bad")
    assert client.get(BASE, params={"directory": str(custom)}).status_code == 422
    assert post(client, choose(custom)).status_code == 202
    assert wait(state)["phase"] == "failed"
    assert path.read_bytes() == b"bad"
    assert startup.resolve(root) is None
    path.write_bytes(b"u2netp")
    assert client.get(BASE, params={"directory": str(custom)}).json()["installed"] == {
        "u2netp": str(custom)
    }
    assert post(client, choose(custom)).status_code == 202
    assert wait(state)["phase"] == "done"
    assert startup.resolve(root) == {"model_selection": "u2netp", "model_dir": custom}
    standard = root / "models"
    standard.mkdir()
    (standard / "u2netp.onnx").write_bytes(b"u2netp")
    assert client.get(BASE).json()["installed"] == {"u2netp": str(custom)}
    assert not state.models.snapshot()["prompt"]
    assert post(client, {"selection": None}).status_code == 202
    assert wait(state)["phase"] == "done"
    assert startup.resolve(root) == {"model_selection": None, "model_dir": None}
    models.urllib.request.urlopen.assert_not_called()


def test_choice_requires_consent_and_fixed_destination(api):
    client, state, root = api
    assert client.post(BASE + "/choice", json=choose()).status_code == 422
    assert post(client, {**choose(), "acknowledge_experimental": False}).status_code == 422
    assert post(client, {**choose(root), "download": True}).status_code == 422
    assert post(client, {**choose(), "selection": "third"}).status_code == 422
    assert post(client, {**choose(), "acknowledge_experimental": 1}).status_code == 422
    assert post(client, {**choose(), "url": "https://invalid.invalid"}).status_code == 422
    assert post(client, choose("relative")).status_code == 422
    assert startup.resolve(root) is None
    assert state.models.snapshot()["phase"] == "idle"
    models.urllib.request.urlopen.assert_not_called()


def response(data):
    stream = io.BytesIO(data)
    stream.url = "https://example.invalid/test"
    return stream


def test_failed_download_retry_replay_and_activation(api):
    client, state, root = api
    from backdropcraft import engines

    models.urllib.request.urlopen.side_effect = [response(b"bad"), response(b"u2netp")]
    engines.save_active_engine(state.store, "fal")
    key = str(uuid.uuid4())
    assert post(client, choose(), key=key).status_code == 202
    assert wait(state)["phase"] == "failed"
    assert not list((root / "models").iterdir())
    assert post(client, choose(), key=key).status_code == 202
    assert post(client, {"selection": None}, key=key).status_code == 409
    assert models.urllib.request.urlopen.call_count == 1
    assert post(client, choose()).status_code == 202
    result = wait(state)
    assert result["phase"] == "done" and result["received"] == result["total"] == 6
    assert (root / "models/u2netp.onnx").read_bytes() == b"u2netp"
    assert startup.resolve(root)["model_selection"] == "u2netp"
    assert engines.active_engine(state.store) == "local"
    assert state.runtime.change_model.call_count == 1


def test_cancel_in_progress_removes_only_partial_and_preserves_preference(api):
    client, state, root = api
    startup.save(root, None)
    proceed = threading.Event()
    stream = response(b"")
    stream.read = Mock()

    def chunk(size):
        if stream.read.call_count == 2:
            proceed.wait(3)
        return [b"u2n", b"etp", b""][stream.read.call_count - 1]

    stream.read.side_effect = chunk
    models.urllib.request.urlopen.side_effect = [stream]
    op = post(client, choose()).json()["operation"]
    try:
        deadline = time.monotonic() + 2
        while state.models.snapshot()["received"] != 3:
            assert time.monotonic() < deadline
            time.sleep(0.01)
        assert post(client, choose()).status_code == 409
        assert post(client, {}, "/other/cancel").status_code == 409
        assert post(client, {}, f"/{op}/cancel").status_code == 200
    finally:
        proceed.set()
    assert wait(state)["phase"] == "cancelled"
    assert post(client, {}, f"/{op}/cancel").status_code == 200
    assert not list((root / "models").iterdir())
    assert startup.resolve(root)["model_selection"] is None
    state.runtime.change_model.assert_not_called()


@pytest.mark.parametrize("active,count", [("job", 0), (None, 1)])
def test_queue_prevents_switch(api, active, count):
    client, state, root = api
    state.jobs.queue = lambda: {
        "active_job_id": active,
        "queued_count": count,
        "dispatch_state": "open",
    }
    assert post(client, choose()).status_code == 202
    assert wait(state)["phase"] == "failed"
    assert startup.resolve(root) is None
    models.urllib.request.urlopen.assert_not_called()
    state.runtime.change_model.assert_not_called()


def test_worker_failure_restores_previous_choice(api):
    client, state, root = api
    startup.save(root, None)
    models.urllib.request.urlopen.side_effect = [response(b"u2netp")]
    state.runtime.snapshot = lambda: {"model_ready": False, "worker_ready": False, "model_id": None}
    assert post(client, choose()).status_code == 202
    assert wait(state)["phase"] == "failed"
    assert state.runtime.change_model.call_count == 2
    assert state.runtime.store.settings.model_selection is None
    assert startup.resolve(root)["model_selection"] is None


def test_native_picker_only_returns_a_directory_without_enabling(api, monkeypatch):
    from backdropcraft import desktop, model_setup

    client, state, root = api
    picker = Mock(return_value=str(root))
    monkeypatch.setattr(desktop, "browse_models", picker)
    monkeypatch.setattr(model_setup.sys, "platform", "win32")
    key = str(uuid.uuid4())
    assert post(client, {}, "/browse", key).status_code == 202
    result = wait(state)
    assert result["phase"] == "browsed" and result["directory"] == str(root)
    assert post(client, {}, "/browse", key).status_code == 202
    picker.assert_called_once()
    assert startup.resolve(root) is None
    state.runtime.change_model.assert_not_called()
    models.urllib.request.urlopen.assert_not_called()


def test_recovery_queue_accepts_only_its_pinned_model(api):
    client, state, root = api
    state.jobs.queue = lambda: {
        "active_job_id": None,
        "queued_count": 1,
        "dispatch_state": "recovery_required",
    }
    state.jobs.queued_for_model = lambda spec: spec["selection"] == "u2netp"
    assert post(client, {**choose(), "selection": "u2net"}).status_code == 202
    assert wait(state)["phase"] == "failed"
    models.urllib.request.urlopen.assert_not_called()
    models.urllib.request.urlopen.side_effect = [response(b"u2netp")]
    assert post(client, choose()).status_code == 202
    assert wait(state)["phase"] == "done"
    assert startup.resolve(root)["model_selection"] == "u2netp"


def test_queued_during_download_does_not_interrupt_processing(api):
    client, state, root = api
    state.jobs.queue = Mock(
        side_effect=[
            {"active_job_id": None, "queued_count": 0},
            {"active_job_id": "job", "queued_count": 0},
        ]
    )
    models.urllib.request.urlopen.side_effect = [response(b"u2netp")]
    assert post(client, choose()).status_code == 202
    assert wait(state)["phase"] == "failed"
    state.runtime.change_model.assert_not_called()
    assert startup.resolve(root) is None
    assert (root / "models/u2netp.onnx").read_bytes() == b"u2netp"


@pytest.mark.parametrize("purpose", ["input", "output"])
def test_folder_picker_preserves_models_and_does_not_auto_submit(api, monkeypatch, purpose):
    from backdropcraft import desktop, model_setup

    client, state, root = api
    picker = Mock(return_value=str(root))
    monkeypatch.setattr(desktop, "choose_directory", picker)
    monkeypatch.setattr(model_setup.sys, "platform", "win32")
    key = str(uuid.uuid4())
    for _ in range(2):
        response = client.post(
            f"/api/v1/folders/{purpose}/browse", headers={"Idempotency-Key": key}, json={}
        )
        assert response.status_code == 202
        result = wait(state)
        assert result["purpose"] == purpose and result["directory"] == str(root)
    picker.assert_called_once()
    assert state.jobs.queue()["queued_count"] == 0
    state.runtime.change_model.assert_not_called()
