import hashlib
import io
import sqlite3
import uuid
from dataclasses import replace

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from backdropcraft.app import create_app
from backdropcraft.config import Settings
from backdropcraft.security import COOKIE_NAME

ORIGIN = "http://127.0.0.1:8765"


def image_bytes(color="red", size=(12, 8)):
    with Image.new("RGBA", size, color) as image:
        stream = io.BytesIO()
        image.save(stream, "PNG")
        return stream.getvalue()


def authorize(app, client):
    token = app.state.sessions.issue_bootstrap()
    response = client.post(
        "/api/v1/session/exchange", headers={"Origin": ORIGIN}, json={"bootstrap_token": token}
    )
    assert response.status_code == 200
    client.headers.update({"Origin": ORIGIN, "X-CSRF-Token": response.json()["csrf_token"]})
    return response


@pytest.fixture
def settings(tmp_path):
    return Settings(data_dir=tmp_path / "runtime")


@pytest.fixture
def api(settings):
    app = create_app(settings)
    with TestClient(app, base_url=ORIGIN) as client:
        authorize(app, client)
        yield app, client


def post_file(client, endpoint="uploads", data=None, name="商品.png", key=None, role=None):
    return client.post(
        f"/api/v1/{endpoint}",
        headers={"Idempotency-Key": key or str(uuid.uuid4())},
        files={"file": (name, image_bytes() if data is None else data, "image/png")},
        data={"role": role} if role else None,
    )


def test_health_is_public_but_everything_else_is_protected(settings):
    with TestClient(create_app(settings), base_url=ORIGIN) as client:
        health = client.get("/api/v1/health")
        assert health.json() == {"status": "ok", "api_version": "v1"}
        assert health.headers["X-Request-ID"].startswith("req_")
        assert health.headers["cache-control"] == "no-store"
        for route in ["session", "capabilities", "assets/unknown", "media/unknown"]:
            assert client.get(f"/api/v1/{route}").status_code == 401
        assert client.get("/api/v1/health", headers={"Host": "evil.test"}).status_code == 403
        assert (
            client.get("/api/v1/health", headers={"Origin": "https://evil.test"}).status_code == 403
        )
        assert (
            client.get("/api/v1/health", headers={"Sec-Fetch-Site": "cross-site"}).status_code
            == 403
        )


def test_exchange_is_single_use_and_cookie_is_http_only(settings):
    app = create_app(settings)
    with TestClient(app, base_url=ORIGIN) as client:
        token = app.state.sessions.issue_bootstrap()
        payload = {"bootstrap_token": token}
        assert client.post("/api/v1/session/exchange", json=payload).status_code == 403
        response = client.post("/api/v1/session/exchange", json=payload, headers={"Origin": ORIGIN})
        cookie = response.headers["set-cookie"]
        assert "HttpOnly" in cookie and "SameSite=strict" in cookie and "Path=/" in cookie
        assert "Domain=" not in cookie
        assert client.get("/api/v1/session").json() == response.json()
        repeated = client.post("/api/v1/session/exchange", json=payload, headers={"Origin": ORIGIN})
        assert repeated.status_code == 401
        assert repeated.json()["error"]["code"] == "BOOTSTRAP_INVALID"


def test_expired_tokens_and_sessions_are_refused(settings, monkeypatch):
    from backdropcraft import security

    now = security.time.time()
    app = create_app(settings)
    with TestClient(app, base_url=ORIGIN) as client:
        token = app.state.sessions.issue_bootstrap()
        monkeypatch.setattr(security.time, "time", lambda: now + 301)
        response = client.post(
            "/api/v1/session/exchange", headers={"Origin": ORIGIN}, json={"bootstrap_token": token}
        )
        assert response.status_code == 401
        authorize(app, client)
        monkeypatch.setattr(security.time, "time", lambda: now + 301 + 86401)
        assert client.get("/api/v1/session").status_code == 401


def test_capabilities_do_not_pretend_model_or_worker_is_ready(api):
    _, client = api
    data = client.get("/api/v1/capabilities").json()
    assert data["runtime"]["model_ready"] is False
    assert data["runtime"]["worker_ready"] is False
    assert data["runtime"]["model_id"] is None
    assert data["features"] == {"cancel": True, "retry": True, "incremental_skip": False}
    for route in ["/docs", "/openapi.json"]:
        assert client.get(route).status_code == 404
    assert client.get("/api/v1/jobs").status_code == 200
    assert client.get("/api/v1/scans").status_code == 405


def test_errors_never_echo_tokens_or_pydantic_input(api):
    _, client = api
    response = client.post(
        "/api/v1/session/exchange", json={"bootstrap_token": 123, "secret": "private"}
    )
    assert response.status_code == 422
    assert set(response.json()) == {"error"}
    assert "private" not in response.text
    assert "input" not in response.text
    assert response.json()["error"]["request_id"] == response.headers["X-Request-ID"]
    malformed = client.post(
        "/api/v1/session/exchange", content="{", headers={"Content-Type": "application/json"}
    )
    assert malformed.status_code == 400


def test_csrf_and_idempotency_are_required(api):
    _, client = api
    client.headers.pop("X-CSRF-Token")
    assert post_file(client).status_code == 403
    client.headers["X-CSRF-Token"] = client.get("/api/v1/session").json()["csrf_token"]
    response = client.post("/api/v1/uploads", files={"file": ("a.png", image_bytes())})
    assert response.status_code == 422
    assert post_file(client, key="not-a-uuid").status_code == 422


def test_upload_persists_original_and_authenticated_thumbnail(api, settings):
    _, client = api
    source = image_bytes()
    response = post_file(client, data=source, name="C:\\private\\商品.png")
    assert response.status_code == 201
    body = response.json()
    assert body["original_name"] == "商品.png"
    assert (body["width"], body["height"]) == (12, 8)
    assert body["content_sha256"] == hashlib.sha256(source).hexdigest()
    assert (settings.data_dir / "inputs" / f"{body['upload_id']}.source").read_bytes() == source
    media_url = f"/api/v1/media/{body['thumbnail_media_id']}"
    media = client.get(media_url)
    assert media.status_code == 200
    assert media.headers["content-type"] == "image/png"
    with Image.open(io.BytesIO(media.content)) as thumb:
        assert thumb.size == (12, 8)
    assert client.get(media_url + "?download=true").status_code == 422
    client.cookies.clear()
    assert client.get(media_url).status_code == 401


def test_same_submission_replays_and_different_payload_conflicts(api):
    _, client = api
    key = str(uuid.uuid4())
    first = post_file(client, key=key)
    second = post_file(client, key=key)
    assert first.json() == second.json()
    assert first.headers["X-Request-ID"] != second.headers["X-Request-ID"]
    assert second.headers["Idempotency-Replayed"] == "true"
    assert post_file(client, key=key, data=image_bytes("blue")).status_code == 409
    assert post_file(client, key=key, name="another.png").status_code == 409
    assert post_file(client).json()["upload_id"] != first.json()["upload_id"]


def test_rejected_input_does_not_consume_key(api):
    _, client = api
    key = str(uuid.uuid4())
    bad = post_file(client, key=key, data=b"not an image")
    assert bad.status_code in {415, 422}
    assert post_file(client, key=key).status_code == 201


def test_multiple_files_and_extra_fields_are_rejected(api):
    _, client = api
    headers = {"Idempotency-Key": str(uuid.uuid4())}
    response = client.post(
        "/api/v1/uploads",
        headers=headers,
        files=[("file", ("a.png", image_bytes())), ("file", ("b.png", image_bytes()))],
    )
    assert response.status_code == 400
    assert "error" in response.json()
    response = client.post(
        "/api/v1/uploads",
        headers=headers,
        data={"path": "C:\\private"},
        files={"file": ("a.png", image_bytes())},
    )
    assert response.status_code == 422


def test_material_is_immutable_and_cannot_be_queried_as_upload(api):
    _, client = api
    asset = post_file(client, endpoint="assets", role="logo").json()
    assert asset["role"] == "logo"
    assert asset["has_alpha"] is False
    assert client.get(f"/api/v1/assets/{asset['asset_id']}").json() == asset
    upload = post_file(client).json()
    assert client.get(f"/api/v1/assets/{upload['upload_id']}").status_code == 404
    assert post_file(client, endpoint="assets", role="other").status_code == 422


def test_import_copies_source_and_replays_without_rereading(api, tmp_path):
    _, client = api
    path = tmp_path / "标识.png"
    data = image_bytes()
    path.write_bytes(data)
    key = str(uuid.uuid4())
    payload = {"role": "background", "path": str(path)}
    first = client.post("/api/v1/assets/import", json=payload, headers={"Idempotency-Key": key})
    assert first.status_code == 201
    path.unlink()
    second = client.post("/api/v1/assets/import", json=payload, headers={"Idempotency-Key": key})
    assert second.json() == first.json()
    assert second.headers["Idempotency-Replayed"] == "true"
    assert client.get(f"/api/v1/media/{first.json()['thumbnail_media_id']}").status_code == 200


def test_validation_and_unsafe_import(api):
    _, client = api
    for payload in [
        {"role": "logo", "path": "../private.png"},
        {"role": "logo", "path": 42},
        {"role": "logo", "path": "image.png", "unexpected": True},
    ]:
        response = client.post(
            "/api/v1/assets/import", json=payload, headers={"Idempotency-Key": str(uuid.uuid4())}
        )
        assert response.status_code == 422
        assert "error" in response.json()


def test_persistent_replay_survives_restart_but_session_does_not(settings):
    first_app = create_app(settings)
    key = str(uuid.uuid4())
    with TestClient(first_app, base_url=ORIGIN) as client:
        authorize(first_app, client)
        first = post_file(client, key=key)
        cookie = client.cookies.get(COOKIE_NAME)
    second_app = create_app(settings)
    with TestClient(second_app, base_url=ORIGIN) as client:
        client.cookies.set(COOKIE_NAME, cookie)
        assert client.get("/api/v1/session").status_code == 401
        client.cookies.clear()
        authorize(second_app, client)
        second = post_file(client, key=key)
        assert second.json() == first.json()
        assert second.headers["Idempotency-Replayed"] == "true"


def test_database_failure_removes_only_new_input_files(api, settings, monkeypatch):
    from backdropcraft import storage

    _, client = api
    previous = post_file(client).json()
    retained = set((settings.data_dir / "inputs").iterdir())
    with sqlite3.connect(settings.data_dir / "backdropcraft.sqlite3") as connection:
        connection.execute(
            "CREATE TRIGGER reject_resource BEFORE INSERT ON resources BEGIN SELECT RAISE(ABORT, 'test failure'); END"
        )
    with pytest.raises(storage.sqlite3.IntegrityError):
        post_file(client)
    assert set((settings.data_dir / "inputs").iterdir()) == retained
    assert client.get(f"/api/v1/media/{previous['thumbnail_media_id']}").status_code == 200
    with sqlite3.connect(settings.data_dir / "backdropcraft.sqlite3") as connection:
        assert connection.execute("SELECT count(*) FROM resources").fetchone()[0] == 1
        assert connection.execute("SELECT count(*) FROM idempotency").fetchone()[0] == 1


def test_replay_uses_a_new_session_without_creating_another_resource(api, settings):
    app, client = api
    key = str(uuid.uuid4())
    first = post_file(client, key=key)
    client.cookies.clear()
    authorize(app, client)
    second = post_file(client, key=key)
    assert second.json() == first.json()
    assert second.headers["Idempotency-Replayed"] == "true"
    with sqlite3.connect(settings.data_dir / "backdropcraft.sqlite3") as connection:
        assert connection.execute("SELECT count(*) FROM resources").fetchone()[0] == 1


def test_missing_or_changed_preview_does_not_delete_metadata(api, settings):
    _, client = api
    asset = post_file(client, endpoint="assets", role="watermark").json()
    path = settings.data_dir / "inputs" / f"{asset['thumbnail_media_id']}.png"
    path.write_bytes(b"changed")
    assert client.get(f"/api/v1/media/{asset['thumbnail_media_id']}").status_code == 410
    path.unlink()
    assert client.get(f"/api/v1/media/{asset['thumbnail_media_id']}").status_code == 410
    assert client.get(f"/api/v1/assets/{asset['asset_id']}").status_code == 200


def test_limits_are_enforced_for_file_and_request(settings):
    limited = replace(settings, upload_bytes=32)
    app = create_app(limited)
    with TestClient(app, base_url=ORIGIN) as client:
        authorize(app, client)
        assert post_file(client).status_code == 413
        too_large = client.post(
            "/api/v1/uploads", content=b"x" * 70000, headers={"Idempotency-Key": str(uuid.uuid4())}
        )
        assert too_large.status_code == 413
        with sqlite3.connect(settings.data_dir / "backdropcraft.sqlite3") as connection:
            assert connection.execute("SELECT count(*) FROM resources").fetchone()[0] == 0


def test_failed_file_write_rolls_back_database(api, settings, monkeypatch):
    from backdropcraft import storage

    _, client = api

    def fail_fsync(_):
        raise OSError("disk full")

    monkeypatch.setattr(storage.os, "fsync", fail_fsync)
    with pytest.raises(OSError, match="disk full"):
        post_file(client)
    assert list((settings.data_dir / "inputs").iterdir()) == []
    with sqlite3.connect(settings.data_dir / "backdropcraft.sqlite3") as connection:
        assert connection.execute("SELECT count(*) FROM resources").fetchone()[0] == 0
        assert connection.execute("SELECT count(*) FROM idempotency").fetchone()[0] == 0


def preset_body():
    return {
        "name": "浅蓝主图",
        "globals": {
            "background": {"kind": "solid", "color": "#DFE9F4"},
            "logo": None,
            "watermark": None,
        },
        "ratio": "4:3",
    }


def test_presets_persist_replay_and_remove_without_storing_paths(api, settings):
    from backdropcraft.storage import Store

    _, client = api
    key = {"Idempotency-Key": str(uuid.uuid4())}
    payload = preset_body()
    path = "/api/v1/presets"
    assert client.post(path, json=payload).status_code == 422
    saved = client.post(path, json=payload, headers=key).json()
    assert saved == {**payload, "id": saved["id"]}
    assert client.post(path, json=payload, headers=key).json() == saved
    assert client.get(path).json() == Store(settings).presets() == [saved]
    assert (
        client.post(path, json=payload, headers={"Idempotency-Key": str(uuid.uuid4())}).status_code
        == 409
    )
    assert client.post(path, json={**payload, "name": "new"}, headers=key).status_code == 409
    for invalid in ({"output_root": "x"}, {"name": "  "}, {"ratio": "unknown"}):
        assert client.post(path, json={**payload, **invalid}, headers=key).status_code == 422
    remove = f"{path}/{saved['id']}/remove"
    for _ in range(2):
        assert client.post(remove, headers=key, json={}).status_code == 200
    assert client.get(path).json() == []
    assert client.post(path, json=payload, headers=key).json() == saved
    assert client.get(path).json() == []


def test_preset_binds_assets_by_role_only_until_last_reference_removed(api):
    app, client = api
    asset = post_file(client, "assets", role="logo").json()["asset_id"]
    body = preset_body()
    path = "/api/v1/presets"

    def save():
        return client.post(path, json=body, headers={"Idempotency-Key": str(uuid.uuid4())})

    body["globals"]["watermark"] = {"asset_id": asset}
    assert save().status_code == 422
    body["globals"]["logo"] = body["globals"]["watermark"]
    body["globals"]["watermark"] = None
    first = save().json()
    body["name"] = "方案二"
    second = save().json()
    with app.state.store.connect() as conn:
        conn.execute(
            "UPDATE resources SET metadata=json_set(metadata,'$.expires_at','2001-01-01T00:00:00Z') WHERE id=?",
            (asset,),
        )
    for item in (first, second):
        assert client.get("/api/v1/assets/" + asset).json()["expires_at"] is None
        assert client.post(
            path + "/" + item["id"] + "/remove", headers={"Idempotency-Key": str(uuid.uuid4())}
        ).is_success
    assert save().status_code == 410
    assert app.state.store.read_resource(asset)
