import time
from importlib.metadata import version
from pathlib import Path

from PIL import Image, ImageChops, ImageFilter

from .errors import AppError
from .models import model_spec, verified_model_bytes

# Studio-background cleanup: only applied when the border can be modelled as a smooth
# surface and the product is clearly different from it. Busy backgrounds keep the
# model's soft mask. Weights control the quadratic background fit and how far a pixel
# may differ from it before it is treated as background (or floor shadow).
_BG_BORDER_FRACTION = 0.02
_BG_SAMPLE_LIMIT = 200_000
_BG_MAX_RESIDUAL = 15.0
_BG_MAX_DISTANCE = 60.0
_PRODUCT_MIN_DISTANCE = 60.0
_HARD_ALPHA = 0.5
_FEATHER_FRACTION = 0.0006


def _dependencies():
    try:
        import numpy as np
        import onnxruntime as ort
    except (ImportError, OSError) as error:
        raise AppError(
            "MODEL_DEPENDENCIES_UNAVAILABLE", "推理依赖无法加载，请安装已验证的 CPU 推理依赖。", 503
        ) from error
    if version("rembg") != "2.0.89":
        raise AppError("MODEL_RUNTIME_MISMATCH", "rembg 版本与已验证的适配器不符。", 503)
    return np, ort


def _input_tensor(np, image, model):
    """Match the pinned U2Net RGB preprocessing without importing matting/JIT modules."""
    with (
        image.convert("RGB") as rgb,
        rgb.resize(tuple(model["input_size"]), Image.Resampling.LANCZOS) as resized,
    ):
        rgb_values = np.asarray(resized, dtype=np.float64)
    rgb_values /= max(float(rgb_values.max()), 1e-6)
    rgb_values -= model["normalize_mean"]
    rgb_values /= model["normalize_std"]
    return np.ascontiguousarray(rgb_values.transpose(2, 0, 1)[None], dtype=np.float32)


def _postprocess_prediction(np, prediction, postprocess: str):
    if postprocess == "sigmoid_minmax":
        return 1.0 / (1.0 + np.exp(-np.clip(prediction, -60.0, 60.0)))
    return prediction


def _background_design(xs, ys, width, height):
    import numpy as np

    x = np.asarray(xs, dtype=np.float64) / width
    y = np.asarray(ys, dtype=np.float64) / height
    return np.stack([np.ones_like(x), x, y, x * x, y * y, x * y], axis=1)


def _fit_background(rgb):
    """Least-squares quadratic surface through the border; smooth studio backdrops pass."""
    import numpy as np

    height, width = rgb.shape[:2]
    band = max(4, round(min(height, width) * _BG_BORDER_FRACTION))
    ys, xs = np.mgrid[0:height, 0:width]
    edge = (ys < band) | (ys >= height - band) | (xs < band) | (xs >= width - band)
    stride = max(1, round((edge.sum() / _BG_SAMPLE_LIMIT) ** 0.5))
    sample = edge & (ys % stride == 0) & (xs % stride == 0)
    if sample.sum() < 64:
        return None
    design = _background_design(xs[sample], ys[sample], width, height)
    values = rgb[sample].astype(np.float64)
    coefficients, *_ = np.linalg.lstsq(design, values, rcond=None)
    residual = np.abs(design @ coefficients - values).max(axis=1)
    # Border objects (a hand, a prop, a table edge) must not bend the background fit.
    inliers = residual <= np.percentile(residual, 90)
    if inliers.sum() < 64:
        return None
    coefficients, *_ = np.linalg.lstsq(design[inliers], values[inliers], rcond=None)
    residual = np.abs(design @ coefficients - values).max(axis=1)
    worst = float(np.percentile(residual[inliers], 95))
    return coefficients, worst


def _surface(coefficients, xs, ys, width, height):
    import numpy as np

    shape = np.shape(xs)
    design = _background_design(np.ravel(xs), np.ravel(ys), width, height)
    return (design @ coefficients).reshape(shape + (3,))


def clean_alpha(image: Image.Image, mask: Image.Image) -> tuple[Image.Image, dict]:
    """Turn a soft studio-background mask into a crisp, hole-free product matte.

    Fits a quadratic colour surface to the border, clears pixels close to it (enclosed
    holes, floor shadows, edge spill), then hardens the remaining alpha and feathers it
    by about one pixel. Any uncertainty (non-smooth border, product colour close to the
    background, source with alpha) leaves the original soft mask untouched.
    """
    import numpy as np

    report = {"applied": False, "reason": "unchanged"}
    if image.size != mask.size:
        return mask.copy(), {**report, "reason": "size_mismatch"}
    rgba = image.convert("RGBA")
    source_alpha = np.asarray(rgba.getchannel("A"))
    if int(source_alpha.min()) < 250:
        return mask.copy(), {**report, "reason": "source_transparency"}
    rgb = np.asarray(rgba.convert("RGB"))
    fitted = _fit_background(rgb)
    if fitted is None:
        return mask.copy(), {**report, "reason": "border_too_small"}
    coefficients, residual = fitted
    if residual > _BG_MAX_RESIDUAL:
        return mask.copy(), {
            **report,
            "reason": "non_uniform_border",
            "border_residual": round(residual, 2),
        }
    alpha = np.asarray(mask).astype(np.float32) / 255.0
    height, width = rgb.shape[:2]
    grid = max(1, round((height * width / _BG_SAMPLE_LIMIT) ** 0.5))
    grid_y, grid_x = np.mgrid[0:height:grid, 0:width:grid]
    confident = alpha[grid_y, grid_x] >= 0.95
    if not confident.any():
        return mask.copy(), {**report, "reason": "empty_mask"}
    product = rgb[grid_y[confident], grid_x[confident]].astype(np.float32)
    backdrop = _surface(coefficients, grid_x[confident], grid_y[confident], width, height).astype(
        np.float32
    )
    if float(np.median(np.linalg.norm(product - backdrop, axis=1))) < _PRODUCT_MIN_DISTANCE:
        return mask.copy(), {**report, "reason": "product_near_background"}

    rows = max(1, 1024 * 1024 // max(width, 1))
    background_like = np.zeros((height, width), dtype=bool)
    for top in range(0, height, rows):
        bottom = min(height, top + rows)
        block_y, block_x = np.mgrid[top:bottom, 0:width]
        surface = _surface(coefficients, block_x, block_y, width, height).astype(np.float32)
        distance = ((rgb[top:bottom].astype(np.float32) - surface) ** 2).sum(axis=2)
        background_like[top:bottom] = distance <= _BG_MAX_DISTANCE**2

    alpha[background_like] = 0.0
    hard = ((alpha >= _HARD_ALPHA).astype(np.uint8)) * 255
    edge = Image.fromarray(hard, "L")
    feather = max(0.8, min(2.0, min(height, width) * _FEATHER_FRACTION))
    edge = edge.filter(ImageFilter.GaussianBlur(feather))
    final = ImageChops.multiply(edge, rgba.getchannel("A"))
    return final, {
        "applied": True,
        "border_residual": round(residual, 2),
        "feather_px": round(feather, 2),
        "cleared_pixels": int(background_like.sum()),
    }


class CutoutSession:
    def __init__(self, model_dir: Path, selection: str):
        self.model_dir = model_dir
        self.selection = selection
        self.model = model_spec(selection)
        self.engine_id = "local"
        verified_model_bytes(model_dir, selection)
        self._session = None
        self.runtime_details = {}

    def _load(self, content: bytes):
        started = time.perf_counter()
        np, ort = _dependencies()
        options = ort.SessionOptions()
        threads = int(self.model.get("threads", 1))
        options.intra_op_num_threads = threads
        options.inter_op_num_threads = 1
        options.execution_mode = ort.ExecutionMode.ORT_SEQUENTIAL

        selection = self.selection
        input_shape = list(self.model["input_shape"])

        try:
            session = ort.InferenceSession(
                content, sess_options=options, providers=["CPUExecutionProvider"]
            )
            providers = session.get_providers()
            if providers != ["CPUExecutionProvider"]:
                raise AppError("MODEL_RUNTIME_MISMATCH", "实验推理必须仅使用 CPU 执行器。", 503)
            inputs = session.get_inputs()
            if len(inputs) != 1 or inputs[0].shape != input_shape:
                raise AppError(
                    "MODEL_RUNTIME_MISMATCH",
                    f"模型输入与已验证的 {selection} 适配器不符。",
                    503,
                )
        except AppError:
            raise
        except Exception as error:
            raise AppError(
                "MODEL_LOAD_FAILED", "本地模型加载失败，不会下载或回退到其他模型。", 503
            ) from error
        self._np = np
        self._input_name = inputs[0].name
        self._session = session
        self.runtime_details = {
            "providers": providers,
            "rembg": version("rembg"),
            "onnxruntime": ort.__version__,
            "numpy": np.__version__,
            "intra_op_threads": threads,
            "inter_op_threads": 1,
            "session_load_ms": round((time.perf_counter() - started) * 1000, 3),
            "inference_count": 0,
        }

    def prepare(self) -> None:
        content = verified_model_bytes(self.model_dir, self.selection)
        if self._session is None:
            self._load(content)

    def cutout(self, image: Image.Image) -> Image.Image:
        if image.mode != "RGBA" or min(image.size) < 1:
            raise AppError("VALIDATION_ERROR", "推理输入必须是非空的规范化 RGBA 图片。", 422)
        self.prepare()
        np = self._np
        started = time.perf_counter()
        try:
            tensor = _input_tensor(np, image, self.model)
            outputs = self._session.run(None, {self._input_name: tensor})
            if not outputs or outputs[0].shape != tuple(self.model["output_shape"]):
                raise AppError("MODEL_OUTPUT_INVALID", "模型输出尺寸异常，未生成成品。", 500)
            prediction = outputs[0][0, 0]
            if not np.isfinite(prediction).all():
                raise AppError("MODEL_OUTPUT_INVALID", "模型输出含无效数值，未生成成品。", 500)
            prediction = _postprocess_prediction(
                np, prediction, self.model.get("postprocess", "minmax")
            )
            low, high = float(prediction.min()), float(prediction.max())
            if high - low <= 1e-8:
                raise AppError(
                    "MODEL_OUTPUT_EMPTY", "模型无法区分前景与背景，请换用清晰商品图。", 422
                )
            pixels = np.clip((prediction - low) * (255.0 / (high - low)), 0, 255).astype("uint8")
            with (
                Image.fromarray(pixels) as small,
                small.resize(image.size, Image.Resampling.LANCZOS) as mask,
                image.getchannel("A") as original_alpha,
                ImageChops.multiply(mask, original_alpha) as alpha,
            ):
                if alpha.getextrema()[1] == 0:
                    raise AppError("MODEL_OUTPUT_EMPTY", "没有检测到可见前景，未生成成品。", 422)
                cleaned, matte_report = clean_alpha(image, alpha)
                with cleaned:
                    if cleaned.getextrema()[1] == 0:
                        raise AppError(
                            "MODEL_OUTPUT_EMPTY", "没有检测到可见前景，未生成成品。", 422
                        )
                    result = image.copy()
                    result.info.clear()
                    result.putalpha(cleaned)
            self.runtime_details["matte_cleanup"] = matte_report
        except AppError:
            raise
        except Exception as error:
            raise AppError(
                "MODEL_INFERENCE_FAILED", "本地模型推理失败，未生成成品。", 500
            ) from error
        self.runtime_details["inference_count"] += 1
        self.runtime_details["last_inference_ms"] = round((time.perf_counter() - started) * 1000, 3)
        return result
