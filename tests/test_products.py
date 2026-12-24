import pytest
import test_worker_api as worker_fixtures
from test_api import image_bytes
from test_preparation_api import completed, plan_payload, post
from test_worker_api import execute

from backdropcraft import products
from backdropcraft.scanning import scan_directory

api = worker_fixtures.api


def add(root, name, data=None):
    path = root / name
    path.parent.mkdir(exist_ok=True, parents=True)
    path.write_bytes(data or image_bytes())
    return path


def scan_batch(api, root, **params):
    app, client = api
    scan = completed(
        app,
        client,
        post(client, "scans", {"input_root": str(root), "product_mode": True, **params}),
    )
    assert scan["status"] == "completed", scan
    return scan, client.get(f"/api/v1/scans/{scan['scan_id']}/items").json()["items"]


def plan_batch(api, root, scan, products=None, **options):
    app, client = api
    payload = plan_payload(root, {"kind": "folder", "scan_id": scan["scan_id"]})
    payload.update(product_mode=True, output_root=str(root), products=products or ["鞋子", "箱包"])
    payload.update(options)
    return completed(app, client, post(client, "plans", payload))


def submit(api, plan, action=None, expected=201):
    _, client = api
    issues = client.get(f"/api/v1/plans/{plan['plan_id']}/issues").json()["items"]
    assert plan["status"] == "ready", (plan, issues)
    payload = {
        "plan_id": plan["plan_id"],
        "expected_plan_revision": plan["revision"],
        "acknowledge_warning_ids": [i["issue_id"] for i in issues if i["severity"] == "warning"],
    }
    if action:
        payload["existing_action"] = action
    response = post(client, "jobs", payload)
    assert response.status_code == expected, response.text
    return response.json()


@pytest.fixture
def root(tmp_path):
    root = tmp_path / "批次"
    for name in ["鞋子/2.png", "箱包/10.jpg", "箱包/3.jpg"]:
        add(root, name)
    return root


def test_natural_stable_paths_selected_and_repair(api, root):
    app, client = api
    bad = add(root, "箱包/新品/1.png", b"corrupt")
    scan, items = scan_batch(api, root, start_number=19)
    assert [i["output_relative_path"] for i in items] == [
        "箱包/产品成图/019-01.png",
        "箱包/产品成图/019-02.png",
        "箱包/产品成图/019-03.png",
        "鞋子/产品成图/020-01.png",
    ]
    job = submit(api, plan_batch(api, root, scan, ["箱包"]))
    result = execute(app)
    assert result["counts"]["succeeded"] == 2 and result["counts"]["failed"] == 1, result
    assert not (root / "鞋子/产品成图").exists()
    assert len(scan_directory(root).items) == 4
    assert result["product_groups"][0]["failed"] == 1
    failed = app.state.jobs.list_items(job["job_id"], status=["failed"])["items"][0]
    template = client.get(f"/api/v1/jobs/{job['job_id']}/items/{failed['item_id']}/repair").json()
    bad.write_bytes(image_bytes())
    add(root, "AAA/1.jpg")
    add(root, "箱包/1.jpg")
    scan, items = scan_batch(api, root)
    assert [i["output_relative_path"].split("/")[-1] for i in items] == [
        "021-01.png",
        "019-04.png",
        "019-01.png",
        "019-02.png",
        "019-03.png",
        "020-01.png",
    ]
    template["plan"]["source"]["scan_id"] = scan["scan_id"]
    repair = completed(app, client, post(client, "plans", template["plan"]))
    assert repair["summary"]["total_items"] == 1
    submit(api, repair)
    assert execute(app)["counts"]["succeeded"] == 1
    assert (root / template["output_relative_path"]).exists()


def test_skip_replace_and_protect_unknown(api, root):
    app, client = api
    scan, items = scan_batch(api, root)
    first = submit(api, plan_batch(api, root, scan))
    result = execute(app)
    assert result["counts"]["succeeded"] == 3, result
    old = app.state.jobs.list_items(first["job_id"])["items"][0]
    target = root / items[0]["output_relative_path"]
    before = target.read_bytes()
    scan, items = scan_batch(api, root)
    assert len(items) == 3 and all(i["existing"] == "verified" for i in items)
    plan = plan_batch(api, root, scan)
    assert plan["summary"]["existing_count"] == 3
    submit(api, plan, expected=409)
    submit(api, plan, "skip")
    assert execute(app)["counts"]["skipped"] == 3
    modified = root / items[1]["output_relative_path"]
    modified.write_bytes(b"manual edit")
    plan = plan_batch(api, root, scan, ratio="original")
    assert plan["summary"]["protected_count"] == 1
    submit(api, plan, "replace")
    result = execute(app)
    assert result["counts"]["succeeded"] == 2, result
    assert result["counts"]["skipped"] == 1
    assert target.read_bytes() != before
    assert modified.read_bytes() == b"manual edit"
    assert client.get("/api/v1/media/" + old["output"]["content_media_id"]).content == before
    scan, items = scan_batch(api, root)
    assert [i["existing"] for i in items] == ["verified", "protected", "verified"]


def test_unmanaged_folder_and_unnumbered_outputs(api, root):
    manual = add(root, "箱包/产品成图/custom.png", b"private")
    scan, items = scan_batch(api, root, auto_number=False)
    assert len(items) == 3 and scan["unowned_folders"] == ["箱包/产品成图"]
    assert items[0]["existing"] == "protected"
    assert items[-1]["output_relative_path"] == "鞋子/产品成图/2.png"
    submit(api, plan_batch(api, root, scan), "skip")
    result = execute(api[0])
    assert result["counts"]["skipped"] == 2 and result["counts"]["succeeded"] == 1
    assert manual.read_bytes() == b"private"


def test_stale_ids_and_unverified_replacement(api, root):
    app, _ = api
    scan1, _ = scan_batch(api, root, start_number=9)
    scan2, _ = scan_batch(api, root, start_number=10)
    plan1 = plan_batch(api, root, scan1)
    plan2 = plan_batch(api, root, scan2)
    submit(api, plan1)
    assert submit(api, plan2, expected=409)["error"]["code"] == "PRODUCT_MAPPING_CHANGED"
    execute(app)
    scan, items = scan_batch(api, root)
    plan = plan_batch(api, root, scan)
    target = root / items[0]["output_relative_path"]
    target.write_bytes(b"manual")
    submit(api, plan, "replace", expected=409)
    assert target.read_bytes() == b"manual"


def test_folder_failure_only_blocks_one_product(api, root, monkeypatch):
    scan, _ = scan_batch(api, root)
    submit(api, plan_batch(api, root, scan))
    original = products.prepare_folder

    def denied(directory):
        if directory.parent.name == "箱包":
            raise PermissionError()
        return original(directory)

    monkeypatch.setattr(products, "prepare_folder", denied)
    result = execute(api[0])
    assert result["counts"]["succeeded"] == 1 and result["counts"]["failed"] == 2, result
    assert (root / "鞋子/产品成图/002-01.png").exists()


def test_product_permission_denied_skips_only_one_folder(api, root, monkeypatch):
    import os

    from backdropcraft.errors import AppError

    original = os.scandir

    def guarded(path):
        if path == root / "箱包":
            raise PermissionError
        return original(path)

    monkeypatch.setattr(os, "scandir", guarded)
    with pytest.raises(AppError):
        scan_directory(root)
    scan, items = scan_batch(api, root)
    assert scan["inaccessible_paths"] == ["箱包"]
    assert [i["relative_path"] for i in items] == ["鞋子/2.png"]
    submit(api, plan_batch(api, root, scan, ["鞋子"]))
    assert execute(api[0])["counts"]["succeeded"] == 1


def test_fifty_products_in_natural_order(tmp_path):
    import sqlite3

    photo = image_bytes()
    root = tmp_path / "shoot"
    for n in reversed(range(1, 51)):
        for i in reversed(range(1, 9)):
            add(root, f"Product_{n}/{i}.jpg", photo)
    scan = scan_directory(root, product_mode=True)
    with sqlite3.connect(":memory:") as conn:
        conn.execute("CREATE TABLE application_metadata(key TEXT PRIMARY KEY,value TEXT)")
        products.scan_products(conn, root, scan, {})
    assert [i["output_relative_path"] for i in scan.items] == [
        f"Product_{n}/产品成图/{n:03d}-{i:02d}.png" for n in range(1, 51) for i in range(1, 9)
    ]
    assert not list(root.glob("*/产品成图"))


def test_modified_after_queue_is_not_replaced(api, root):
    scan, items = scan_batch(api, root)
    submit(api, plan_batch(api, root, scan))
    execute(api[0])
    scan, items = scan_batch(api, root)
    submit(api, plan_batch(api, root, scan), "replace")
    target = root / items[0]["output_relative_path"]
    target.write_bytes(b"edited while queued")
    result = execute(api[0])
    assert target.read_bytes() == b"edited while queued"
    assert result["counts"]["failed"] == 1 and result["counts"]["succeeded"] == 2
