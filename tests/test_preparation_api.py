import json
import threading
import uuid
from concurrent.futures import wait

import pytest
from fastapi.testclient import TestClient
from test_api import ORIGIN, authorize, image_bytes, post_file

from backdropcraft import preparation
from backdropcraft.app import create_app
from backdropcraft.config import Settings
from backdropcraft.errors import AppError
from backdropcraft.storage import device_for_storage, device_from_storage


@pytest.fixture
def settings(tmp_path):
    return Settings(data_dir=tmp_path / "runtime")


@pytest.fixture
def api(settings):
    app = create_app(settings)
    with TestClient(app, base_url=ORIGIN) as client:
        authorize(app, client)
        yield app, client


def post(client, route, payload, key=None):
    return client.post(
        f"/api/v1/{route}", json=payload, headers={"Idempotency-Key": key or str(uuid.uuid4())}
    )


def completed(app, client, response):
    assert response.status_code == 202, response.text
    service = app.state.preparation
    with service._lock:
        futures = list(service._futures)
    _, pending = wait(futures, timeout=10)
    assert not pending
    return client.get(response.headers["Location"]).json()


def folder(tmp_path):
    root = tmp_path / "商品 原图"
    root.mkdir()
    for name in ["10.png", "2.png", "1.png"]:
        (root / name).write_bytes(image_bytes())
    (root / "系列").mkdir()
    (root / "系列" / "子目录").mkdir()
    (root / "系列" / "a.png").write_bytes(image_bytes("green"))
    (root / "系列" / "子目录" / "b.png").write_bytes(image_bytes("blue"))
    return root


def plan_payload(tmp_path, source):
    return {
        "source": source,
        "output_root": str(tmp_path / "成品"),
        "material_mode": "uniform",
        "globals": {
            "background": {"kind": "solid", "color": "#FFFFFF"},
            "logo": None,
            "watermark": None,
        },
        "overrides": [],
        "ratio": "4:3",
        "output_format": "png",
        "skip_policy": "never",
        "expected_capabilities_revision": 1,
    }


def set_metadata(store, resource_id, **fields):
    with store.connect() as connection:
        row = connection.execute(
            "SELECT metadata FROM preparations WHERE id = ?", (resource_id,)
        ).fetchone()
        data = json.loads(row["metadata"])
        data.update(fields)
        connection.execute(
            "UPDATE preparations SET metadata = ? WHERE id = ?", (json.dumps(data), resource_id)
        )


def test_scan_persists_natural_manifest_and_bound_cursors(api, tmp_path):
    app, client = api
    root = folder(tmp_path)
    (root / "notes.txt").write_text("not a candidate")
    key = str(uuid.uuid4())
    response = post(client, "scans", {"input_root": str(root)}, key)
    assert response.json()["status"] == "queued"
    assert response.json()["total_images"] is None
    scan = completed(app, client, response)
    assert scan["status"] == "completed" and scan["total_images"] == 5
    assert scan["directory_count"] == 3 and scan["ignored_non_images"] == 1
    url = response.headers["Location"]
    first = client.get(url + "/items", params={"limit": 2}).json()
    assert [item["relative_path"] for item in first["items"]] == ["1.png", "2.png"]
    assert first["total"] == 5 and first["revision"] == scan["revision"]
    second = client.get(
        url + "/items", params={"limit": 200, "cursor": first["next_cursor"]}
    ).json()
    assert [item["sequence"] for item in second["items"]] == [3, 4, 5]
    assert second["next_cursor"] is None
    assert (
        client.get(
            url + "/items", params={"cursor": first["next_cursor"], "directory": "系列"}
        ).status_code
        == 400
    )
    assert (
        client.get(url + "/directories", params={"cursor": first["next_cursor"]}).status_code == 400
    )
    assert client.get(url + "/items", params={"cursor": "malformed"}).status_code == 400
    assert client.get(url + "/items", params={"directory": "系列"}).json()["total"] == 1
    assert (
        client.get(
            url + "/items", params={"directory": "系列", "include_descendants": "true"}
        ).json()["total"]
        == 2
    )
    assert (
        client.get(url + "/items", params={"directory": ".", "include_descendants": "true"}).json()[
            "total"
        ]
        == 5
    )
    assert (
        client.get(url + "/directories", params={"parent_path": "."}).json()["items"][0][
            "relative_path"
        ]
        == "系列"
    )
    replay = post(client, "scans", {"input_root": str(root)}, key)
    assert replay.json() == response.json() and replay.headers["Idempotency-Replayed"] == "true"
    assert post(client, "scans", {"input_root": str(tmp_path)}, key).status_code == 409


@pytest.mark.parametrize(
    "query",
    [
        "limit=0",
        "limit=201",
        "limit=true",
        "limit=1&limit=2",
        "unknown=1",
        "directory=../x",
        "directory=a%5Cb",
        "include_descendants=false",
        "include_descendants=1&directory=.",
    ],
)
def test_list_query_validation(api, tmp_path, query):
    app, client = api
    response = post(client, "scans", {"input_root": str(folder(tmp_path))})
    completed(app, client, response)
    assert client.get(response.headers["Location"] + "/items?" + query).status_code == 422


def test_scan_executor_is_async_bounded_and_rejections_do_not_consume_key(
    api, tmp_path, monkeypatch
):
    app, client = api
    started, release = threading.Event(), threading.Event()
    original = preparation.scan_directory

    def blocked(*args, **kwargs):
        started.set()
        assert release.wait(10)
        return original(*args, **kwargs)

    monkeypatch.setattr(preparation, "scan_directory", blocked)
    monkeypatch.setattr(preparation, "MAX_PREPARATIONS", 2)
    payload = {"input_root": str(folder(tmp_path))}
    try:
        first = post(client, "scans", payload)
        assert first.status_code == 202 and started.wait(5)
        running = client.get(first.headers["Location"]).json()
        assert running["status"] == "scanning" and running["total_images"] is None
        assert client.get(first.headers["Location"] + "/items").status_code == 409
        assert client.get("/api/v1/health").status_code == 200
        assert post_file(client).status_code == 201
        second_key = str(uuid.uuid4())
        second = post(client, "scans", payload, second_key)
        assert client.get(second.headers["Location"]).json()["status"] == "queued"
        assert post(client, "scans", payload, second_key).headers["Idempotency-Replayed"] == "true"
        retry_key = str(uuid.uuid4())
        rejected = post(client, "scans", payload, retry_key)
        assert rejected.status_code == 429 and rejected.headers["Retry-After"] == "1"
    finally:
        release.set()
    completed(app, client, second)
    assert (
        completed(app, client, post(client, "scans", payload, retry_key))["status"] == "completed"
    )


def test_scan_failure_does_not_expose_partial_manifest(api, tmp_path, monkeypatch):
    app, client = api

    def fail(*args, **kwargs):
        kwargs["on_progress"]({"discovered_images": 1, "current_directory": "."})
        raise AppError("SCAN_INCOMPLETE", "无法读取目录。")

    monkeypatch.setattr(preparation, "scan_directory", fail)
    response = post(client, "scans", {"input_root": str(tmp_path)})
    scan = completed(app, client, response)
    assert scan["status"] == "failed" and scan["total_images"] is None
    assert scan["error"]["code"] == "SCAN_INCOMPLETE"
    assert scan["error"]["request_id"] == response.headers["X-Request-ID"]
    assert client.get(response.headers["Location"] + "/directories").status_code == 409


def test_folder_plan_resolves_rules_and_reports_truthful_blockers(api, tmp_path):
    app, client = api
    root = folder(tmp_path)
    (root / "broken.png").write_bytes(b"broken image")
    scan = completed(app, client, post(client, "scans", {"input_root": str(root)}))
    payload = plan_payload(tmp_path, {"kind": "folder", "scan_id": scan["scan_id"]})
    payload["material_mode"] = "per_directory"
    payload["overrides"] = [
        {
            "relative_path": "系列",
            "background": {"mode": "set", "value": {"kind": "solid", "color": "#0000FF"}},
        }
    ]
    key = str(uuid.uuid4())
    response = post(client, "plans", payload, key)
    result = completed(app, client, response)
    assert result["status"] == "invalid"
    assert result["summary"]["total_items"] == 6
    assert result["summary"]["preflight_failed_items"] == 1
    assert result["snapshot"]["model_id"] is None
    url = response.headers["Location"]
    issues = client.get(url + "/issues").json()
    codes = {item["code"] for item in issues["items"]}
    assert {"MODEL_NOT_READY", "WORKER_NOT_READY", "INVALID_IMAGE"} <= codes
    assert (
        client.get(url + "/issues", params={"severity": "blocking"}).json()["total"]
        == result["issue_counts"]["blocking"]
    )
    directories = client.get(url + "/directories").json()["items"]
    child = next(item for item in directories if item["relative_path"] == "系列/子目录")
    assert child["effective"]["background"]["color"] == "#0000FF"
    assert child["inherited_from"]["background"] == "系列"
    assert not (tmp_path / "成品").exists()
    assert post(client, "plans", payload, key).json() == response.json()
    assert post(client, "plans", {**payload, "ratio": "original"}, key).status_code == 409
    with app.state.store.connect() as connection:
        frozen = json.loads(
            connection.execute(
                "SELECT result FROM preparations WHERE id = ?", (result["plan_id"],)
            ).fetchone()["result"]
        )
    assert len(frozen["items"]) == 6
    assert frozen["items"][0]["content_sha256"]


def test_device_identity_above_signed_64_round_trips_instead_of_overflowing(api):
    app, _ = api
    huge_device = (1 << 64) - 1
    metadata = app.state.store.save_input(
        image_bytes("yellow"),
        "logo.png",
        "logo",
        "scope_signed_64_device",
        None,
        {"device": huge_device, "inode": 7},
    )[1]
    with app.state.store.connect() as connection:
        row = connection.execute(
            "SELECT device, inode FROM resource_sources WHERE resource_id = ?",
            (metadata["asset_id"],),
        ).fetchone()
    assert device_for_storage(huge_device) == row["device"] < 0
    assert device_from_storage(row["device"]) == huge_device
    assert int(row["inode"]) == 7


def test_import_identity_and_hash_exclusion_and_opaque_warning(api, tmp_path):
    app, client = api
    root = folder(tmp_path)
    logo = root / "品牌.png"
    logo.write_bytes(image_bytes("yellow"))
    imported = post(client, "assets/import", {"role": "logo", "path": str(logo)})
    assert imported.status_code == 201
    asset_id = imported.json()["asset_id"]
    assert "source_identity" not in imported.json()
    with app.state.store.connect() as connection:
        assert connection.execute(
            "SELECT * FROM resource_sources WHERE resource_id = ?", (asset_id,)
        ).fetchone()
    (root / "品牌副本.png").write_bytes(logo.read_bytes())
    logo.write_bytes(image_bytes("purple"))
    scan = completed(app, client, post(client, "scans", {"input_root": str(root)}))
    payload = plan_payload(tmp_path, {"kind": "folder", "scan_id": scan["scan_id"]})
    payload["globals"]["logo"] = {"asset_id": asset_id}
    response = post(client, "plans", payload)
    result = completed(app, client, response)
    assert result["summary"]["excluded_asset_count"] == 2
    assert result["summary"]["total_items"] == 5
    issues = client.get(response.headers["Location"] + "/issues").json()["items"]
    assert sum(item["code"] == "ASSET_EXCLUDED" for item in issues) == 2
    assert any(item["code"] == "OPAQUE_OVERLAY" for item in issues)
    assert (
        client.get(response.headers["Location"] + "/directories").json()["items"][0][
            "subtree_item_count"
        ]
        == 5
    )


def test_single_plan_and_resource_role_expiry_validation(api, tmp_path):
    app, client = api
    upload = post_file(client).json()
    payload = plan_payload(tmp_path, {"kind": "single", "upload_id": upload["upload_id"]})
    assert completed(app, client, post(client, "plans", payload))["summary"]["total_items"] == 1
    logo = post_file(client, "assets", role="logo").json()
    payload["globals"]["background"] = {"kind": "image", "asset_id": logo["asset_id"]}
    assert post(client, "plans", payload).json()["error"]["code"] == "ASSET_ROLE_MISMATCH"
    payload["globals"]["background"] = {"kind": "solid", "color": "#FFFFFF"}
    key = str(uuid.uuid4())
    with app.state.store.connect() as connection:
        upload["expires_at"] = "2000-01-01T00:00:00Z"
        connection.execute(
            "UPDATE resources SET metadata = ? WHERE id = ?",
            (json.dumps(upload), upload["upload_id"]),
        )
    assert post(client, "plans", payload, key).status_code == 410
    with app.state.store.connect() as connection:
        upload["expires_at"] = "2999-01-01T00:00:00Z"
        connection.execute(
            "UPDATE resources SET metadata = ? WHERE id = ?",
            (json.dumps(upload), upload["upload_id"]),
        )
    assert post(client, "plans", payload, key).status_code == 202


def test_scan_expiry_not_ready_and_capability_version(api, tmp_path):
    app, client = api
    scan = completed(app, client, post(client, "scans", {"input_root": str(folder(tmp_path))}))
    payload = plan_payload(tmp_path, {"kind": "folder", "scan_id": scan["scan_id"]})
    assert (
        post(client, "plans", {**payload, "expected_capabilities_revision": 2}).status_code == 409
    )
    set_metadata(app.state.store, scan["scan_id"], expires_at="2000-01-01T00:00:00Z")
    assert post(client, "plans", payload).status_code == 410
    assert client.get(f"/api/v1/scans/{scan['scan_id']}/items").status_code == 200
    set_metadata(app.state.store, scan["scan_id"], status="failed")
    assert post(client, "plans", payload).json()["error"]["code"] == "SCAN_NOT_READY"


def test_plan_reference_protection_and_ready_expiry(api, tmp_path, monkeypatch):
    app, client = api
    original = preparation.capabilities

    def installed(settings):
        data = original(settings)
        data["runtime"].update(
            model_ready=True,
            worker_ready=True,
            model_id="test-only",
            model_digest="a" * 64,
            blocking_reasons=[],
        )
        return data

    monkeypatch.setattr(
        app.state.preparation, "runtime", lambda: installed(app.state.store.settings)["runtime"]
    )
    upload = post_file(client).json()
    asset = post_file(client, "assets", role="logo").json()
    payload = plan_payload(tmp_path, {"kind": "single", "upload_id": upload["upload_id"]})
    payload["globals"]["logo"] = {"asset_id": asset["asset_id"]}
    response = post(client, "plans", payload)
    plan = completed(app, client, response)
    assert plan["status"] == "ready"
    assert client.get(f"/api/v1/assets/{asset['asset_id']}").json()["expires_at"] is None
    set_metadata(app.state.store, plan["plan_id"], expires_at="2000-01-01T00:00:00Z")
    expired = client.get(response.headers["Location"]).json()
    assert expired["status"] == "expired" and expired["revision"] > plan["revision"]
    assert client.get(response.headers["Location"] + "/directories").status_code == 200
    assert (
        client.get(f"/api/v1/assets/{asset['asset_id']}").json()["expires_at"]
        == asset["expires_at"]
    )


def test_persisted_replay_and_interrupted_recovery(settings, tmp_path):
    root = folder(tmp_path)
    scan_key, plan_key = str(uuid.uuid4()), str(uuid.uuid4())
    app = create_app(settings)
    with TestClient(app, base_url=ORIGIN) as client:
        authorize(app, client)
        accepted = post(client, "scans", {"input_root": str(root)}, scan_key)
        scan = completed(app, client, accepted)
        payload = plan_payload(tmp_path, {"kind": "folder", "scan_id": scan["scan_id"]})
        plan_response = post(client, "plans", payload, plan_key)
        plan = completed(app, client, plan_response)
        cursor = client.get(accepted.headers["Location"] + "/items?limit=1").json()["next_cursor"]
    restarted = create_app(settings)
    with TestClient(restarted, base_url=ORIGIN) as client:
        authorize(restarted, client)
        assert (
            client.get(accepted.headers["Location"] + "/items", params={"cursor": cursor}).json()[
                "total"
            ]
            == 5
        )
        assert post(client, "plans", payload, plan_key).json() == plan_response.json()
        assert client.get(plan_response.headers["Location"]).json() == plan
    set_metadata(app.state.store, scan["scan_id"], status="scanning")
    set_metadata(app.state.store, plan["plan_id"], status="queued")
    with TestClient(create_app(settings), base_url=ORIGIN) as client:
        authorize(client.app, client)
        for response, code in [(accepted, "SCAN_INTERRUPTED"), (plan_response, "PLAN_INTERRUPTED")]:
            failed = client.get(response.headers["Location"]).json()
            assert failed["status"] == "failed" and failed["error"]["code"] == code
        assert post(client, "scans", {"input_root": str(root)}, scan_key).json() == accepted.json()
        assert post(client, "plans", payload, plan_key).json() == plan_response.json()


def test_new_endpoints_require_session_csrf_and_strict_fields(api, tmp_path):
    app, client = api
    for payload in [{"input_root": str(tmp_path), "extra": 1}, {"input_root": 123}, {}]:
        assert post(client, "scans", payload).status_code == 422
    assert post(client, "scans", {"input_root": "relative"}).status_code == 422
    response = post(client, "scans", {"input_root": str(tmp_path)})
    completed(app, client, response)
    client.headers.pop("X-CSRF-Token")
    assert post(client, "scans", {"input_root": str(tmp_path)}).status_code == 403
    assert post(client, "plans", {}).status_code == 403
    client.cookies.clear()
    for path in [
        response.headers["Location"],
        response.headers["Location"] + "/items",
        "/api/v1/plans/missing",
        "/api/v1/plans/missing/issues",
    ]:
        assert client.get(path).status_code == 401


def test_atomic_acceptance_failure_does_not_enqueue_or_consume_key(settings, tmp_path):
    app = create_app(settings)
    with TestClient(app, base_url=ORIGIN, raise_server_exceptions=False) as client:
        authorize(app, client)
        key = str(uuid.uuid4())
        payload = {"input_root": str(folder(tmp_path))}
        with app.state.store.connect() as connection:
            connection.executescript("""
                CREATE TRIGGER reject_acceptance BEFORE INSERT ON idempotency
                BEGIN SELECT RAISE(ABORT, 'simulated failure'); END;
            """)
        failed = post(client, "scans", payload, key)
        assert failed.status_code == 500
        assert "simulated failure" not in failed.text
        with app.state.store.connect() as connection:
            assert connection.execute("SELECT COUNT(*) FROM preparations").fetchone()[0] == 0
            assert connection.execute("SELECT COUNT(*) FROM idempotency").fetchone()[0] == 0
            connection.execute("DROP TRIGGER reject_acceptance")
        assert not app.state.preparation._futures
        assert completed(app, client, post(client, "scans", payload, key))["status"] == "completed"


def test_preparing_plan_protects_resources_and_does_not_block_reads(api, tmp_path, monkeypatch):
    app, client = api
    upload = post_file(client).json()
    asset = post_file(client, "assets", role="logo").json()
    payload = plan_payload(tmp_path, {"kind": "single", "upload_id": upload["upload_id"]})
    payload["globals"]["logo"] = {"asset_id": asset["asset_id"]}
    started, release = threading.Event(), threading.Event()
    original = preparation.build_plan

    def blocked(*args, **kwargs):
        started.set()
        assert release.wait(10)
        return original(*args, **kwargs)

    monkeypatch.setattr(preparation, "build_plan", blocked)
    try:
        response = post(client, "plans", payload)
        assert response.status_code == 202 and started.wait(5)
        assert client.get(response.headers["Location"]).json()["status"] == "preparing"
        assert client.get(response.headers["Location"] + "/directories").status_code == 409
        assert client.get(response.headers["Location"] + "/issues").json()["items"] == []
        assert client.get("/api/v1/health").status_code == 200
        assert client.get(f"/api/v1/assets/{asset['asset_id']}").json()["expires_at"] is None
    finally:
        release.set()
    assert completed(app, client, response)["status"] == "invalid"
    assert (
        client.get(f"/api/v1/assets/{asset['asset_id']}").json()["expires_at"]
        == asset["expires_at"]
    )


def test_shutdown_marks_running_and_queued_preparations_interrupted(api, tmp_path, monkeypatch):
    app, client = api
    started, release = threading.Event(), threading.Event()
    original = preparation.scan_directory

    def blocked(*args, **kwargs):
        started.set()
        assert release.wait(10)
        return original(*args, **kwargs)

    monkeypatch.setattr(preparation, "scan_directory", blocked)
    try:
        first = post(client, "scans", {"input_root": str(folder(tmp_path))})
        assert started.wait(5)
        second = post(client, "scans", {"input_root": str(tmp_path)})
        app.state.preparation._stopping.set()
    finally:
        release.set()
    app.state.preparation.close()
    for response in (first, second):
        failed = client.get(response.headers["Location"]).json()
        assert failed["status"] == "failed" and failed["error"]["code"] == "SCAN_INTERRUPTED"
    assert post(client, "scans", {"input_root": str(tmp_path)}).status_code == 503
