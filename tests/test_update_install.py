import base64
import hashlib
import io
import json
import os
import threading

import pytest
import test_worker_api as worker_fixtures
from test_preparation_api import post

from backdropcraft import update_install, updates

api = worker_fixtures.api
TAG = "v2.0.0"
NAME = "BackdropCraft-Setup-2.0.0-x64.exe"
DATA = b"verified installer bytes" * 128


def release_entry(data=DATA, tag=TAG, version="2.0.0", with_checksum=True, name=None):
    installer = name or f"BackdropCraft-Setup-{version}-x64.exe"
    assets = [
        {
            "name": installer,
            "size": len(data),
            "state": "uploaded",
            "browser_download_url": f"{updates.RELEASES}/download/{tag}/{installer}",
        }
    ]
    if with_checksum:
        assets.append(
            {
                "name": installer + ".sha256",
                "size": 65,
                "state": "uploaded",
                "browser_download_url": f"{updates.RELEASES}/download/{tag}/{installer}.sha256",
            }
        )
    return {
        "tag_name": tag,
        "draft": False,
        "prerelease": False,
        "published_at": "2026-12-30T00:00:00Z",
        "body": "update notes",
        "assets": assets,
    }


def seed(app, client, monkeypatch, entry=None, current="1.3.0"):
    monkeypatch.setattr(updates, "__version__", current)
    response = [entry or release_entry()]
    monkeypatch.setattr(updates, "_read", lambda _url: json.dumps(response).encode())
    assert client.get("/api/v1/updates/check").status_code == 200
    assert updates.Updates(app.state.store).snapshot()["releases"]


class FakeResponse(io.BytesIO):
    def __init__(self, data, url, headers=None):
        super().__init__(data)
        self._url = url
        self.headers = headers or {}

    def geturl(self):
        return self._url

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()


def fake_open(files):
    calls = []

    def opener(url, timeout=30):
        calls.append(url)
        for suffix, (data, headers) in files.items():
            if url.endswith(suffix):
                return FakeResponse(data, url, headers)
        raise AssertionError(f"unexpected URL {url}")

    opener.calls = calls
    return opener


def checksum(data=DATA, digest=None):
    value = digest or hashlib.sha256(data).hexdigest()
    return {".sha256": ((value + "\n").encode("ascii"), {})}


def wait(service):
    if service._thread is not None:
        service._thread.join(timeout=5)
        assert not service._thread.is_alive()
    return service.snapshot()


def test_download_verify_and_install(api, monkeypatch):
    app, client = api
    seed(app, client, monkeypatch)
    monkeypatch.setattr(
        update_install,
        "_open",
        fake_open(
            {
                ".exe.sha256": checksum()[".sha256"],
                ".exe": (DATA, {"Content-Length": str(len(DATA))}),
            }
        ),
    )
    response = post(client, "updates/download", {"tag": TAG})
    assert response.status_code == 202, response.text
    snapshot = wait(app.state.update_installer)
    assert snapshot["phase"] == "ready", snapshot
    assert snapshot["tag"] == TAG and snapshot["name"] == NAME
    assert snapshot["received"] == snapshot["total"] == len(DATA)
    assert snapshot["sha256"] == hashlib.sha256(DATA).hexdigest()
    path = app.state.store.root / "updates" / NAME
    assert path.read_bytes() == DATA
    assert not list(path.parent.glob("*.part"))

    exits = []
    app.state.request_exit = lambda: exits.append(True)
    response = post(client, "updates/install", {"tag": TAG})
    assert response.status_code == 200, response.text
    assert response.json()["phase"] == "installing"
    assert exits == [True]
    assert app.state.update_installer.take_pending() == path
    assert app.state.update_installer.take_pending() is None
    # The same download can be started again idempotently while active/ready, but after install it is refused.
    assert post(client, "updates/install", {"tag": TAG}).status_code == 409


def test_install_rejects_busy_queue_and_setup(api, monkeypatch):
    app, client = api
    seed(app, client, monkeypatch)
    monkeypatch.setattr(
        update_install,
        "_open",
        fake_open({".exe.sha256": checksum()[".sha256"], ".exe": (DATA, {})}),
    )
    post(client, "updates/download", {"tag": TAG})
    wait(app.state.update_installer)
    exits = []
    app.state.request_exit = lambda: exits.append(True)
    original_queue = app.state.jobs.queue
    monkeypatch.setattr(
        app.state.jobs, "queue", lambda: {"active_job_id": "job_1", "queued_count": 0}
    )
    response = post(client, "updates/install", {"tag": TAG})
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "UPDATE_QUEUE_BUSY"
    assert exits == []
    assert app.state.update_installer.snapshot()["phase"] == "ready"
    monkeypatch.setattr(app.state.jobs, "queue", lambda: {"active_job_id": None, "queued_count": 1})
    assert (
        post(client, "updates/install", {"tag": TAG}).json()["error"]["code"] == "UPDATE_QUEUE_BUSY"
    )
    monkeypatch.setattr(app.state.jobs, "queue", original_queue)
    monkeypatch.setattr(app.state.models, "busy", lambda: True)
    response = post(client, "updates/install", {"tag": TAG})
    assert response.status_code == 409 and response.json()["error"]["code"] == "UPDATE_SETUP_BUSY"
    monkeypatch.setattr(app.state.models, "busy", lambda: False)
    monkeypatch.setattr(app.state.preparation, "active", lambda: True)
    assert (
        post(client, "updates/install", {"tag": TAG}).json()["error"]["code"] == "UPDATE_SETUP_BUSY"
    )


def test_install_requires_desktop_exit_hook(api, monkeypatch):
    app, client = api
    seed(app, client, monkeypatch)
    monkeypatch.setattr(
        update_install,
        "_open",
        fake_open({".exe.sha256": checksum()[".sha256"], ".exe": (DATA, {})}),
    )
    post(client, "updates/download", {"tag": TAG})
    wait(app.state.update_installer)
    assert app.state.request_exit is None
    response = post(client, "updates/install", {"tag": TAG})
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "UPDATE_INSTALL_UNAVAILABLE"


def test_checksum_mismatch_discards_partial_file(api, monkeypatch):
    app, client = api
    seed(app, client, monkeypatch)
    wrong = "0" * 64
    monkeypatch.setattr(
        update_install,
        "_open",
        fake_open({".exe.sha256": checksum(digest=wrong)[".sha256"], ".exe": (DATA, {})}),
    )
    post(client, "updates/download", {"tag": TAG})
    snapshot = wait(app.state.update_installer)
    assert snapshot["phase"] == "failed"
    assert snapshot["code"] == "UPDATE_CHECKSUM_MISMATCH"
    assert snapshot["sha256"] is None
    folder = app.state.store.root / "updates"
    assert not (folder / NAME).exists()
    assert not list(folder.glob("*.part"))
    assert post(client, "updates/install", {"tag": TAG}).status_code == 409


def test_download_network_failure_keeps_fallback_message(api, monkeypatch):
    app, client = api
    seed(app, client, monkeypatch)

    def broken(url, timeout=30):
        raise OSError("proxy refused")

    monkeypatch.setattr(update_install, "_open", broken)
    post(client, "updates/download", {"tag": TAG})
    snapshot = wait(app.state.update_installer)
    assert snapshot["phase"] == "failed"
    assert snapshot["code"] == "UPDATE_DOWNLOAD_FAILED"
    assert "代理" in snapshot["message"]


def test_download_size_mismatch_is_rejected(api, monkeypatch):
    app, client = api
    seed(app, client, monkeypatch)
    monkeypatch.setattr(
        update_install,
        "_open",
        fake_open(
            {
                ".exe.sha256": checksum()[".sha256"],
                ".exe": (DATA + b"extra", {"Content-Length": str(len(DATA) + 5)}),
            }
        ),
    )
    post(client, "updates/download", {"tag": TAG})
    snapshot = wait(app.state.update_installer)
    assert snapshot["phase"] == "failed"
    assert snapshot["code"] == "UPDATE_DOWNLOAD_FAILED"
    assert not (app.state.store.root / "updates" / NAME).exists()


def test_cancel_removes_partial_download(api, monkeypatch):
    app, client = api
    seed(app, client, monkeypatch)
    started = threading.Event()
    release = threading.Event()
    half = len(DATA) // 2

    class SlowResponse:
        def __init__(self):
            self.calls = 0
            self.headers = {"Content-Length": str(len(DATA))}

        def geturl(self):
            return f"{updates.RELEASES}/download/{TAG}/{NAME}"

        def read(self, _size):
            self.calls += 1
            if self.calls == 1:
                started.set()
                return DATA[:half]
            if self.calls == 2:
                release.wait(5)
                return DATA[half:]
            return b""

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    slow = SlowResponse()

    def opener(url, timeout=30):
        if url.endswith(".sha256"):
            return FakeResponse(checksum()[".sha256"][0], url)
        return slow

    monkeypatch.setattr(update_install, "_open", opener)
    assert post(client, "updates/download", {"tag": TAG}).status_code == 202
    assert started.wait(5)
    response = post(client, "updates/download/cancel", {})
    assert response.status_code == 200
    assert response.json()["phase"] == "cancelling"
    release.set()
    snapshot = wait(app.state.update_installer)
    assert snapshot["phase"] == "cancelled", snapshot
    assert snapshot["received"] == 0
    folder = app.state.store.root / "updates"
    assert not (folder / NAME).exists()
    assert not list(folder.glob("*.part"))


def test_target_must_be_cached_newer_and_exact(api, monkeypatch):
    app, client = api
    seed(app, client, monkeypatch)
    service = app.state.update_installer
    target = updates.Updates(app.state.store).download_target(TAG)
    assert target == {
        "tag": TAG,
        "name": NAME,
        "size": len(DATA),
        "url": f"{updates.RELEASES}/download/{TAG}/{NAME}",
        "checksum_url": f"{updates.RELEASES}/download/{TAG}/{NAME}.sha256",
    }
    assert updates.Updates(app.state.store).download_target("v9.9.9") is None
    assert updates.Updates(app.state.store).download_target("../" + TAG) is None
    response = post(client, "updates/download", {"tag": "v9.9.9"})
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "UPDATE_UNAVAILABLE"
    # Older release, missing checksum, and unexpected name are never accept as targets.
    older = release_entry(tag="v1.0.0", version="1.0.0")
    monkeypatch.setattr(updates, "_read", lambda _url: json.dumps([older]).encode())
    client.get("/api/v1/updates/check")
    assert updates.Updates(app.state.store).download_target("v1.0.0") is None
    missing = release_entry(with_checksum=False)
    monkeypatch.setattr(updates, "_read", lambda _url: json.dumps([missing]).encode())
    client.get("/api/v1/updates/check")
    assert updates.Updates(app.state.store).download_target(TAG) is None
    odd = release_entry(name="other.exe")
    monkeypatch.setattr(updates, "_read", lambda _url: json.dumps([odd]).encode())
    client.get("/api/v1/updates/check")
    assert updates.Updates(app.state.store).download_target(TAG) is None
    assert service.snapshot()["phase"] == "idle"


@pytest.mark.parametrize(
    "url",
    [
        "http://github.com/pengd215/BackdropCraft/releases/download/v2.0.0/x.exe",
        "https://example.org/x.exe",
        "https://user:pass@github.com/x.exe",
        "https://github.com:444/x.exe",
        "file:///C:/x.exe",
    ],
)
def test_download_urls_are_restricted(url):
    with pytest.raises(ValueError):
        update_install.check_download_url(url)
    assert update_install.check_download_url(
        "https://release-assets.githubusercontent.com/x.exe?sig=1"
    )


def test_installer_launch_command_waits_for_old_process(tmp_path, monkeypatch):
    installer = tmp_path / "BackdropCraft's Setup.exe"
    installer.write_bytes(b"x")
    command = update_install.installer_launch_command(installer, 4321)
    assert command[0] == "powershell.exe"
    assert "-EncodedCommand" in command
    if os.name == "nt":
        script = base64.b64decode(command[-1]).decode("utf-16-le")
        assert "$targetPid = 4321;" in script
        assert "Wait-Process -Id $targetPid -Timeout 30" in script
        assert "BackdropCraft''s Setup.exe" in script
        assert "Start-Process -FilePath" in script
        calls = []

        class FakePopen:
            def __init__(self, args, **kwargs):
                calls.append((args, kwargs))

        monkeypatch.setattr(update_install.subprocess, "Popen", FakePopen)
        update_install.launch_installer(installer, 4321)
        assert calls and calls[0][0] == command
        assert calls[0][1]["creationflags"] & update_install.subprocess.CREATE_NO_WINDOW
        assert calls[0][1]["stdin"] == update_install.subprocess.DEVNULL
