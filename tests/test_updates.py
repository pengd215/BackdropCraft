import json
import uuid
from concurrent.futures import ThreadPoolExecutor

import pytest
import test_worker_api as worker_fixtures
from test_preparation_api import post

from backdropcraft import updates

api = worker_fixtures.api


def release(tag, **kw):
    return dict(tag_name=tag, draft=False, prerelease=False, body="## 中文\n改进", **kw)


def asset(name, tag="v2.0.0"):
    return {
        "name": name,
        "size": 1024,
        "state": "uploaded",
        "browser_download_url": f"{updates.RELEASES}/download/{tag}/{name}",
    }


def test_local_by_default_and_replay_safe(api, monkeypatch):
    _, client = api
    monkeypatch.setattr(updates, "_read", lambda _: pytest.fail("unexpected connection"))
    snapshot = client.get("/api/v1/updates").json()
    assert snapshot["checked_at"] is None
    assert client.get("/api/v1/updates/check?automatic=true").json() == snapshot
    path = "updates/preferences"
    payload = {"automatic": True, "skipped": "v2.0.0"}
    assert post(client, path, {**payload, "automatic": 1}).status_code == 422
    assert post(client, path, {**payload, "skipped": "../"}).status_code == 422
    key = str(uuid.uuid4())
    assert post(client, path, payload, key).json() == payload
    assert post(client, path, snapshot["preferences"], key).status_code == 409
    assert post(client, path, payload, key).headers["Idempotency-Replayed"] == "true"
    assert client.get("/api/v1/updates").json()["preferences"] == payload
    client.cookies.clear()
    assert client.get("/api/v1/updates/check").status_code == 401


def test_versions_channels_assets_and_upgrade(api, monkeypatch):
    app, client = api
    monkeypatch.setattr(updates, "__version__", "1.2.0.dev5")
    installer = "BackdropCraft-Setup-2.0.0-x64.exe"
    entries = [
        release("v1.1.0"),
        release("v1.2.0.dev5"),
        release("v1.2.0.dev10"),
        release("v1.2.0"),
        release("v1.3.0-rc.2"),
        release("v2.0.0", assets=[asset(installer), asset(installer + ".sha256")]),
        {**release("v3.0.0"), "prerelease": True},
        {**release("v4.0.0"), "draft": True},
        release("v9.0.0/../../"),
        release("v9.0.0?x"),
        None,
    ]
    monkeypatch.setattr(updates, "_read", lambda _: json.dumps(entries).encode())
    result = client.get("/api/v1/updates/check").json()
    assert result["latest"] == "v2.0.0"
    assert [r["tag"] for r in result["releases"]] == [
        "v3.0.0",
        "v2.0.0",
        "v1.3.0-rc.2",
        "v1.2.0",
        "v1.2.0.dev10",
    ]
    assert [r["channel"] for r in result["releases"]] == [
        "preview",
        "stable",
        "preview",
        "stable",
        "preview",
    ]
    assert result["releases"][1]["installer"] == {"name": installer, "size": 1024}
    monkeypatch.setattr(updates, "__version__", "3.0.0")
    assert updates.Updates(app.state.store).snapshot()["releases"] == []


@pytest.mark.parametrize(
    "change",
    [
        {"browser_download_url": "https://example.org/file.exe"},
        {"state": "new"},
        {"size": -1},
        {"size": True},
        {"name": "setup.exe"},
    ],
)
def test_no_direct_download_for_unexpected_assets(change):
    name = "BackdropCraft-Setup-2.0.0-x64.exe"
    for files in ([asset(name)], [{**asset(name), **change}, asset(name + ".sha256")]):
        assert updates._parse([release("v2.0.0", assets=files)], "api")[0]["installer"] is None


def test_feed_is_unverified_and_offline_keeps_cache(api, monkeypatch):
    app, client = api
    now = [1800000000]
    monkeypatch.setattr(
        updates,
        "time",
        type("Clock", (), {"time": lambda: now[0], "monotonic": updates.time.monotonic}),
    )
    calls = []

    def read(url):
        calls.append(url)
        if url == updates.API or len(calls) > 2:
            raise TimeoutError()
        return f"""<feed xmlns="http://www.w3.org/2005/Atom">
        <entry><link href="{updates.RELEASES}/tag/v9.0.0"/>
        <content>&lt;p&gt;Fixed&lt;/p&gt;</content></entry>
        <entry><link href="https://unknown.invalid/tag/v10.0.0"/></entry></feed>""".encode()

    monkeypatch.setattr(updates, "_read", read)
    post(client, "updates/preferences", {"automatic": True, "skipped": None})
    service = app.state.updates
    with ThreadPoolExecutor(max_workers=3) as pool:
        results = list(pool.map(service.check, [True, True, True]))
    assert calls == [updates.API, updates.FEED]
    previous = results[0]
    assert previous["source"] == "feed" and previous["latest"] is None
    assert previous["releases"] == [
        {"channel": "unknown", "tag": "v9.0.0", "installer": None, "date": "", "notes": "Fixed"}
    ]
    now[0] += 86399
    assert updates.Updates(app.state.store).check(True) == previous
    now[0] += 1
    assert service.check(True) == {**previous, "offline": True}
    assert len(calls) == 4


def test_invalid_responses_never_report_up_to_date(api, monkeypatch):
    _, client = api
    monkeypatch.setattr(updates, "_read", lambda _: b"<html>error</html>")
    result = client.get("/api/v1/updates/check").json()
    assert result["offline"] and result["checked_at"] is None
