import time
from importlib.metadata import version
from pathlib import Path

from PIL import Image, ImageChops

from .errors import AppError
from .models import model_spec, verified_model_bytes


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


class CutoutSession:
    def __init__(self, model_dir: Path, selection: str):
        self.model_dir = model_dir
        self.selection = selection
        self.model = model_spec(selection)
        verified_model_bytes(model_dir, selection)
        self._session = None
        self.runtime_details = {}

    def _load(self, content: bytes):
        started = time.perf_counter()
        np, ort = _dependencies()
        options = ort.SessionOptions()
        options.intra_op_num_threads = 1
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
            "intra_op_threads": 1,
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
                result = image.copy()
                result.info.clear()
                result.putalpha(alpha)
        except AppError:
            raise
        except Exception as error:
            raise AppError(
                "MODEL_INFERENCE_FAILED", "本地模型推理失败，未生成成品。", 500
            ) from error
        self.runtime_details["inference_count"] += 1
        self.runtime_details["last_inference_ms"] = round((time.perf_counter() - started) * 1000, 3)
        return result
