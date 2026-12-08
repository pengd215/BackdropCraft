import hashlib
import json
from pathlib import Path

import pytest

from backdropcraft import models, startup
from backdropcraft.errors import AppError


@pytest.fixture
def pinned(tmp_path, monkeypatch):
    data = b"startup-only-onnx-bytes"
    for spec in models.MODEL_SPECS.values():
        monkeypatch.setitem(spec, "bytes", len(data))
        monkeypatch.setitem(spec, "sha256", hashlib.sha256(data).hexdigest())
    root = tmp_path / "模型 目录"
    root.mkdir()
    (root / "u2netp.onnx").write_bytes(data)
    return tmp_path / "运行数据", root


def test_roundtrip_and_discovery(pinned):
    data_dir, root = pinned
    payload = startup.save(data_dir, "u2netp", root)
    assert payload["model_sha256"] == models.U2NETP["sha256"]
    assert models.available_models(root) == ["u2netp"]
    assert startup.resolve(data_dir) == {"model_selection": "u2netp", "model_dir": root}
    assert startup.clear(data_dir) is True
    assert startup.clear(data_dir) is False


def test_declined_model_is_remembered_as_an_answer(pinned):
    data_dir, _ = pinned
    startup.save(data_dir, None)
    assert startup.resolve(data_dir) == {"model_selection": None, "model_dir": None}


@pytest.mark.parametrize(
    "mutate",
    [
        lambda payload: payload.pop("model_selection"),
        lambda payload: payload.update(model_selection="bria-rmbg"),
        lambda payload: payload.update(model_dir="models"),
        lambda payload: payload.update(model_sha256="0" * 64),
        lambda payload: payload.update(version=99),
        lambda payload: payload.update(declined_model=False, model_selection=None),
    ],
)
def test_untrusted_or_stale_memory_never_enables_inference(pinned, mutate):
    data_dir, root = pinned
    startup.save(data_dir, "u2netp", root)
    path = startup.preferences_path(data_dir)
    payload = json.loads(path.read_text(encoding="utf-8"))
    mutate(payload)
    path.write_text(json.dumps(payload), encoding="utf-8")
    assert startup.resolve(data_dir) is None


def test_replaced_weight_bytes_drop_the_memory(pinned):
    data_dir, root = pinned
    startup.save(data_dir, "u2netp", root)
    (root / "u2netp.onnx").write_bytes(b"a different artifact entirely")
    assert startup.resolve(data_dir) is None


@pytest.mark.parametrize("body", ["", "{", "null", "[]", '"text"'])
def test_corrupt_memory_file_falls_back_to_asking(pinned, body):
    data_dir, _ = pinned
    data_dir.mkdir(parents=True, exist_ok=True)
    startup.preferences_path(data_dir).write_text(body, encoding="utf-8")
    assert startup.resolve(data_dir) is None


def test_save_is_atomic_and_leaves_no_temporaries(pinned):
    data_dir, root = pinned
    startup.save(data_dir, "u2netp", root)
    startup.save(data_dir, "u2netp", root)
    assert list(data_dir.iterdir()) == [startup.preferences_path(data_dir)]


def test_relative_data_dir_resolves_and_preserves_existing_files(pinned, monkeypatch):
    data_dir, root = pinned
    startup.preferences_path(data_dir).parent.mkdir(parents=True, exist_ok=True)
    sentinel = data_dir / "backdropcraft.sqlite3"
    sentinel.write_bytes(b"user history")
    monkeypatch.chdir(data_dir.parent)
    startup.save(data_dir.name, "u2netp", root)
    assert startup.resolve(Path(data_dir.name)) == {"model_selection": "u2netp", "model_dir": root}
    assert sentinel.read_bytes() == b"user history"
    assert list(data_dir.iterdir()) == [sentinel, startup.preferences_path(data_dir)]


def test_unsafe_remembered_directory_is_ignored(pinned, monkeypatch):
    data_dir, root = pinned
    startup.save(data_dir, "u2netp", root)
    path = startup.preferences_path(data_dir)
    payload = json.loads(path.read_text(encoding="utf-8"))
    payload["model_dir"] = r"\\network\share\models"
    path.write_text(json.dumps(payload), encoding="utf-8")
    assert startup.resolve(data_dir) is None


def test_unknown_selection_and_link_targets_are_refused(pinned):
    data_dir, root = pinned
    with pytest.raises(AppError) as caught:
        models.model_spec("u2net-large")
    assert caught.value.code == "MODEL_NOT_SUPPORTED"
    assert models.matches_spec(root, "u2net") is False
    assert startup.save(data_dir, "u2net", root) is not None
    assert startup.resolve(data_dir) is None  # the weight file is u2netp only
