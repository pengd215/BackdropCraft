from __future__ import annotations

from io import BytesIO

import test_worker_api as worker_fixtures
from PIL import Image
from test_api import image_bytes, post_file
from test_preparation_api import completed, plan_payload, post

from backdropcraft.preview import first_preview_item

api = worker_fixtures.api


class FakeSession:
    def prepare(self):
        pass

    def cutout(self, image):
        return image.copy()


def test_first_preview_item_skips_unprocessable_entries():
    items = [
        {"item_id": "a", "preflight_error": {"code": "INVALID_IMAGE"}},
        {"item_id": "b", "existing": "verified"},
        {"item_id": "c", "existing": "protected"},
        {"item_id": "d", "existing": "new"},
    ]
    assert first_preview_item({"items": items})["item_id"] == "d"
    assert first_preview_item({"items": items[:3]}) is None


def test_brightness_preview_uses_first_product_and_caches_the_cutout(api, tmp_path, monkeypatch):
    app, client = api
    upload = post_file(client, data=image_bytes((120, 120, 120))).json()
    payload = plan_payload(tmp_path, {"kind": "single", "upload_id": upload["upload_id"]})
    payload["brightness"] = 100
    plan = completed(app, client, post(client, "plans", payload))
    assert plan["status"] == "ready", plan

    session = FakeSession()
    monkeypatch.setattr(app.state.preview, "_session_for", lambda: session)
    base = f"/api/v1/plans/{plan['plan_id']}/brightness-preview"

    normal = client.get(base, params={"brightness": 100})
    assert normal.status_code == 200, normal.text
    assert normal.headers["content-type"] == "image/png"
    cache = app.state.preview._cache
    assert cache is not None
    with Image.open(BytesIO(normal.content)) as image:
        assert image.getpixel((image.width // 2, image.height // 2)) == (120, 120, 120, 255)

    bright = client.get(base, params={"brightness": 200})
    assert bright.status_code == 200, bright.text
    assert app.state.preview._cache is cache
    with Image.open(BytesIO(bright.content)) as image:
        assert image.getpixel((image.width // 2, image.height // 2)) == (240, 240, 240, 255)

    invalid = client.get(base, params={"brightness": 49})
    assert invalid.status_code == 422
    assert invalid.json()["error"]["code"] == "VALIDATION_ERROR"


def test_preview_rejects_consumed_or_unknown_plans(api, tmp_path, monkeypatch):
    app, client = api
    monkeypatch.setattr(app.state.preview, "_session_for", lambda: FakeSession())
    missing = client.get("/api/v1/plans/pln_missing/brightness-preview", params={"brightness": 100})
    assert missing.status_code == 404
    assert missing.json()["error"]["code"] == "NOT_FOUND"
