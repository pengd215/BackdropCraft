import builtins
import hashlib
from types import SimpleNamespace

import pytest
from PIL import Image

from backdropcraft import inference, models
from backdropcraft.errors import AppError


@pytest.fixture
def model_dir(tmp_path, monkeypatch):
    data = b"verified-model-for-session-tests"
    monkeypatch.setitem(models.U2NETP, "bytes", len(data))
    monkeypatch.setitem(models.U2NETP, "sha256", hashlib.sha256(data).hexdigest())
    (tmp_path / "u2netp.onnx").write_bytes(data)
    return tmp_path


@pytest.fixture
def runtime(monkeypatch):
    np = pytest.importorskip("numpy")
    state = SimpleNamespace(
        created=[],
        calls=[],
        providers=["CPUExecutionProvider"],
        shape=[1, 3, 320, 320],
        failure=None,
        prediction=np.linspace(0, 1, 320 * 320, dtype=np.float32).reshape(1, 1, 320, 320),
    )

    class Inner:
        def __init__(self, content, sess_options, providers):
            state.created.append((content, sess_options, providers))

        def get_providers(self):
            return state.providers

        def get_inputs(self):
            return [SimpleNamespace(name="input", shape=state.shape)]

        def run(self, names, tensor):
            state.calls.append((names, tensor))
            if state.failure:
                raise state.failure
            return [state.prediction]

    ort = SimpleNamespace(
        InferenceSession=Inner,
        SessionOptions=SimpleNamespace,
        ExecutionMode=SimpleNamespace(ORT_SEQUENTIAL="sequential"),
        __version__="test-ort",
    )
    monkeypatch.setattr(inference, "_dependencies", lambda: (np, ort))
    monkeypatch.setattr(inference, "version", lambda _: "2.0.89")
    return state


def test_missing_model_fails_without_importing_runtime(tmp_path, monkeypatch):
    monkeypatch.setattr(inference, "_dependencies", lambda: pytest.fail("should not load runtime"))
    with pytest.raises(AppError) as caught:
        inference.CutoutSession(tmp_path, "u2netp")
    assert caught.value.code == "MODEL_NOT_READY"


def test_absent_runtime_is_structured(monkeypatch):
    original = builtins.__import__

    def missing(name, *args, **kwargs):
        if name == "numpy":
            raise ImportError("not installed")
        return original(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", missing)
    with pytest.raises(AppError) as caught:
        inference._dependencies()
    assert caught.value.code == "MODEL_DEPENDENCIES_UNAVAILABLE"


def test_verified_buffer_cpu_session_reused_and_original_alpha_preserved(model_dir, runtime):
    runtime.prediction[:, :, :40, :] = 0
    runtime.prediction[:, :, -40:, :] = 1
    session = inference.CutoutSession(model_dir, "u2netp")
    assert not runtime.created
    image = Image.new("RGBA", (64, 80), (12, 30, 200, 128))
    image.info["exif"] = b"private metadata"
    original = image.tobytes()
    with session.cutout(image) as first, session.cutout(image) as second:
        assert first.mode == "RGBA" and first.size == image.size
        assert first.getchannel("A").getextrema() == (0, 128)
        assert first.convert("RGB").tobytes() == image.convert("RGB").tobytes()
        assert first.tobytes() == second.tobytes()
        assert not first.info
    assert image.tobytes() == original
    assert len(runtime.created) == 1 and len(runtime.calls) == 2
    content, options, providers = runtime.created[0]
    assert content == (model_dir / "u2netp.onnx").read_bytes()
    assert providers == ["CPUExecutionProvider"]
    assert options.intra_op_num_threads == options.inter_op_num_threads == 1
    assert options.execution_mode == "sequential"
    assert session.runtime_details["inference_count"] == 2
    assert session.runtime_details["last_inference_ms"] >= 0
    assert session.model["experimental_only"] is True


@pytest.mark.parametrize("kind", ["constant", "nan", "inf", "shape", "empty_alpha", "inference"])
def test_invalid_predictions_do_not_generate_results(model_dir, runtime, kind):
    import numpy as np

    image = Image.new("RGBA", (32, 24), (0, 0, 0, 255))
    if kind == "constant":
        runtime.prediction.fill(1)
    elif kind in {"nan", "inf"}:
        runtime.prediction[0, 0, 0, 0] = float(kind)
    elif kind == "shape":
        runtime.prediction = np.zeros((1, 320, 320), dtype=np.float32)
    elif kind == "empty_alpha":
        image.putalpha(0)
    else:
        runtime.failure = RuntimeError("private runtime implementation")
    session = inference.CutoutSession(model_dir, "u2netp")
    with pytest.raises(AppError) as caught:
        session.cutout(image)
    expected = (
        "MODEL_OUTPUT_EMPTY" if kind in {"constant", "empty_alpha"} else "MODEL_OUTPUT_INVALID"
    )
    if kind == "inference":
        expected = "MODEL_INFERENCE_FAILED"
    assert caught.value.code == expected
    assert session.runtime_details["inference_count"] == 0
    assert "private runtime" not in caught.value.message


def test_model_tampering_rejected_even_when_session_already_loaded(model_dir, runtime):
    session = inference.CutoutSession(model_dir, "u2netp")
    image = Image.new("RGBA", (40, 40), "white")
    session.cutout(image).close()
    (model_dir / "u2netp.onnx").write_bytes(b"tampered")
    with pytest.raises(AppError) as caught:
        session.cutout(image)
    assert caught.value.code == "MODEL_INTEGRITY_FAILED"
    assert len(runtime.calls) == 1


@pytest.mark.parametrize("kind", ["provider", "shape", "load"])
def test_wrong_runtime_never_falls_back(model_dir, runtime, monkeypatch, kind):
    if kind == "provider":
        runtime.providers = ["CUDAExecutionProvider", "CPUExecutionProvider"]
    elif kind == "shape":
        runtime.shape = [1, 3, 1024, 1024]
    else:
        np, ort = inference._dependencies()

        def failed(*args, **kwargs):
            raise RuntimeError("invalid model")

        ort.InferenceSession = failed
        monkeypatch.setattr(inference, "_dependencies", lambda: (np, ort))
    session = inference.CutoutSession(model_dir, "u2netp")
    with pytest.raises(AppError) as caught:
        session.cutout(Image.new("RGBA", (30, 40)))
    assert caught.value.code == (
        "MODEL_LOAD_FAILED" if kind == "load" else "MODEL_RUNTIME_MISMATCH"
    )
    assert session._session is None
    assert not runtime.calls


def test_rembg_normalization_black_input_is_finite():
    np = pytest.importorskip("numpy")
    base = pytest.importorskip("rembg.sessions.base").BaseSession
    instance = SimpleNamespace(
        inner_session=SimpleNamespace(get_inputs=lambda: [SimpleNamespace(name="input")])
    )
    tensor = base.normalize(
        instance,
        Image.new("RGBA", (10, 10), "black"),
        (0.485, 0.456, 0.406),
        (0.229, 0.224, 0.225),
        (320, 320),
    )["input"]
    assert tensor.shape == (1, 3, 320, 320)
    assert tensor.dtype == np.float32
    assert np.isfinite(tensor).all()


@pytest.mark.parametrize("kind", ["black", "dark", "random", "transparent"])
def test_input_tensor_is_identical_to_reference(kind):
    np = pytest.importorskip("numpy")
    base = pytest.importorskip("rembg.sessions.base").BaseSession
    ref = SimpleNamespace(
        inner_session=SimpleNamespace(get_inputs=lambda: [SimpleNamespace(name="input")])
    )
    pixels = np.random.default_rng(42).integers(0, 256, (237, 431, 4), dtype=np.uint8)
    if kind == "black":
        pixels[:, :, :3] = 0
    if kind == "dark":
        pixels[:, :, :3] //= 9
    if kind == "transparent":
        pixels[:, :, 3] = 0
    spec = models.model_spec("u2netp")
    with Image.fromarray(pixels) as image:
        expected = base.normalize(
            ref, image, tuple(spec["normalize_mean"]), tuple(spec["normalize_std"]), (320, 320)
        )["input"]
        actual = inference._input_tensor(np, image, spec)
        assert actual.flags.c_contiguous and actual.dtype == np.float32
        np.testing.assert_array_equal(actual, expected)


def test_rembg_version_must_match_adapter(monkeypatch):
    pytest.importorskip("rembg")
    monkeypatch.setattr(inference, "version", lambda _: "0.0.0")
    with pytest.raises(AppError) as caught:
        inference._dependencies()
    assert caught.value.code == "MODEL_RUNTIME_MISMATCH"


@pytest.mark.parametrize("selection", list(models.MODEL_SELECTIONS))
def test_real_cpu_pipeline_offline(tmp_path, monkeypatch, selection):
    import json
    import os
    import socket
    import time
    from pathlib import Path

    from PIL import ImageDraw

    from backdropcraft.config import Settings
    from backdropcraft.processing import SingleImageProcessor, get_operation
    from backdropcraft.storage import Store

    directory = os.environ.get("BACKDROPCRAFT_TEST_MODEL_DIR")
    if not directory:
        pytest.skip("真实模型测试需显式设置 BACKDROPCRAFT_TEST_MODEL_DIR；不会自动下载")
    if not models.matches_spec(Path(directory).absolute(), selection):
        pytest.skip(f"本机未安装已校验的 {selection} 权重，不会自动下载")

    def no_network(*args, **kwargs):
        pytest.fail("inference must work without network")

    monkeypatch.setattr(socket.socket, "connect", no_network)
    monkeypatch.setattr(socket, "create_connection", no_network)
    source = tmp_path / "synthetic-bottle.png"
    with Image.new("RGB", (900, 1200), "#DFE5EC") as image:
        draw = ImageDraw.Draw(image)
        draw.ellipse((170, 1020, 740, 1120), fill="#B3BDC8")
        draw.rounded_rectangle((300, 200, 600, 1040), radius=70, fill="#2B7485")
        draw.rectangle((335, 130, 565, 260), fill="#233947")
        draw.rounded_rectangle((315, 490, 585, 820), radius=10, fill="#F2E5BD")
        draw.text((390, 600), "PRODUCT", fill="#233947", font_size=28)
        image.save(source)
    original = source.read_bytes()
    store = Store(Settings(data_dir=tmp_path / "journal"))
    session = inference.CutoutSession(Path(directory).absolute(), selection)
    processor = SingleImageProcessor(store, session)
    times = []
    for name in ("cold", "warm"):
        started = time.perf_counter()
        result = processor.process(source, tmp_path / name, ratio="4:3", background="#FFFFFF")
        times.append(round((time.perf_counter() - started) * 1000, 3))
        assert result["status"] == "succeeded"
        assert result["output"]["cleanup_pending"] is False
        output = Path(result["output"]["target_path"])
        assert hashlib.sha256(output.read_bytes()).hexdigest() == result["output"]["sha256"]
        assert get_operation(store, result["operation_id"])["requires_reconciliation"] is False
        with Image.open(output) as decoded:
            assert decoded.size == (1600, 1200) and decoded.mode == "RGBA"
            assert decoded.getpixel((0, 0)) == (255, 255, 255, 255)
    with Image.open(source) as image, session.cutout(image.convert("RGBA")) as cutout:
        assert cutout.getchannel("A").getextrema() == (0, 255)
    assert source.read_bytes() == original
    assert session.runtime_details["providers"] == ["CPUExecutionProvider"]
    assert session.runtime_details["inference_count"] == 3
    print(
        json.dumps(
            {
                "selection": selection,
                "cpu_pipeline_ms": times,
                "runtime": session.runtime_details,
                "synthetic_sample": str(source),
                "output": str(output),
            },
            ensure_ascii=False,
        )
    )


def _studio_product():
    from PIL import ImageDraw

    size = (120, 120)
    rgb = Image.new("RGB", size, (225, 230, 236))
    draw = ImageDraw.Draw(rgb)
    draw.rectangle((30, 30, 90, 90), fill=(24, 24, 24))
    draw.ellipse((50, 50, 70, 70), fill=(225, 230, 236))
    draw.rectangle((30, 90, 90, 104), fill=(202, 208, 214))
    image = rgb.convert("RGBA")
    mask = Image.new("L", size, 0)
    ImageDraw.Draw(mask).rectangle((28, 28, 92, 106), fill=255)
    return image, mask


def test_clean_alpha_clears_enclosed_background_and_shadow():
    image, mask = _studio_product()
    cleaned, report = inference.clean_alpha(image, mask)
    assert report["applied"] is True
    assert report["cleared_pixels"] > 0
    assert cleaned.getpixel((60, 60)) == 0  # enclosed ring hole
    assert cleaned.getpixel((60, 98)) == 0  # floor shadow
    assert cleaned.getpixel((10, 10)) == 0  # outside
    assert cleaned.getpixel((40, 40)) == 255  # solid product
    assert cleaned.getpixel((85, 85)) == 255
    partial = [
        value for value, count in enumerate(cleaned.histogram()) if 0 < value < 255 and count
    ]
    assert partial, "edge feathering should leave a thin semi-transparent seam"
    assert mask.getpixel((60, 60)) == 255, "input mask must not be mutated"


def test_clean_alpha_skips_non_uniform_background():
    image = Image.effect_noise((120, 120), 80).convert("RGB").convert("RGBA")
    mask = Image.new("L", (120, 120), 255)
    cleaned, report = inference.clean_alpha(image, mask)
    assert report["applied"] is False
    assert report["reason"] == "non_uniform_border"
    assert cleaned.tobytes() == mask.tobytes()


def test_clean_alpha_skips_products_close_to_the_background():
    image = Image.new("RGBA", (64, 64), (236, 239, 242, 255))
    mask = Image.new("L", (64, 64), 255)
    cleaned, report = inference.clean_alpha(image, mask)
    assert report["applied"] is False
    assert report["reason"] == "product_near_background"
    assert cleaned.tobytes() == mask.tobytes()


def test_clean_alpha_skips_transparent_sources():
    image = Image.new("RGBA", (64, 64), (10, 10, 10, 128))
    mask = Image.new("L", (64, 64), 255)
    cleaned, report = inference.clean_alpha(image, mask)
    assert report["applied"] is False
    assert report["reason"] == "source_transparency"
    assert cleaned.tobytes() == mask.tobytes()


def test_clean_alpha_requires_a_confident_foreground():
    image, mask = _studio_product()
    empty = Image.new("L", mask.size, 0)
    cleaned, report = inference.clean_alpha(image, empty)
    assert report["applied"] is False
    assert report["reason"] == "empty_mask"
    assert cleaned.tobytes() == empty.tobytes()


def test_birefnet_lite_spec_declares_mit_license_and_1024_input():
    spec = models.model_spec("birefnet-lite")
    assert spec["upstream_license"] == "MIT"
    assert "commercial-use" in spec["license_evidence"]
    assert spec["input_shape"] == [1, 3, 1024, 1024]
    assert spec["output_shape"] == [1, 1, 1024, 1024]
    assert spec["postprocess"] == "sigmoid_minmax"
    assert spec["threads"] == 4
    assert spec["installer_payload"] is False
    assert spec["bytes"] == 224005088
    assert spec["sha256"] == "5600024376f572a557870a5eb0afb1e5961636bef4e1e22132025467d0f03333"


def test_birefnet_prediction_uses_sigmoid_before_normalizing():
    np = pytest.importorskip("numpy")
    raw = np.array([-8.0, -1.0, 0.0, 1.0, 8.0], dtype=np.float32)
    sigmoid = inference._postprocess_prediction(np, raw, "sigmoid_minmax")
    linear = inference._postprocess_prediction(np, raw, "minmax")
    expected = 1.0 / (1.0 + np.exp(-raw))
    np.testing.assert_allclose(sigmoid, expected, rtol=1e-6)
    assert np.all(np.diff(sigmoid) > 0)
    assert not np.allclose(sigmoid, linear)


def test_birefnet_session_uses_1024_input_and_four_threads(tmp_path, monkeypatch, runtime):
    import numpy as np

    data = b"verified-birefnet-for-session-tests"
    monkeypatch.setitem(models.BIREFNET_LITE, "bytes", len(data))
    monkeypatch.setitem(models.BIREFNET_LITE, "sha256", hashlib.sha256(data).hexdigest())
    (tmp_path / models.BIREFNET_LITE["filename"]).write_bytes(data)
    runtime.shape = [1, 3, 1024, 1024]
    runtime.prediction = np.linspace(-4.0, 4.0, 1024 * 1024, dtype=np.float32).reshape(
        1, 1, 1024, 1024
    )
    session = inference.CutoutSession(tmp_path, "birefnet-lite")
    image = Image.new("RGBA", (48, 32), (20, 30, 40, 255))
    with session.cutout(image) as result:
        assert result.size == (48, 32) and result.mode == "RGBA"
        assert result.getchannel("A").getextrema()[1] > 0
    _content, options, _providers = runtime.created[0]
    assert options.intra_op_num_threads == 4 and options.intra_op_num_threads == 4
    assert runtime.calls[0][1]["input"].shape == (1, 3, 1024, 1024)
    assert session.runtime_details["intra_op_threads"] == 4
    assert session.runtime_details["inference_count"] == 1
    assert session.engine_id == "local"
