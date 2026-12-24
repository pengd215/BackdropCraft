import importlib.util
import json
import os
import queue
import re
import shutil
import subprocess
import threading
import time
from pathlib import Path
from unittest.mock import Mock

import httpx
import pytest

from backdropcraft.models import model_spec

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("build_bundle", ROOT / "tools/build_bundle.py")
builder = importlib.util.module_from_spec(spec)
spec.loader.exec_module(builder)


@pytest.mark.parametrize(
    "system,machine,bits,version,expected",
    [
        ("win32", "AMD64", 64, 10, "windows-x64"),
        ("darwin", "x86_64", 64, None, "macos-x64"),
        ("darwin", "arm64", 64, None, "macos-arm64"),
    ],
)
def test_only_supported_native_targets(system, machine, bits, version, expected):
    assert builder.native_target(system, machine, bits, version) == expected


@pytest.mark.parametrize(
    "system,machine,bits,version",
    [
        ("win32", "AMD64", 32, 10),
        ("win32", "ARM64", 64, 10),
        ("win32", "AMD64", 64, 6),
        ("linux", "x86_64", 64, None),
        ("darwin", "i386", 32, None),
    ],
)
def test_unsupported_platforms_refused(system, machine, bits, version):
    with pytest.raises(ValueError):
        builder.native_target(system, machine, bits, version)


def test_cross_build_refused(monkeypatch):
    monkeypatch.setattr(builder, "native_target", lambda: "windows-x64")
    with pytest.raises(ValueError, match="Cross-building"):
        builder.validate_target("macos-arm64")


def test_output_never_deletes_user_data(tmp_path):
    root = tmp_path / "项目"
    root.mkdir()
    output = tmp_path / "用户历史"
    output.mkdir()
    sentinel = output / "history.db"
    sentinel.write_bytes(b"important")
    with pytest.raises(ValueError, match="new or empty"):
        builder.validate_output(output, root)
    assert sentinel.read_bytes() == b"important"
    for protected in (root, tmp_path, root / "models/new", root / "src/new"):
        with pytest.raises(ValueError):
            builder.validate_output(protected, root)
    assert builder.validate_output(root / "bundles/新版本", root) == root / "bundles/新版本"


def test_empty_target_allowed_and_junction_refused(tmp_path, monkeypatch):
    target = tmp_path / "empty"
    target.mkdir()
    assert builder.validate_output(target, tmp_path / "repo") == target
    original = Path.is_junction
    monkeypatch.setattr(Path, "is_junction", lambda self: self == target or original(self))
    with pytest.raises(ValueError, match="junction"):
        builder.validate_output(target, tmp_path / "repo")


def fake_project(root):
    (root / "frontend/dist/assets").mkdir(parents=True)
    (root / "frontend/dist/index.html").write_text("<html>本机启动页</html>", encoding="utf-8")
    (root / "frontend/dist/assets/app.js").write_text("console.log('offline')", encoding="utf-8")
    (root / "src/backdropcraft").mkdir(parents=True)
    (root / "src/backdropcraft/__main__.py").write_text("pass\n", encoding="utf-8")
    (root / "LICENSE").write_bytes((ROOT / "LICENSE").read_bytes())
    (root / "models").mkdir()
    (root / "models/u2netp.onnx").write_bytes(b"do not distribute")


def test_snapshot_includes_frontend_and_license_not_weights(tmp_path):
    root = tmp_path / "项目"
    fake_project(root)
    output = tmp_path / "构建"
    inputs, manifest = builder.prepare_inputs(output, root)
    assert "index.html" in manifest
    assert manifest == builder.inventory(inputs / "frontend/dist")
    assert (inputs / "LICENSE").read_bytes() == (ROOT / "LICENSE").read_bytes()
    assert b"GNU GENERAL PUBLIC LICENSE" in (inputs / "LICENSE").read_bytes()
    assert "GPL-3.0-only" in (inputs / "PREVIEW-NOTICE.txt").read_text(encoding="utf-8")
    assert not list(inputs.rglob("*.onnx"))
    assert not (inputs / "models").exists()
    assert "非签名安装器" in (inputs / "PREVIEW-NOTICE.txt").read_text(encoding="utf-8")
    with pytest.raises(FileExistsError):
        builder.prepare_inputs(output, root)


def test_frontend_weights_fail_before_output_is_created(tmp_path):
    root = tmp_path / "repo"
    fake_project(root)
    (root / "frontend/dist/unexpected.onnx").write_bytes(b"weight")
    output = tmp_path / "build"
    with pytest.raises(ValueError, match="weights"):
        builder.prepare_inputs(output, root)
    assert not output.exists()


def test_license_metadata_and_available_text_collected(tmp_path, monkeypatch):
    source = tmp_path / "installed"
    source.mkdir()
    (source / "LICENSE").write_text("Third-party license text", encoding="utf-8")
    dist = Mock()
    dist.metadata = {"Name": "sample", "License-Expression": "MIT"}
    dist.version = "1.0"
    dist.read_text.return_value = None
    dist.files = [Path("LICENSE")]
    dist.locate_file.side_effect = lambda path: source / path
    monkeypatch.setattr(builder.metadata, "distributions", lambda: [dist])
    result = builder.collect_licenses(tmp_path / "licenses", tmp_path / "frontend")
    assert result["python"][0]["license_files"] == ["000-LICENSE"]
    assert (tmp_path / "licenses/python/sample-1.0/METADATA.txt").is_file()
    assert (
        tmp_path / "licenses/python/sample-1.0/000-LICENSE"
    ).read_text() == "Third-party license text"


def test_raw_multiline_distribution_metadata_is_not_reserialized(tmp_path, monkeypatch):
    class Metadata(dict):
        def __str__(self):
            raise ValueError("Email serialization rejects multiline Description headers")

    dist = Mock()
    dist.metadata = Metadata(Name="multiline")
    dist.version = "1.0"
    dist.files = []
    raw = "Name: multiline\nDescription: text\n continuation with embedded header: value\n"
    dist.read_text.return_value = raw
    monkeypatch.setattr(builder.metadata, "distributions", lambda: [dist])
    builder.collect_licenses(tmp_path / "licenses", tmp_path / "frontend")
    assert (tmp_path / "licenses/python/multiline-1.0/METADATA.txt").read_text() == raw


def test_check_does_not_create_output(tmp_path, monkeypatch):
    root = tmp_path / "repo"
    fake_project(root)
    monkeypatch.setattr(builder, "ROOT", root)
    validate_output = builder.validate_output
    monkeypatch.setattr(builder, "validate_output", lambda output: validate_output(output, root))
    monkeypatch.setattr(builder, "require_environment", dict)
    monkeypatch.setattr(builder, "validate_target", lambda target: "windows-x64")
    output = tmp_path / "未创建"
    builder.main(["--output", str(output), "--check"])
    assert not output.exists()


def test_packaging_extra_does_not_change_inference_pins():
    import tomllib

    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    extras = project["project"]["optional-dependencies"]
    assert extras["inference"] == ["rembg[cpu]==2.0.89", "onnxruntime==1.32.0", "numpy==2.5.5"]
    assert all("==" in item for item in extras["packaging"])


def exercise_packaged_inference(client, origin, csrf_token, tmp_path):
    """Prove the frozen CPU DLLs work, rather than only importing them."""
    from io import BytesIO
    from uuid import uuid4

    from PIL import Image, ImageDraw

    def headers():
        return {"Origin": origin, "X-CSRF-Token": csrf_token, "Idempotency-Key": str(uuid4())}

    def finished(location, pending):
        deadline = time.monotonic() + 120
        wait = threading.Event()
        while True:
            response = client.get(location)
            assert response.status_code == 200, response.text
            result = response.json()
            if result["status"] not in pending:
                return result
            assert time.monotonic() < deadline, result
            wait.wait(0.1)

    with Image.new("RGB", (180, 240), "#dddddd") as image:
        draw = ImageDraw.Draw(image)
        draw.rounded_rectangle((55, 75, 130, 220), radius=15, fill="#3455aa")
        draw.rectangle((77, 40, 105, 100), fill="#3455aa")
        draw.rectangle((75, 35, 107, 50), fill="#222222")
        content = BytesIO()
        image.save(content, "PNG")
    uploaded = client.post(
        "/api/v1/uploads",
        headers=headers(),
        files={"file": ("bottle.png", content.getvalue(), "image/png")},
    )
    assert uploaded.status_code == 201, uploaded.text
    planned = client.post(
        "/api/v1/plans",
        headers=headers(),
        json={
            "source": {"kind": "single", "upload_id": uploaded.json()["upload_id"]},
            "output_root": str(tmp_path / "冻结包CPU成品"),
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
    assert planned.status_code == 202, planned.text
    plan = finished(planned.headers["Location"], {"queued", "preparing"})
    assert plan["status"] == "ready", plan
    queued = client.post(
        "/api/v1/jobs",
        headers=headers(),
        json={
            "plan_id": plan["plan_id"],
            "expected_plan_revision": plan["revision"],
            "acknowledge_warning_ids": [],
        },
    )
    assert queued.status_code == 201, queued.text
    result = finished(
        f"/api/v1/jobs/{queued.json()['job_id']}", {"queued", "preparing_model", "running"}
    )
    assert result["status"] == "completed", result
    assert client.get("/api/v1/stats/daily").json()["succeeded"] == 1
    assert list((tmp_path / "冻结包CPU成品").rglob("*.png"))


BUNDLE_EXE = os.environ.get("BACKDROPCRAFT_BUNDLE_EXE")


@pytest.mark.skipif(
    not BUNDLE_EXE, reason="Set BACKDROPCRAFT_BUNDLE_EXE for native artifact smoke test"
)
def test_real_native_bundle_history_lock_resources_and_spawn(tmp_path):
    """Optional real artifact test; only terminates the processes it creates."""
    data = tmp_path / "升级保留的用户历史"
    data.mkdir()
    sentinel = data / "history.keep"
    sentinel.write_bytes(b"preserve across restart")
    executable = Path(BUNDLE_EXE).resolve()
    if os.name == "nt":
        # IMAGE_SUBSYSTEM_WINDOWS_GUI must apply to both the launcher and spawned worker.
        import struct

        for binary in (
            executable,
            executable.parent / "_internal/desktop/BackdropCraft.Window.exe",
        ):
            if binary != executable and not binary.exists():
                continue
            with binary.open("rb") as stream:
                stream.seek(0x3C)
                header = struct.unpack("<I", stream.read(4))[0]
                stream.seek(header + 24 + 68)
                assert struct.unpack("<H", stream.read(2))[0] == 2
    artifact_files = {
        p.relative_to(executable.parent) for p in executable.parent.rglob("*") if p.is_file()
    }
    args = [str(executable), "--data-dir", str(data)]
    model_dir = os.environ.get("BACKDROPCRAFT_TEST_MODEL_DIR")
    if model_dir:
        # This opt-in test only uses an existing local model. It never downloads it.
        args += ["--model", "u2netp", "--model-dir", model_dir, "--acknowledge-experimental"]
    denied = subprocess.run(
        [str(executable), "--model", "u2netp"],
        check=False,
        capture_output=True,
        timeout=30,
        cwd=tmp_path,
    )
    assert denied.returncode == 2
    assert b"--acknowledge-experimental" in denied.stderr
    lines = queue.Queue()
    process = subprocess.Popen(
        args,
        cwd=tmp_path,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        env={**os.environ, "PYTHONIOENCODING": "utf-8"},
    )

    def consume():
        for line in process.stdout:
            lines.put(line.decode("utf-8", errors="replace"))

    reader = threading.Thread(target=consume, daemon=True)
    reader.start()
    logs = []
    try:
        deadline = time.monotonic() + 90
        url = None
        while time.monotonic() < deadline:
            line = lines.get(timeout=30)
            logs.append(line)
            match = re.search(r"http://127\.0\.0\.1:\d+/#bootstrap=([\w-]+)", line)
            if match:
                url = match.group(0)
            if "Application startup complete" in line:
                break
        assert url, "No bootstrap URL from native entry point"
        origin, token = url.split("/#bootstrap=")
        with httpx.Client(base_url=origin, trust_env=False, timeout=15) as client:
            assert client.get("/api/v1/health").json()["status"] == "ok"
            response = client.get("/")
            assert response.status_code == 200 and "<html" in response.text
            manifest = json.loads(
                (executable.parent / "BUILD-MANIFEST.json").read_text(encoding="utf-8")
            )
            import hashlib

            assert (
                hashlib.sha256(response.content).hexdigest()
                == manifest["frontend"]["index.html"]["sha256"]
            )
            exchanged = client.post(
                "/api/v1/session/exchange",
                json={"bootstrap_token": token},
                headers={"Origin": origin},
            )
            assert exchanged.status_code == 200
            reused = client.post(
                "/api/v1/session/exchange",
                json={"bootstrap_token": token},
                headers={"Origin": origin},
            )
            assert reused.status_code == 401
            updates = client.get("/api/v1/updates").json()
            assert updates["current"] == manifest["app_version"]
            assert not updates["preferences"]["automatic"]
            assert updates["checked_at"] is None
            assert client.get("/api/v1/updates/check?automatic=true").json() == updates
            runtime = client.get("/api/v1/capabilities").json()["runtime"]
            if model_dir:
                # A frozen spawn child can take minutes on slow or AV-scanned disks
                # (measured 83-148 s on the 2026-12 build machine, for v1.0.1 too).
                deadline = time.monotonic() + 240
                wait = threading.Event()
                while not runtime["worker_ready"] and time.monotonic() < deadline:
                    wait.wait(0.2)
                    runtime = client.get("/api/v1/capabilities").json()["runtime"]
                assert runtime["worker_ready"], runtime
                exercise_packaged_inference(
                    client, origin, exchanged.json()["csrf_token"], tmp_path
                )
            else:
                assert not runtime["model_ready"]
            second = subprocess.run(
                args, check=False, cwd=tmp_path, capture_output=True, timeout=45
            )
            assert second.returncode != 0
            assert b"Application startup failed" in second.stderr
            assert client.get("/api/v1/health").status_code == 200
    finally:
        if process.poll() is None:
            process.terminate()
        process.wait(timeout=30)
        reader.join(timeout=5)
        process.stdout.close()
    assert sentinel.read_bytes() == b"preserve across restart"
    assert not list(executable.parent.rglob("*.onnx"))
    assert not list(executable.parent.rglob("service.lock"))
    assert artifact_files == {
        p.relative_to(executable.parent) for p in executable.parent.rglob("*") if p.is_file()
    }


@pytest.mark.skipif(
    not BUNDLE_EXE or not os.environ.get("BACKDROPCRAFT_TEST_MODEL_DIR"),
    reason="Set BACKDROPCRAFT_BUNDLE_EXE and BACKDROPCRAFT_TEST_MODEL_DIR for the entry test",
)
def test_real_native_bundle_double_click_uses_the_remembered_model(tmp_path):
    """No arguments at all: the packaged launcher must resolve the stored local choice."""
    from datetime import UTC, datetime

    local = tmp_path / "AppData" / "Local"
    data = local / "BackdropCraft"
    models_dir = data / "models"
    models_dir.mkdir(parents=True)
    source = Path(os.environ["BACKDROPCRAFT_TEST_MODEL_DIR"]).resolve()
    spec = model_spec("u2netp")
    shutil.copyfile(source / spec["filename"], models_dir / spec["filename"])
    (data / "startup-choice.json").write_text(
        json.dumps(
            {
                "version": 1,
                "declined_model": False,
                "model_selection": "u2netp",
                "model_id": spec["model_id"],
                "model_dir": str(models_dir),
                "model_sha256": spec["sha256"],
                "acknowledged_experimental": True,
                "recorded_at": datetime.now(UTC).isoformat(timespec="seconds"),
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    lines = queue.Queue()
    process = subprocess.Popen(
        [str(Path(BUNDLE_EXE).resolve())],
        cwd=tmp_path,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        env={
            **os.environ,
            "LOCALAPPDATA": str(local),
            "PYTHONIOENCODING": "utf-8",
            # Point the auto-open attempt at a program that cannot exist here.
            "BROWSER": str(tmp_path / "no-such-browser.exe"),
        },
    )

    def consume():
        for line in process.stdout:
            lines.put(line.decode("utf-8", errors="replace"))

    reader = threading.Thread(target=consume, daemon=True)
    reader.start()
    logs = []
    try:
        origin = token = None
        deadline = time.monotonic() + 120
        while time.monotonic() < deadline:
            line = lines.get(timeout=60)
            logs.append(line)
            match = re.search(r"http://127\.0\.0\.1:(\d+)/#bootstrap=([\w-]+)", line)
            if match:
                origin, token = match.group(1), match.group(2)
            if origin and token:
                break
        assert origin and token, logs
        base = f"http://127.0.0.1:{origin}"
        with httpx.Client(base_url=base, trust_env=False, timeout=15) as client:
            exchanged = client.post(
                "/api/v1/session/exchange",
                json={"bootstrap_token": token},
                headers={"Origin": base},
            )
            assert exchanged.status_code == 200, exchanged.text
            csrf = exchanged.json()["csrf_token"]
            runtime = client.get("/api/v1/capabilities").json()["runtime"]
            # Same frozen-child startup budget as the spawn test above.
            deadline = time.monotonic() + 240
            while not runtime["worker_ready"] and time.monotonic() < deadline:
                time.sleep(0.5)
                runtime = client.get("/api/v1/capabilities").json()["runtime"]
            assert runtime["model_ready"] and runtime["worker_ready"], runtime
            assert runtime["model_id"] == spec["model_id"], runtime
            exercise_packaged_inference(client, base, csrf, tmp_path)
    finally:
        if process.poll() is None:
            process.terminate()
        process.wait(timeout=30)
        reader.join(timeout=5)
        process.stdout.close()
    assert (data / "backdropcraft.sqlite3").exists()
    assert list(models_dir.iterdir()) == [models_dir / "u2netp.onnx"]
