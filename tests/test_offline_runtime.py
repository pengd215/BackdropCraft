import hashlib
import json
import os
import socket
import time
from pathlib import Path
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from test_api import ORIGIN, authorize
from test_preparation_api import completed, plan_payload, post
from test_worker_api import bottle_bytes

from backdropcraft import worker
from backdropcraft.app import create_app
from backdropcraft.config import Settings


def _offline_worker(settings, stop, wake, sender):
    from backdropcraft.worker import worker_main

    connect = socket.socket.connect
    connect_ex = socket.socket.connect_ex
    resolve = socket.getaddrinfo

    def local_only(address):
        if not isinstance(address, tuple) or address[0] not in {"127.0.0.1", "::1", "localhost"}:
            raise RuntimeError("Offline verification blocked a non-loopback network request")

    def guarded_connect(sock, address):
        local_only(address)
        return connect(sock, address)

    def guarded_connect_ex(sock, address):
        local_only(address)
        return connect_ex(sock, address)

    def guarded_resolve(host, port, *args, **kwargs):
        local_only((host, port))
        return resolve(host, port, *args, **kwargs)

    socket.socket.connect = guarded_connect
    socket.socket.connect_ex = guarded_connect_ex
    socket.getaddrinfo = guarded_resolve
    worker_main(settings, stop, wake, sender)


def test_local_frontend_assets_need_no_remote_resources(tmp_path):
    dist = Path(__file__).resolve().parents[1] / "frontend" / "dist"
    if not (dist / "index.html").exists():
        pytest.skip("先构建本地前端再验证离线页面")
    with TestClient(
        create_app(Settings(data_dir=tmp_path / "runtime", frontend_dir=dist)), base_url=ORIGIN
    ) as client:
        page = client.get("/")
        assert page.status_code == 200
        import re

        links = re.findall(r'(?:src|href)="([^"]+)"', page.text)
        assert links and all(link.startswith("/assets/") for link in links)
        for link in links:
            response = client.get(link)
            assert response.status_code == 200
            if link.endswith(".css"):
                assert not re.search(r"(?:@import|url\s*\()\s*[\"']?(?:https?:)?//", response.text)
        assert "connect-src 'self'" in page.headers["content-security-policy"]


def test_real_cpu_fifty_images_without_external_connections(tmp_path, monkeypatch):
    model_dir = os.environ.get("BACKDROPCRAFT_TEST_MODEL_DIR")
    if not model_dir:
        pytest.skip("需要显式指定已校验的本地实验模型，不自动下载")
    monkeypatch.setattr(worker, "worker_main", _offline_worker)
    root = tmp_path / "原图 批量"
    root.mkdir()
    data = bottle_bytes()
    for index in range(1, 51):
        (root / f"商品{index}.png").write_bytes(data)
    before = {path.name: hashlib.sha256(path.read_bytes()).hexdigest() for path in root.iterdir()}
    settings = Settings(
        data_dir=tmp_path / "runtime",
        model_selection="u2netp",
        model_dir=Path(model_dir),
        acknowledge_experimental=True,
    )
    app = create_app(settings)
    started = time.monotonic()
    with TestClient(app, base_url=ORIGIN) as client:
        authorize(app, client)
        deadline = time.monotonic() + 45
        while time.monotonic() < deadline:
            caps = client.get("/api/v1/capabilities").json()
            if caps["runtime"]["worker_ready"]:
                break
            time.sleep(0.05)
        assert caps["runtime"]["worker_ready"], caps
        scan = completed(app, client, post(client, "scans", {"input_root": str(root)}))
        payload = plan_payload(tmp_path, {"kind": "folder", "scan_id": scan["scan_id"]})
        payload["expected_capabilities_revision"] = caps["capabilities_revision"]
        plan = completed(app, client, post(client, "plans", payload))
        assert plan["status"] == "ready", plan
        response = post(
            client,
            "jobs",
            {
                "plan_id": plan["plan_id"],
                "expected_plan_revision": plan["revision"],
                "acknowledge_warning_ids": [],
            },
            str(uuid4()),
        )
        assert response.status_code == 201, response.text
        job = response.json()
        deadline = time.monotonic() + 180
        while time.monotonic() < deadline:
            job = client.get(f"/api/v1/jobs/{job['job_id']}").json()
            if job["status"] not in {"queued", "preparing_model", "running"}:
                break
            time.sleep(0.1)
        assert job["status"] == "completed", job
        assert job["counts"]["succeeded"] == job["counts"]["total"] == 50
        assert client.get("/api/v1/stats/daily").json()["processed"] == 50
        items = client.get(f"/api/v1/jobs/{job['job_id']}/items?limit=100").json()["items"]
        assert [item["relative_path"] for item in items] == [
            f"商品{index}.png" for index in range(1, 51)
        ]
        assert all(item["attempt_count"] == 1 for item in items)
        sample = client.get(
            f"/api/v1/media/{items[-1]['output']['content_media_id']}?download=true"
        )
        assert sample.status_code == 200 and sample.headers["content-type"].startswith("image/png")
        with app.state.store.connect() as connection:
            assert (
                connection.execute(
                    "SELECT COUNT(*) FROM output_commits WHERE receipt IS NOT NULL"
                ).fetchone()[0]
                == 50
            )
        result = {
            "images": 50,
            "seconds": round(time.monotonic() - started, 3),
            "synthetic_only": True,
            "network_check": "Python worker blocks non-loopback connects and DNS; not OS firewall isolation",
            "job_id": job["job_id"],
        }
    assert {
        path.name: hashlib.sha256(path.read_bytes()).hexdigest() for path in root.iterdir()
    } == before
    (tmp_path / "offline-result.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8"
    )
