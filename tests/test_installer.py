import importlib.util
import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("installer", ROOT / "tools/build_installer.py")
installer = importlib.util.module_from_spec(spec)
spec.loader.exec_module(installer)


@pytest.fixture
def desktop_bundle(tmp_path):
    app = tmp_path / "dist/BackdropCraft"
    for name in (
        "BackdropCraft.exe",
        "_internal/desktop/BackdropCraft.Window.exe",
        "_internal/desktop/WebView2Loader.dll",
        "_internal/frontend/dist/index.html",
    ):
        path = app / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"test")
    (app / "LICENSE").write_bytes((ROOT / "LICENSE").read_bytes())
    manifest = {
        "app_version": installer.project_version(),
        "desktop_host": True,
        "target": "windows-x64",
        "weights_included": False,
        "project_license": "GPL-3.0-only",
    }
    (app / "BUILD-MANIFEST.json").write_text(json.dumps(manifest))
    (tmp_path / "BUILD-COMPLETE").touch()
    (tmp_path / "ARTIFACT-INVENTORY.json").write_text(json.dumps(installer.inventory(app)))
    return tmp_path, app


def test_installer_checks_complete_payload(desktop_bundle):
    bundle, app = desktop_bundle
    assert installer.verify_bundle(bundle) == app
    (app / "BackdropCraft.exe").write_bytes(b"changed")
    with pytest.raises(ValueError, match="changed"):
        installer.verify_bundle(bundle)


def test_installer_refuses_weights_even_in_inventory(desktop_bundle):
    bundle, app = desktop_bundle
    (app / "model.ONNX").touch()
    (bundle / "ARTIFACT-INVENTORY.json").write_text(json.dumps(installer.inventory(app)))
    with pytest.raises(ValueError, match="weights"):
        installer.verify_bundle(bundle)


def test_wrong_compiler_digest_is_rejected_before_execution(tmp_path):
    (tmp_path / installer.COMPILER).write_bytes(b"bad executable")
    with pytest.raises(ValueError, match="SHA256"):
        installer.prepare_inputs(tmp_path)


def test_full_installer_only_stages_pinned_models(tmp_path, monkeypatch):
    import hashlib

    from backdropcraft.models import MODEL_SPECS

    source = tmp_path / "models"
    source.mkdir()
    for spec in MODEL_SPECS.values():
        data = spec["filename"].encode()
        monkeypatch.setitem(spec, "bytes", len(data))
        monkeypatch.setitem(spec, "sha256", hashlib.sha256(data).hexdigest())
        (source / spec["filename"]).write_bytes(data)
    (source / "extra.onnx").write_bytes(b"ignored")
    assert installer.prepare_model_payload(source, tmp_path) == [f"/DModelSource={source}"]
    records = json.loads((tmp_path / "MODEL-NOTICE.json").read_text("utf-8"))["models"]
    assert {item["filename"] for item in records} == {"u2net.onnx", "u2netp.onnx"}
    (source / "u2net.onnx").write_bytes(b"x" * len(b"u2net.onnx"))
    with pytest.raises(ValueError, match="unverified"):
        installer.prepare_model_payload(source, tmp_path)
