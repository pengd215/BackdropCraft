import hashlib
import io
from pathlib import Path
from urllib.error import URLError

import pytest

from backdropcraft import models
from backdropcraft.errors import AppError


@pytest.fixture
def artifact(monkeypatch):
    data = b"test-only-onnx-bytes"
    monkeypatch.setitem(models.U2NETP, "bytes", len(data))
    monkeypatch.setitem(models.U2NETP, "sha256", hashlib.sha256(data).hexdigest())
    return data


def response(data):
    stream = io.BytesIO(data)
    stream.url = "https://release-assets.githubusercontent.com/test-only"
    return stream


def test_explicit_acknowledgement_and_no_unknown_model(tmp_path, artifact):
    root = tmp_path / "models"
    with pytest.raises(AppError) as caught:
        models.install_model(root, "u2netp", acknowledge_experimental=False)
    assert caught.value.code == "MODEL_ACKNOWLEDGEMENT_REQUIRED"
    assert not root.exists()
    with pytest.raises(AppError) as caught:
        models.model_spec("bria-rmbg")
    assert caught.value.code == "MODEL_NOT_SUPPORTED"


def test_install_and_verify_pinned_artifact_without_overwriting(tmp_path, monkeypatch, artifact):
    calls = []

    def download(request, timeout):
        calls.append((request.full_url, timeout))
        return response(artifact)

    monkeypatch.setattr(models.urllib.request, "urlopen", download)
    result = models.install_model(tmp_path, "u2netp", acknowledge_experimental=True)
    assert result["already_installed"] is False
    assert models.verified_model_bytes(tmp_path, "u2netp") == artifact
    assert list(tmp_path.iterdir()) == [tmp_path / "u2netp.onnx"]
    assert (
        models.install_model(tmp_path, "u2netp", acknowledge_experimental=True)["already_installed"]
        is True
    )
    assert calls == [(models.U2NETP["source_url"], 30)]


@pytest.mark.parametrize("data", [b"wrong", b"test-only-onnx-bytes!", b"test-only-onnx-byteX"])
def test_wrong_download_is_never_installed(tmp_path, monkeypatch, artifact, data):
    monkeypatch.setattr(models.urllib.request, "urlopen", lambda *args, **kwargs: response(data))
    with pytest.raises(AppError) as caught:
        models.install_model(tmp_path, "u2netp", acknowledge_experimental=True)
    assert caught.value.code == "MODEL_INTEGRITY_FAILED"
    assert not list(tmp_path.iterdir())


def test_missing_and_tampered_model_never_download_during_verification(
    tmp_path, monkeypatch, artifact
):
    monkeypatch.setattr(
        models.urllib.request, "urlopen", lambda *args, **kwargs: pytest.fail("network forbidden")
    )
    with pytest.raises(AppError) as caught:
        models.verified_model_bytes(tmp_path, "u2netp")
    assert caught.value.code == "MODEL_NOT_READY"
    path = tmp_path / "u2netp.onnx"
    path.write_bytes(b"bad")
    with pytest.raises(AppError) as caught:
        models.install_model(tmp_path, "u2netp", acknowledge_experimental=True)
    assert caught.value.code == "MODEL_INTEGRITY_FAILED"
    assert path.read_bytes() == b"bad"


def test_download_failure_is_structured_and_leaves_no_partial(tmp_path, monkeypatch, artifact):
    def failed(*args, **kwargs):
        raise URLError("test network unavailable")

    monkeypatch.setattr(models.urllib.request, "urlopen", failed)
    with pytest.raises(AppError) as caught:
        models.install_model(tmp_path, "u2netp", acknowledge_experimental=True)
    assert caught.value.code == "MODEL_DOWNLOAD_FAILED"
    assert not list(tmp_path.iterdir())


def test_racing_install_keeps_existing_target(tmp_path, monkeypatch, artifact):
    def racing(*args, **kwargs):
        (tmp_path / "u2netp.onnx").write_bytes(b"other user file")
        return response(artifact)

    monkeypatch.setattr(models.urllib.request, "urlopen", racing)
    with pytest.raises(AppError) as caught:
        models.install_model(tmp_path, "u2netp", acknowledge_experimental=True)
    assert caught.value.code == "MODEL_INSTALL_CONFLICT"
    assert (tmp_path / "u2netp.onnx").read_bytes() == b"other user file"
    assert len(list(tmp_path.iterdir())) == 1


def test_model_directory_failure_is_structured(tmp_path, monkeypatch, artifact):
    def denied(*args, **kwargs):
        raise PermissionError("denied")

    monkeypatch.setattr(Path, "mkdir", denied)
    with pytest.raises(AppError) as caught:
        models.install_model(tmp_path / "models", "u2netp", acknowledge_experimental=True)
    assert caught.value.code == "MODEL_INSTALL_FAILED"


def test_interrupted_response_and_https_requirement(tmp_path, monkeypatch, artifact):
    def interrupted(*args, **kwargs):
        raise models.http.client.IncompleteRead(b"partial")

    monkeypatch.setattr(models.urllib.request, "urlopen", interrupted)
    with pytest.raises(AppError) as caught:
        models.install_model(tmp_path, "u2netp", acknowledge_experimental=True)
    assert caught.value.code == "MODEL_DOWNLOAD_FAILED"
    stream = response(artifact)
    stream.url = "http://example.invalid/model"
    monkeypatch.setattr(models.urllib.request, "urlopen", lambda *args, **kwargs: stream)
    with pytest.raises(AppError) as caught:
        models.install_model(tmp_path, "u2netp", acknowledge_experimental=True)
    assert caught.value.code == "MODEL_DOWNLOAD_FAILED"
    assert not list(tmp_path.iterdir())


def test_verification_rejects_reparse_model(tmp_path, monkeypatch, artifact):
    import stat
    from types import SimpleNamespace

    path = tmp_path / "u2netp.onnx"
    path.write_bytes(artifact)
    original = Path.lstat

    def linked(current, *args, **kwargs):
        if current == path:
            return SimpleNamespace(st_mode=stat.S_IFREG, st_file_attributes=0x400)
        return original(current, *args, **kwargs)

    monkeypatch.setattr(Path, "lstat", linked)
    with pytest.raises(AppError) as caught:
        models.verified_model_bytes(tmp_path, "u2netp")
    assert caught.value.code == "MODEL_INTEGRITY_FAILED"


def test_release_link_failure_uses_pinned_alternate(tmp_path, monkeypatch, artifact):
    calls = []

    def download(request, timeout):
        calls.append(request.full_url)
        if len(calls) == 1:
            raise models.urllib.error.HTTPError(request.full_url, 403, "unavailable", {}, None)
        return response(artifact)

    monkeypatch.setattr(models.urllib.request, "urlopen", download)
    models.install_model(tmp_path, "u2netp", acknowledge_experimental=True)
    assert calls == [models.U2NETP["source_url"], models.U2NETP["asset_api_url"]]
    assert models.verified_model_bytes(tmp_path, "u2netp") == artifact
