import io
import os
import subprocess
import sys
import threading
import time
import uuid
from urllib.parse import parse_qs, urlsplit

import httpx
from PIL import Image


def test_real_launcher_and_http_upload(tmp_path):
    process = subprocess.Popen(
        [sys.executable, "-m", "backdropcraft", "--data-dir", str(tmp_path / "runtime")],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        env={**os.environ, "PYTHONUTF8": "1"},
    )
    deadline = threading.Timer(30, process.terminate)
    deadline.start()
    try:
        startup = []
        for line in process.stdout:
            startup.append(line.strip())
            if "#bootstrap=" in line:
                break
        assert any("http://127.0.0.1:" in line and "/api/v1" in line for line in startup)
        credential_line = startup[-1]
        assert "#bootstrap=" in credential_line
        link = credential_line[credential_line.index("http://") :]
        parsed = urlsplit(link)
        origin = f"{parsed.scheme}://{parsed.netloc}"
        token = parse_qs(parsed.fragment)["bootstrap"][0]
        transport = httpx.HTTPTransport(retries=4, trust_env=False)
        with httpx.Client(
            base_url=origin, transport=transport, timeout=5, trust_env=False
        ) as client:
            assert client.get("/api/v1/health").json() == {"status": "ok", "api_version": "v1"}
            assert client.get("/api/v1/capabilities").status_code == 401
            assert client.get("/api/v1/health", headers={"Host": "evil.test"}).status_code == 403
            response = client.post(
                "/api/v1/session/exchange",
                headers={"Origin": origin},
                json={"bootstrap_token": token},
            )
            assert response.status_code == 200
            client.headers.update(
                {
                    "Origin": origin,
                    "X-CSRF-Token": response.json()["csrf_token"],
                    "Idempotency-Key": str(uuid.uuid4()),
                }
            )
            stream = io.BytesIO()
            with Image.new("RGB", (8, 5), "red") as image:
                image.save(stream, format="PNG")
            files = {"file": ("product.png", stream.getvalue(), "image/png")}
            first = client.post("/api/v1/uploads", files=files)
            assert first.status_code == 201
            replay = client.post("/api/v1/uploads", files=files)
            assert replay.json() == first.json()
            assert replay.headers["Idempotency-Replayed"] == "true"
            assert (
                client.get(f"/api/v1/media/{first.json()['thumbnail_media_id']}").status_code == 200
            )
            assert client.get("/api/v1/capabilities").json()["runtime"]["model_ready"] is False
            source = tmp_path / "商品原图"
            source.mkdir()
            (source / "商品.png").write_bytes(stream.getvalue())

            def terminal(location):
                until = time.monotonic() + 10
                while time.monotonic() < until:
                    state = client.get(location).json()
                    if state["status"] not in {"queued", "scanning", "preparing"}:
                        return state
                    threading.Event().wait(0.01)
                raise AssertionError("preparation did not finish over real HTTP")

            scan_response = client.post("/api/v1/scans", json={"input_root": str(source)})
            assert scan_response.status_code == 202
            scan = terminal(scan_response.headers["Location"])
            assert scan["status"] == "completed" and scan["total_images"] == 1
            assert client.get(scan_response.headers["Location"] + "/items").json()["total"] == 1
            plan_response = client.post(
                "/api/v1/plans",
                json={
                    "source": {"kind": "folder", "scan_id": scan["scan_id"]},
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
                },
            )
            assert plan_response.status_code == 202
            plan = terminal(plan_response.headers["Location"])
            assert plan["status"] == "invalid" and plan["summary"]["total_items"] == 1
            codes = {
                issue["code"]
                for issue in client.get(plan_response.headers["Location"] + "/issues").json()[
                    "items"
                ]
            }
            assert "MODEL_NOT_READY" in codes
            assert not (tmp_path / "成品").exists()
            assert (source / "商品.png").read_bytes() == stream.getvalue()
    finally:
        deadline.cancel()
        process.terminate()
        process.communicate(timeout=10)
