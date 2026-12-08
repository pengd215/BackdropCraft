from __future__ import annotations

import hashlib
import json
import os
import sqlite3
from contextlib import contextmanager
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest
from PIL import Image, ImageCms, PngImagePlugin

from backdropcraft import processing
from backdropcraft.config import Settings
from backdropcraft.errors import AppError
from backdropcraft.images import LAYOUT_PROFILE
from backdropcraft.processing import SingleImageProcessor, get_operation
from backdropcraft.storage import Store

PRODUCT_COLOR = (180, 30, 60, 255)


class FakeSession:
    """Deterministic Alpha changes test orchestration, not real AI cutout quality."""

    def __init__(self):
        self.model = {"id": "unit-test-cutout", "sha256": "a" * 64}
        self.runtime_details = {"provider": "test-only", "device": "cpu"}
        self.calls = []
        self.on_cutout = None

    def cutout(self, image):
        with image.getchannel("A") as alpha:
            self.calls.append(
                {
                    "size": image.size,
                    "mode": image.mode,
                    "info": dict(image.info),
                    "exif": dict(image.getexif()),
                    "alpha": alpha.getextrema(),
                }
            )
        if self.on_cutout is not None:
            result = self.on_cutout(image)
            if result is not None:
                return result
        result = image.copy()
        with Image.new("L", image.size, 0) as alpha:
            alpha.paste(
                255,
                (image.width // 3, image.height // 3, 2 * image.width // 3, 2 * image.height // 3),
            )
            result.putalpha(alpha)
        return result


def write_image(path, size=(9, 12), color=PRODUCT_COLOR, **options):
    with Image.new("RGBA", size, color) as image:
        image.save(path, "PNG", **options)
    return path


@pytest.fixture
def job(tmp_path):
    source = tmp_path / "商品 原图.png"
    with Image.new("RGBA", (9, 12), PRODUCT_COLOR) as image:
        image.putpixel((4, 6), (255, 255, 255, 255))
        image.save(source, "PNG")
    store = Store(Settings(data_dir=tmp_path / "本地数据"))
    session = FakeSession()
    output_root = tmp_path / "成品 目录" / "单图"
    return SimpleNamespace(
        source=source,
        output_root=output_root,
        target=output_root / (source.name + ".png"),
        store=store,
        session=session,
        processor=SingleImageProcessor(store, session),
    )


def run(job, **kwargs):
    return job.processor.process(job.source, job.output_root, **kwargs)


def raw_operation(store, operation_id):
    with store.connect() as connection:
        row = connection.execute(
            "SELECT * FROM image_operations WHERE id = ?", (operation_id,)
        ).fetchone()
    assert row is not None
    return {
        key: json.loads(row[key]) if row[key] is not None else None
        for key in ("metadata", "intent", "receipt")
    }


def operation_count(store):
    with store.connect() as connection:
        return connection.execute("SELECT count(*) FROM image_operations").fetchone()[0]


def restarted_operation(job, operation_id):
    return get_operation(Store(job.store.settings), operation_id)


def fail(job, code, **kwargs):
    with pytest.raises(AppError) as caught:
        run(job, **kwargs)
    error = caught.value
    assert error.code == code
    assert error.message
    json.dumps(error.payload("test-request"))
    references = [item for item in error.details if item.get("reason") == "operation_record"]
    assert len(references) == 1
    record = restarted_operation(job, references[0]["operation_id"])
    return error, record


def assert_uncommitted(job, record, code):
    assert record["status"] == "failed"
    assert record["output"] is None
    assert record["commit_intent"] is None
    assert record["commit_receipt"] is None
    assert record["requires_reconciliation"] is False
    assert record["error"]["code"] == code
    assert record["finished_at"] is not None
    assert record["elapsed_ms"] >= 0
    assert not job.output_root.exists()


@pytest.mark.parametrize("ratio, size", [("original", (9, 12)), ("4:3", (16, 12))])
@pytest.mark.parametrize("background_kind", ["solid", "image"])
def test_background_and_canvas_use_actual_fake_cutout(job, tmp_path, ratio, size, background_kind):
    background = "#FFFFFF"
    background_color = (255, 255, 255, 255)
    if background_kind == "image":
        background = tmp_path / "背景.png"
        background_color = (22, 44, 88, 255)
        with Image.new("RGBA", (48, 12), "red") as image:
            image.paste(background_color, (16, 0, 32, 12))
            image.paste("blue", (32, 0, 48, 12))
            image.save(background, "PNG")
    before = job.source.read_bytes()
    result = run(job, background=background, ratio=ratio)
    assert result["status"] == "succeeded"
    assert result["stage"] == "completed"
    assert result["error"] is None
    assert result["warnings"] == []
    assert len(job.session.calls) == 1
    assert job.session.calls[0]["alpha"] == (255, 255)
    with Image.open(job.target) as output:
        output.load()
        assert output.format == "PNG"
        assert output.mode == "RGBA"
        assert output.size == size
        offset = (size[0] - 9) // 2
        assert output.getpixel((0, 0)) == background_color
        assert output.getpixel((size[0] - 1, size[1] - 1)) == background_color
        # This point is inside the original opaque input, but outside the fake mask.
        assert output.getpixel((offset, 0)) == background_color
        assert output.getpixel((offset + 3, 4)) == PRODUCT_COLOR
        assert output.getpixel((offset + 4, 6)) == (255, 255, 255, 255)
    assert job.source.read_bytes() == before
    snapshot = result["snapshot"]
    assert (snapshot["output_width"], snapshot["output_height"]) == size
    assert snapshot["ratio"] == ratio
    if background_kind == "image":
        digest = hashlib.sha256(background.read_bytes()).hexdigest()
        assert snapshot["background"] == {"content_sha256": digest}
        assert result["inputs"]["background"]["content_sha256"] == digest
    else:
        assert snapshot["background"] == background
        assert "background" not in result["inputs"]


@pytest.mark.parametrize("roles", [("logo",), ("watermark",), ("logo", "watermark")])
def test_opaque_overlays_require_confirmation_before_inference(job, tmp_path, roles):
    write_image(job.source, size=(100, 100))
    colors = {"logo": (255, 0, 0, 255), "watermark": (0, 255, 0, 255)}
    assets = {role: write_image(tmp_path / f"{role}.png", (10, 5), colors[role]) for role in roles}
    originals = {path: path.read_bytes() for path in assets.values()}
    with pytest.raises(AppError) as caught:
        run(job, **assets)
    assert caught.value.code == "WARNINGS_NOT_ACKNOWLEDGED"
    assert caught.value.status == 409
    assert caught.value.details == [
        {"field": f"/{role}", "reason": "OPAQUE_OVERLAY"} for role in roles
    ]
    assert job.session.calls == []
    assert operation_count(job.store) == 0
    assert not job.output_root.exists()

    result = run(job, **assets, background="#0000FF", acknowledge_opaque_overlays=True)
    assert result["status"] == "succeeded"
    assert [warning["role"] for warning in result["warnings"]] == list(roles)
    assert all(warning["code"] == "OPAQUE_OVERLAY" for warning in result["warnings"])
    assert all(result["inputs"][role]["has_alpha"] is False for role in roles)
    with Image.open(job.target) as output:
        if "logo" in roles:
            assert output.getpixel((96, 3)) == (255, 0, 0, 255)
        if "watermark" in roles:
            assert output.getpixel((96, 96)) == (0, 64, 191, 255)
    assert {path: path.read_bytes() for path in assets.values()} == originals
    stored = restarted_operation(job, result["operation_id"])
    assert stored["warnings"] == result["warnings"]


def test_translucent_overlays_do_not_require_confirmation(job, tmp_path):
    write_image(job.source, size=(100, 100))
    logo = write_image(tmp_path / "logo.png", (10, 5), (255, 0, 0, 128))
    watermark = write_image(tmp_path / "watermark.png", (10, 5), (0, 255, 0, 128))
    result = run(job, background="#0000FF", logo=logo, watermark=watermark)
    assert result["warnings"] == []
    assert result["inputs"]["logo"]["has_alpha"] is True
    assert result["inputs"]["watermark"]["has_alpha"] is True
    with Image.open(job.target) as output:
        assert output.getpixel((96, 3)) == (128, 0, 127, 255)
        assert output.getpixel((96, 96)) == (0, 32, 223, 255)


def test_input_is_oriented_and_metadata_stripped_without_modifying_source(job):
    exif = Image.Exif()
    exif[274] = 6
    exif[315] = "private author"
    profile = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()
    text = PngImagePlugin.PngInfo()
    text.add_text("Comment", "private source comment")
    write_image(job.source, exif=exif, icc_profile=profile, pnginfo=text)
    before = job.source.read_bytes()
    stat_before = job.source.stat()
    result = run(job)
    assert job.session.calls == [
        {"size": (12, 9), "mode": "RGBA", "info": {}, "exif": {}, "alpha": (255, 255)}
    ]
    with Image.open(job.target) as output:
        output.load()
        assert output.size == (12, 9)
        assert output.info == {}
        assert not output.getexif()
    assert result["inputs"]["product"]["content_sha256"] == hashlib.sha256(before).hexdigest()
    assert result["inputs"]["product"]["width"] == 12
    assert result["inputs"]["product"]["height"] == 9
    assert job.source.read_bytes() == before
    stat_after = job.source.stat()
    assert stat_after.st_mtime_ns == stat_before.st_mtime_ns
    assert (stat_after.st_dev, stat_after.st_ino) == (stat_before.st_dev, stat_before.st_ino)
    with Image.open(job.source) as original:
        assert original.getexif()[274] == 6
        assert original.info["icc_profile"] == profile
        assert original.info["Comment"] == "private source comment"


def test_second_run_never_overwrites_completed_output(job):
    first = run(job)
    output_before = job.target.read_bytes()
    stat_before = job.target.stat()
    stored_before = restarted_operation(job, first["operation_id"])
    with pytest.raises(AppError) as caught:
        run(job, background="#000000")
    assert caught.value.code == "OUTPUT_CONFLICT"
    assert caught.value.status == 409
    assert len(job.session.calls) == 1
    assert operation_count(job.store) == 1
    assert job.target.read_bytes() == output_before
    assert job.target.stat().st_mtime_ns == stat_before.st_mtime_ns
    assert job.target.stat().st_ino == stat_before.st_ino
    assert restarted_operation(job, first["operation_id"]) == stored_before
    assert list(job.output_root.iterdir()) == [job.target]


@pytest.mark.parametrize("role", ["product", "background", "logo", "watermark"])
def test_input_or_material_changed_during_inference_prevents_output(job, tmp_path, role):
    assets = {
        name: write_image(tmp_path / f"{name}.png", color=(1, 2, 3, 128))
        for name in ("background", "logo", "watermark")
    }
    paths = {"product": job.source, **assets}
    before = {name: path.read_bytes() for name, path in paths.items()}

    def change_input(image):
        write_image(paths[role], color=(4, 5, 6, 128))

    job.session.on_cutout = change_input
    error, record = fail(job, "INPUT_CHANGED", **assets)
    assert error.status == 409
    assert len(job.session.calls) == 1
    assert_uncommitted(job, record, "INPUT_CHANGED")
    assert record["inputs"][role]["content_sha256"] == hashlib.sha256(before[role]).hexdigest()
    assert paths[role].read_bytes() != before[role]
    for name, path in paths.items():
        if name != role:
            assert path.read_bytes() == before[name]


@pytest.mark.parametrize("structured", [True, False])
def test_model_errors_are_recorded_without_committing(job, structured):
    original = job.source.read_bytes()
    failure = (
        AppError("MODEL_UNAVAILABLE", "测试模型不可用。", 503)
        if structured
        else RuntimeError("private runtime diagnostic")
    )

    def model_error(image):
        raise failure

    job.session.on_cutout = model_error
    code = "MODEL_UNAVAILABLE" if structured else "IMAGE_PROCESSING_FAILED"
    error, record = fail(job, code)
    assert error.status == (503 if structured else 500)
    assert_uncommitted(job, record, code)
    assert job.source.read_bytes() == original
    assert "private runtime diagnostic" not in json.dumps(record)
    if structured:
        assert error is failure


@pytest.mark.parametrize(
    "mode, size",
    [("RGB", (9, 12)), ("L", (9, 12)), ("RGBA", (8, 12)), ("RGBA", (9, 11)), ("RGBA", (0, 12))],
)
def test_invalid_model_output_mode_or_dimensions_are_rejected(job, mode, size):
    job.session.on_cutout = lambda image: Image.new(mode, size)
    error, record = fail(job, "MODEL_OUTPUT_INVALID")
    assert error.status == 500
    assert_uncommitted(job, record, "MODEL_OUTPUT_INVALID")


@pytest.mark.parametrize(
    "ratio, output_pixels, code",
    [
        ("16:9", 1000, "VALIDATION_ERROR"),
        ("original", 0, "VALIDATION_ERROR"),
        ("original", 100, "PIXEL_LIMIT_EXCEEDED"),
        ("4:3", 108, "PIXEL_LIMIT_EXCEEDED"),
    ],
)
def test_invalid_canvas_settings_are_rejected_before_inference(job, ratio, output_pixels, code):
    job.store = Store(Settings(data_dir=job.store.root, output_pixels=output_pixels))
    job.processor = SingleImageProcessor(job.store, job.session)
    with pytest.raises(AppError) as caught:
        run(job, ratio=ratio)
    assert caught.value.code == code
    assert job.session.calls == []
    assert operation_count(job.store) == 0
    assert not job.output_root.exists()


def test_real_intent_and_receipt_are_committed_in_order_and_survive_restart(job, monkeypatch):
    real_write = processing.write_png_no_replace
    events = []
    observed = {}

    def observe_write(image, target, *, operation_id, record_intent, record_committed):
        def intent(record):
            assert not target.exists()
            assert Path(record["temp_path"]).is_file()
            record_intent(record)
            row = raw_operation(job.store, operation_id)
            assert row["metadata"]["status"] == "commit_pending"
            assert row["intent"] == record
            assert row["receipt"] is None
            observed["intent"] = deepcopy(record)
            events.append("intent")

        def committed(record):
            assert target.is_file()
            assert os.path.samefile(target, record["temp_path"])
            record_committed(record)
            row = raw_operation(job.store, operation_id)
            assert row["metadata"]["status"] == "succeeded"
            assert row["receipt"] == record
            observed["receipt"] = deepcopy(record)
            events.append("receipt")

        return real_write(
            image,
            target,
            operation_id=operation_id,
            record_intent=intent,
            record_committed=committed,
        )

    monkeypatch.setattr(processing, "write_png_no_replace", observe_write)
    result = run(job)
    assert events == ["intent", "receipt"]
    operation_id = result["operation_id"]
    stored = restarted_operation(job, operation_id)
    raw = raw_operation(job.store, operation_id)
    assert stored["status"] == "succeeded"
    assert stored["requires_reconciliation"] is False
    assert stored["commit_intent"] == raw["intent"] == observed["intent"]
    assert stored["commit_receipt"] == raw["receipt"] == observed["receipt"]
    receipt = stored["commit_receipt"]
    assert stored["output"] == receipt
    assert result["output"] == receipt | {"cleanup_pending": False}
    assert stored["finished_at"] == receipt["committed_at"]
    assert stored["elapsed_ms"] >= 0
    assert stored["runtime"] == job.session.runtime_details
    assert stored["snapshot"]["model"] == job.session.model
    assert stored["snapshot"]["pipeline_version"] == processing.PIPELINE_VERSION
    assert stored["snapshot"]["layout_profile"] == LAYOUT_PROFILE
    assert stored["snapshot"]["target_path"] == str(job.target)
    assert receipt["operation_id"] == operation_id
    assert receipt["target_path"] == str(job.target)
    assert receipt["sha256"] == hashlib.sha256(job.target.read_bytes()).hexdigest()
    assert receipt["bytes"] == job.target.stat().st_size
    assert (receipt["width"], receipt["height"], receipt["mode"], receipt["format"]) == (
        9,
        12,
        "RGBA",
        "PNG",
    )
    assert receipt["target_identity"] == {
        "device": job.target.stat().st_dev,
        "inode": job.target.stat().st_ino,
    }
    assert receipt["temp_identity"] == receipt["target_identity"]
    assert stored["commit_intent"]["sha256"] == receipt["sha256"]
    assert "committed_at" not in stored["commit_intent"]
    assert not Path(receipt["temp_path"]).exists()


@pytest.mark.parametrize("callback", ["record_intent", "record_committed"])
@pytest.mark.parametrize("when", ["before", "after"])
def test_callback_failures_preserve_durable_commit_facts(job, monkeypatch, callback, when):
    real_write = processing.write_png_no_replace

    def failing_write(image, target, *, operation_id, record_intent, record_committed):
        callbacks = {"record_intent": record_intent, "record_committed": record_committed}
        original = callbacks[callback]

        def interrupted(record):
            if when == "before":
                raise RuntimeError("injected before callback")
            original(record)
            raise RuntimeError("injected after callback")

        callbacks[callback] = interrupted
        return real_write(image, target, operation_id=operation_id, **callbacks)

    monkeypatch.setattr(processing, "write_png_no_replace", failing_write)
    code = "OUTPUT_INTENT_UNRECORDED" if callback == "record_intent" else "OUTPUT_COMMIT_UNRECORDED"
    _, stored = fail(job, code)
    has_intent = callback == "record_committed" or when == "after"
    has_receipt = callback == "record_committed" and when == "after"
    assert (stored["commit_intent"] is not None) is has_intent
    assert (stored["commit_receipt"] is not None) is has_receipt
    assert stored["requires_reconciliation"] is has_intent
    assert stored["status"] == ("interrupted" if has_intent else "failed")
    assert stored["error"]["code"] == code
    if has_receipt:
        assert stored["output"] == stored["commit_receipt"]
    else:
        assert stored["output"] is None
    if callback == "record_committed":
        temp = Path(stored["commit_intent"]["temp_path"])
        assert job.target.is_file() and temp.is_file()
        assert os.path.samefile(job.target, temp)
        assert (
            hashlib.sha256(job.target.read_bytes()).hexdigest() == stored["commit_intent"]["sha256"]
        )
    else:
        assert not job.target.exists()
        assert list(job.output_root.iterdir()) == []


def test_receipt_transaction_rollback_does_not_leak_success_into_metadata(job, monkeypatch):
    real_connect = job.store.connect
    injected = False

    @contextmanager
    def fail_receipt_commit():
        nonlocal injected
        with real_connect() as connection:
            yield connection
            row = connection.execute(
                "SELECT receipt FROM image_operations WHERE receipt IS NOT NULL"
            ).fetchone()
            if row is not None and not injected:
                injected = True
                # UPDATE succeeded, but leaving the real transaction rolls it back.
                raise sqlite3.OperationalError("injected receipt transaction failure")

    monkeypatch.setattr(job.store, "connect", fail_receipt_commit)
    _, stored = fail(job, "OUTPUT_COMMIT_UNRECORDED")
    assert injected
    assert stored["status"] == "interrupted"
    assert stored["output"] is None
    assert stored["commit_receipt"] is None
    assert stored["commit_intent"] is not None
    assert stored["requires_reconciliation"] is True
    assert stored["error"]["code"] == "OUTPUT_COMMIT_UNRECORDED"
    raw = raw_operation(Store(job.store.settings), stored["operation_id"])
    assert raw["metadata"]["output"] is None
    assert raw["receipt"] is None
    temp = Path(stored["commit_intent"]["temp_path"])
    assert os.path.samefile(job.target, temp)
    assert hashlib.sha256(job.target.read_bytes()).hexdigest() == stored["commit_intent"]["sha256"]


def test_output_changed_after_receipt_requires_reconciliation_without_erasing_receipt(
    job, monkeypatch
):
    real_write = processing.write_png_no_replace
    recorded = {}

    def tampering_write(image, target, *, operation_id, record_intent, record_committed):
        def committed(record):
            record_committed(record)
            recorded.update(deepcopy(record))
            target.write_bytes(b"external change after durable receipt")

        return real_write(
            image,
            target,
            operation_id=operation_id,
            record_intent=record_intent,
            record_committed=committed,
        )

    monkeypatch.setattr(processing, "write_png_no_replace", tampering_write)
    _, stored = fail(job, "OUTPUT_CHANGED")
    assert stored["status"] == "interrupted"
    assert stored["requires_reconciliation"] is True
    assert stored["error"]["code"] == "OUTPUT_CHANGED"
    assert stored["commit_receipt"] == recorded
    assert stored["commit_intent"]["sha256"] == recorded["sha256"]
    assert raw_operation(job.store, stored["operation_id"])["receipt"] == recorded
    assert job.target.read_bytes() == b"external change after durable receipt"
    assert hashlib.sha256(job.target.read_bytes()).hexdigest() != recorded["sha256"]
    assert Path(recorded["temp_path"]).is_file()
    assert restarted_operation(job, stored["operation_id"]) == stored


def test_restart_with_intent_but_no_receipt_keeps_evidence_for_reconciliation(job, monkeypatch):
    real_write = processing.write_png_no_replace
    recorded = {}

    def crashing_write(image, target, *, operation_id, record_intent, record_committed):
        def crash_after_intent(record):
            record_intent(record)
            recorded.update(deepcopy(record))
            raise SystemExit("simulated process termination")

        return real_write(
            image,
            target,
            operation_id=operation_id,
            record_intent=crash_after_intent,
            record_committed=record_committed,
        )

    monkeypatch.setattr(processing, "write_png_no_replace", crashing_write)
    with pytest.raises(SystemExit, match="simulated process termination"):
        run(job)
    temp = Path(recorded["temp_path"])
    evidence = temp.read_bytes()
    stored = restarted_operation(job, recorded["operation_id"])
    assert stored["status"] == "commit_pending"
    assert stored["commit_intent"] == recorded
    assert stored["commit_receipt"] is None
    assert stored["output"] is None
    assert stored["requires_reconciliation"] is True
    assert not job.target.exists()
    assert temp.read_bytes() == evidence
    assert hashlib.sha256(evidence).hexdigest() == recorded["sha256"]


def test_cli_show_reads_persisted_receipt(job, monkeypatch, capsys):
    result = run(job)
    monkeypatch.setattr(
        processing.sys,
        "argv",
        [
            "backdropcraft.processing",
            "show",
            "--operation-id",
            result["operation_id"],
            "--data-dir",
            str(job.store.root),
        ],
    )
    processing.main()
    captured = capsys.readouterr()
    record = json.loads(captured.out)
    assert captured.err == ""
    assert record["status"] == "succeeded"
    assert record["commit_receipt"]["sha256"] == result["output"]["sha256"]
    assert record["requires_reconciliation"] is False


def test_cli_missing_model_is_json_error_without_output(job, tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(
        processing.sys,
        "argv",
        [
            "backdropcraft.processing",
            "run",
            "--input",
            str(job.source),
            "--output-root",
            str(job.output_root),
            "--model",
            "u2netp",
            "--model-dir",
            str(tmp_path / "missing-models"),
            "--data-dir",
            str(job.store.root),
        ],
    )
    with pytest.raises(SystemExit) as caught:
        processing.main()
    assert caught.value.code == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert json.loads(captured.err)["error"]["code"] == "MODEL_NOT_READY"
    assert not job.output_root.exists()
    assert operation_count(job.store) == 0


def test_unknown_operation_is_not_found(job):
    with pytest.raises(AppError) as caught:
        get_operation(job.store, uuid4().hex)
    assert caught.value.code == "NOT_FOUND"
    assert caught.value.status == 404
