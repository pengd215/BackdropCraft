"""Bring-your-own-key cloud cutout providers. Images leave the machine only when selected."""

from __future__ import annotations

import base64
import http.client
import json
import time
import urllib.error
import urllib.parse
import urllib.request
from io import BytesIO
from uuid import uuid4

from PIL import Image, ImageChops, ImageDraw

from .credentials import CloudCredentials, validate_key
from .errors import AppError

USER_AGENT = "BackdropCraft-cloud-cutout/1.3.0"
MAX_RESPONSE_BYTES = 40 * 1024 * 1024
MAX_JSON_BYTES = 1024 * 1024
FAL_TIMEOUT_SECONDS = 120.0
_FAL_POLL_INTERVAL = 0.8

CLOUD_SPECS: dict[str, dict] = {
    "fal": {
        "id": "fal",
        "label": "fal.ai · BiRefNet v2",
        "vendor": "fal.ai",
        "model_id": "fal-birefnet-v2",
        "digest": "fal-ai/birefnet/v2|General Use (Light)|1024x1024|png|refine-foreground",
        "terms_url": "https://fal.ai/legal/terms-of-service",
        "privacy_url": "https://fal.ai/legal/privacy-policy",
        "estimate": "约 $0.02/张（以 fal.ai 账单为准）",
    },
    "photoroom": {
        "id": "photoroom",
        "label": "Photoroom 抠图",
        "vendor": "Photoroom",
        "model_id": "photoroom-remove-bg",
        "digest": "sdk.photoroom.com/v1/segment|png|rgba",
        "terms_url": "https://www.photoroom.com/terms",
        "privacy_url": "https://www.photoroom.com/privacy",
        "estimate": "约 $0.02/张（以 Photoroom 账单为准）",
    },
}
CLOUD_PROVIDERS: tuple[str, ...] = ("fal", "photoroom")


def cloud_spec(provider: str) -> dict:
    try:
        spec = CLOUD_SPECS[provider]
    except KeyError:
        raise AppError("VALIDATION_ERROR", "不支持的 API 厂商。", 422) from None
    return {
        **spec,
        "selection": provider,
        "engine_id": provider,
        "sha256": spec["digest"],
    }


def cloud_provider_status(provider: str) -> dict:
    spec = CLOUD_SPECS[provider]
    return {
        "id": provider,
        "label": spec["label"],
        "vendor": spec["vendor"],
        "estimate": spec["estimate"],
        "terms_url": spec["terms_url"],
        "privacy_url": spec["privacy_url"],
    }


class CloudCutoutSession:
    """Cutout via a provider using the user's own key; returns original pixels with cloud alpha."""

    def __init__(self, store, provider: str, key: str | None = None):
        self.provider = provider
        self.model = cloud_spec(provider)
        self.engine_id = provider
        self._store = store
        self._key = key
        self.runtime_details = {"provider": provider, "engine": "cloud"}

    def prepare(self) -> None:
        if self._key is None:
            self._key = CloudCredentials(self._store).get(self.provider)
        if not self._key:
            raise AppError("API_KEY_MISSING", "尚未配置该厂商的 API Key。", 422)

    def close(self) -> None:
        pass

    def cutout(self, image: Image.Image) -> Image.Image:
        if image.mode != "RGBA" or min(image.size) < 1:
            raise AppError("VALIDATION_ERROR", "推理输入必须是非空的规范化 RGBA 图片。", 422)
        self.prepare()
        payload, mime = upload_payload(image)
        started = time.perf_counter()
        data = call_provider(self.provider, self._key, payload, mime)
        result = apply_alpha(image, data)
        self.runtime_details["last_inference_ms"] = round((time.perf_counter() - started) * 1000, 3)
        self.runtime_details["inference_count"] = self.runtime_details.get("inference_count", 0) + 1
        return result


def upload_payload(image: Image.Image) -> tuple[bytes, str]:
    output = BytesIO()
    alpha = image.getchannel("A")
    if alpha.getextrema()[0] < 255:
        image.save(output, format="PNG")
        return output.getvalue(), "image/png"
    converted = image.convert("RGB")
    try:
        converted.save(output, format="JPEG", quality=92, optimize=True)
    finally:
        converted.close()
    return output.getvalue(), "image/jpeg"


def apply_alpha(original: Image.Image, data: bytes) -> Image.Image:
    if not data or len(data) > MAX_RESPONSE_BYTES:
        raise AppError("PROVIDER_RESPONSE_INVALID", "外部抠图服务返回的结果大小异常。", 502)
    try:
        with Image.open(BytesIO(data)) as returned:
            returned.load()
            if (
                returned.width < 1
                or returned.height < 1
                or returned.width * returned.height > 64_000_000
            ):
                raise AppError("PROVIDER_RESPONSE_INVALID", "外部抠图服务返回的图片尺寸异常。", 502)
            if returned.mode == "RGBA" or returned.mode == "LA":
                alpha = returned.getchannel("A").copy()
            elif returned.mode == "P" and "transparency" in returned.info:
                alpha = returned.convert("RGBA").getchannel("A").copy()
            else:
                raise AppError("PROVIDER_RESPONSE_INVALID", "外部抠图服务没有返回透明背景。", 502)
    except AppError:
        raise
    except Exception as error:
        raise AppError(
            "PROVIDER_RESPONSE_INVALID", "外部抠图服务返回了无法识别的图片。", 502
        ) from error
    try:
        if alpha.size != original.size:
            resized = alpha.resize(original.size, Image.Resampling.LANCZOS)
            alpha.close()
            alpha = resized
        base_alpha = original.getchannel("A")
        try:
            if base_alpha.getextrema() != (255, 255):
                alpha = ImageChops.multiply(alpha, base_alpha)
        finally:
            base_alpha.close()
        if alpha.getextrema()[1] == 0:
            raise AppError("MODEL_OUTPUT_EMPTY", "没有检测到可见前景，未生成成品。", 422)
        result = original.copy()
        result.info.clear()
        result.putalpha(alpha)
        return result
    finally:
        alpha.close()


def _read_limited(response, limit: int) -> bytes:
    data = response.read(limit + 1)
    if len(data) > limit:
        raise AppError("PROVIDER_RESPONSE_INVALID", "外部抠图服务返回的数据过大。", 502)
    return data


def _transport_error(provider: str, error: Exception) -> AppError:
    label = CLOUD_SPECS[provider]["vendor"]
    return AppError(
        "PROVIDER_UNAVAILABLE",
        f"无法连接 {label}，请检查网络、开启代理或稍后重试。",
        503,
        retryable=True,
    )


def _http_error(provider: str, code: int) -> AppError:
    label = CLOUD_SPECS[provider]["vendor"]
    if code in (401, 403):
        return AppError(
            "API_KEY_INVALID",
            f"{label} 拒绝了这个 API Key，请检查是否正确、已过期或账户额度不足。",
            422,
        )
    if code == 402:
        return AppError("API_KEY_QUOTA", f"{label} 账户余额或额度不足，请先充值。", 422)
    if code == 429:
        return AppError(
            "PROVIDER_RATE_LIMITED", f"{label} 当前请求过多，请稍后再试。", 429, retryable=True
        )
    if 400 <= code < 500:
        return AppError(
            "PROVIDER_REQUEST_REJECTED",
            f"{label} 拒绝了这张图片（HTTP {code}），请检查尺寸或格式。",
            422,
        )
    return AppError(
        "PROVIDER_UNAVAILABLE",
        f"{label} 暂时不可用（HTTP {code}），请稍后重试。",
        503,
        retryable=True,
    )


def _safe_host(url: str, allowed: tuple[str, ...], suffixes: tuple[str, ...] = ()) -> None:
    parsed = urllib.parse.urlparse(url)
    host = (parsed.hostname or "").lower()
    if (
        parsed.scheme != "https"
        or not host
        or (host not in allowed and not any(host.endswith(suffix) for suffix in suffixes))
    ):
        raise AppError("PROVIDER_RESPONSE_INVALID", "外部抠图服务返回了不受信任的地址。", 502)


def _fal_json(
    url: str, key: str, *, method: str = "GET", payload: dict | None = None, timeout: int = 30
):
    _safe_host(url, ("queue.fal.run",))
    headers = {
        "Authorization": f"Key {key}",
        "Accept": "application/json",
        "User-Agent": USER_AGENT,
    }
    data = None
    if payload is not None:
        data = json.dumps(payload).encode()
        headers["Content-Type"] = "application/json"
    request = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            raw = _read_limited(response, MAX_JSON_BYTES)
    except urllib.error.HTTPError as error:
        code = error.code
        error.close()
        raise _http_error("fal", code) from None
    except (urllib.error.URLError, TimeoutError, OSError, http.client.HTTPException) as error:
        raise _transport_error("fal", error) from None
    try:
        value = json.loads(raw)
    except ValueError:
        raise AppError(
            "PROVIDER_RESPONSE_INVALID", "外部抠图服务返回了无法识别的内容。", 502
        ) from None
    if not isinstance(value, dict):
        raise AppError("PROVIDER_RESPONSE_INVALID", "外部抠图服务返回了无法识别的内容。", 502)
    return value


def _fal_call(key: str, image: bytes, mime: str) -> bytes:
    submit_payload = {
        "image_url": f"data:{mime};base64,{base64.b64encode(image).decode('ascii')}",
        "model": "General Use (Light)",
        "operating_resolution": "1024x1024",
        "refine_foreground": True,
        "output_format": "png",
    }
    submitted = _fal_json(
        "https://queue.fal.run/fal-ai/birefnet/v2",
        key,
        method="POST",
        payload=submit_payload,
    )
    request_id = submitted.get("request_id")
    response_url = submitted.get("response_url")
    status_url = submitted.get("status_url")
    if not isinstance(request_id, str) or not request_id or not isinstance(response_url, str):
        raise AppError("PROVIDER_RESPONSE_INVALID", "外部抠图服务返回了无法识别的任务信息。", 502)
    if not isinstance(status_url, str):
        status_url = response_url + "/status"
    deadline = time.monotonic() + FAL_TIMEOUT_SECONDS
    result_url = response_url
    while True:
        status = _fal_json(status_url, key, timeout=20)
        state = status.get("status")
        if state == "COMPLETED":
            if status.get("error"):
                raise AppError(
                    "PROVIDER_REQUEST_REJECTED",
                    "外部抠图服务未能处理这张图片，请换用其他引擎或重试。",
                    422,
                )
            if isinstance(status.get("response_url"), str):
                result_url = status["response_url"]
            break
        if state not in ("IN_QUEUE", "IN_PROGRESS"):
            raise AppError("PROVIDER_RESPONSE_INVALID", "外部抠图服务返回了未知的任务状态。", 502)
        if time.monotonic() >= deadline:
            raise AppError(
                "PROVIDER_UNAVAILABLE", "外部抠图服务处理超时，请稍后重试。", 503, retryable=True
            )
        time.sleep(_FAL_POLL_INTERVAL)
    result = _fal_json(result_url, key, timeout=30)
    image_info = result.get("image")
    if not isinstance(image_info, dict):
        candidates = result.get("images")
        image_info = candidates[0] if isinstance(candidates, list) and candidates else None
    url = image_info.get("url") if isinstance(image_info, dict) else None
    if not isinstance(url, str):
        raise AppError("PROVIDER_RESPONSE_INVALID", "外部抠图服务没有返回结果图片。", 502)
    _safe_host(url, ("fal.media", "fal.run"), (".fal.media", ".fal.run"))
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            return _read_limited(response, MAX_RESPONSE_BYTES)
    except urllib.error.HTTPError as error:
        code = error.code
        error.close()
        raise _http_error("fal", code) from None
    except (urllib.error.URLError, TimeoutError, OSError, http.client.HTTPException) as error:
        raise _transport_error("fal", error) from None


def _multipart(fields: dict[str, str], filename: str, content_type: str, content: bytes):
    boundary = "----BackdropCraft" + uuid4().hex
    chunks: list[bytes] = []
    for name, value in fields.items():
        chunks.append(
            (
                f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n{value}\r\n'
            ).encode()
        )
    chunks.append(
        (
            f"--{boundary}\r\n"
            f'Content-Disposition: form-data; name="image_file"; filename="{filename}"\r\n'
            f"Content-Type: {content_type}\r\n\r\n"
        ).encode()
    )
    chunks.append(content)
    chunks.append(f"\r\n--{boundary}--\r\n".encode())
    return b"".join(chunks), f"multipart/form-data; boundary={boundary}"


def _photoroom_call(key: str, image: bytes, mime: str) -> bytes:
    filename = "image.png" if mime == "image/png" else "image.jpg"
    body, content_type = _multipart({"format": "png", "channels": "rgba"}, filename, mime, image)
    request = urllib.request.Request(
        "https://sdk.photoroom.com/v1/segment",
        data=body,
        method="POST",
        headers={
            "x-api-key": key,
            "Accept": "image/png, application/json",
            "Content-Type": content_type,
            "User-Agent": USER_AGENT,
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=90) as response:
            mime_type = (response.headers.get("Content-Type") or "").lower()
            data = _read_limited(response, MAX_RESPONSE_BYTES)
    except urllib.error.HTTPError as error:
        code = error.code
        error.close()
        raise _http_error("photoroom", code) from None
    except (urllib.error.URLError, TimeoutError, OSError, http.client.HTTPException) as error:
        raise _transport_error("photoroom", error) from None
    if "json" in mime_type:
        raise AppError("PROVIDER_RESPONSE_INVALID", "外部抠图服务没有返回图片结果。", 502)
    return data


def call_provider(provider: str, key: str, image: bytes, mime: str) -> bytes:
    if provider == "fal":
        return _fal_call(key, image, mime)
    if provider == "photoroom":
        return _photoroom_call(key, image, mime)
    raise AppError("VALIDATION_ERROR", "不支持的 API 厂商。", 422)


def test_image() -> Image.Image:
    image = Image.new("RGB", (256, 256), (246, 246, 246))
    draw = ImageDraw.Draw(image)
    draw.rounded_rectangle((64, 52, 192, 204), radius=24, fill=(28, 52, 96))
    return image.convert("RGBA")


def test_connection(provider: str, key: str) -> int:
    key = validate_key(key)
    image = test_image()
    try:
        payload, mime = upload_payload(image)
        started = time.perf_counter()
        data = call_provider(provider, key, payload, mime)
        result = apply_alpha(image, data)
        try:
            low, high = result.getchannel("A").getextrema()
        finally:
            result.close()
        if high <= 20 or low >= 235:
            raise AppError(
                "PROVIDER_RESPONSE_INVALID", "外部服务返回的结果未包含有效透明区域。", 502
            )
        return round((time.perf_counter() - started) * 1000)
    finally:
        image.close()
