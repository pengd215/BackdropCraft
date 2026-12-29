import re
import struct
import warnings
from dataclasses import dataclass
from io import BytesIO

from PIL import Image, ImageCms, ImageEnhance, ImageOps, UnidentifiedImageError

from .errors import AppError

LAYOUT_PROFILE = {
    "id": "layout-product-v2",
    "product": {
        "max_width_fraction": 0.62,
        "max_height_fraction": 0.58,
        "center_x_fraction": 0.50,
        "center_y_fraction": 0.57,
    },
    "logo": {
        "anchor": "top_left",
        "width_fraction": 0.24,
        "margin_x_fraction": 0.06,
        "margin_y_fraction": 0.035,
        "opacity": 1.0,
    },
    "watermark": {
        "anchor": "center",
        "width_fraction": 0.41,
        "center_x_fraction": 0.50,
        "center_y_fraction": 0.482,
        "opacity": 0.12,
        "faint_alpha_max": 64,
        "below_product": False,
    },
}
_OVERLAY_MAX_HEIGHT_FRACTION = 0.90
_ALLOWED_FORMATS = {"JPEG", "PNG", "BMP", "WEBP"}


@dataclass
class DecodedImage:
    image: Image.Image
    format: str
    has_alpha: bool


def _positive_integer(value: int, field: str) -> None:
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise AppError(
            "VALIDATION_ERROR",
            f"{field} 必须是正整数。",
            details=[{"field": f"/{field}", "reason": "positive_integer_required"}],
        )


def _check_pixels(width: int, height: int, max_pixels: int) -> None:
    if width * height > max_pixels:
        raise AppError("PIXEL_LIMIT_EXCEEDED", "图片或输出画布超出像素限制。")


def _rgba_srgb(image: Image.Image) -> Image.Image:
    alpha = image.convert("RGBA").getchannel("A")
    profile = image.info.get("icc_profile")
    if profile:
        source = ImageCms.ImageCmsProfile(BytesIO(profile))
        mode = image.mode if image.mode in {"RGB", "CMYK", "LAB", "L"} else "RGB"
        if image.mode == "LA":
            mode = "L"
        rgb = ImageCms.profileToProfile(
            image.convert(mode), source, ImageCms.createProfile("sRGB"), outputMode="RGB"
        )
    else:
        rgb = image.convert("RGB")
    rgba = rgb.convert("RGBA")
    rgba.putalpha(alpha)
    rgba.info.clear()
    return rgba


def decode_image(
    data: bytes, max_bytes: int = 26214400, max_pixels: int = 24000000
) -> DecodedImage:
    _positive_integer(max_bytes, "max_bytes")
    _positive_integer(max_pixels, "max_pixels")
    if not isinstance(data, bytes):
        raise AppError("VALIDATION_ERROR", "图片内容必须是 bytes。")
    if len(data) > max_bytes:
        raise AppError("UPLOAD_TOO_LARGE", "图片文件超出字节限制。", status=413)
    if data.lstrip(b"\xef\xbb\xbf \t\r\n").startswith(b"<"):
        raise AppError("UNSUPPORTED_IMAGE_FORMAT", "不支持 SVG 或其他标记文档。", status=415)
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            warnings.filterwarnings("error", message="Invalid APNG.*", category=UserWarning)
            with Image.open(BytesIO(data)) as source:
                image_format = source.format
                if image_format not in _ALLOWED_FORMATS:
                    raise AppError(
                        "UNSUPPORTED_IMAGE_FORMAT",
                        "仅支持 JPEG、PNG、BMP 和静态 WebP。",
                        status=415,
                    )
                _check_pixels(*source.size, max_pixels)
                if (
                    getattr(source, "n_frames", 1) != 1
                    or getattr(source, "is_animated", False)
                    or source.get_format_mimetype() == "image/apng"
                    or (image_format == "WEBP" and data[12:16] == b"VP8X" and data[20] & 2)
                ):
                    raise AppError("UNSUPPORTED_IMAGE_FORMAT", "不支持动画或多页图片。", status=415)
                if image_format == "PNG" and not data.endswith(b"\x00\x00\x00\x00IEND\xaeB`\x82"):
                    raise AppError("INVALID_IMAGE", "PNG 文件结束块缺失或损坏。")
                source.verify()
            with Image.open(BytesIO(data)) as source:
                source.load()
                oriented = ImageOps.exif_transpose(source)
                rgba = _rgba_srgb(oriented)
        return DecodedImage(rgba, image_format.lower(), rgba.getchannel("A").getextrema()[0] < 255)
    except AppError:
        raise
    except (Image.DecompressionBombError, Image.DecompressionBombWarning) as exc:
        raise AppError("PIXEL_LIMIT_EXCEEDED", "图片超出安全解码像素限制。") from exc
    except (
        UnidentifiedImageError,
        OSError,
        ValueError,
        SyntaxError,
        EOFError,
        struct.error,
        OverflowError,
        UserWarning,
        ImageCms.PyCMSError,
    ) as exc:
        raise AppError("INVALID_IMAGE", "图片损坏或无法安全解码。") from exc


def thumbnail_png(image: Image.Image, edge: int = 256) -> bytes:
    _positive_integer(edge, "edge")
    thumbnail = image.convert("RGBA")
    thumbnail.thumbnail((edge, edge), Image.Resampling.LANCZOS)
    thumbnail.info.clear()
    output = BytesIO()
    thumbnail.save(output, format="PNG", exif=b"", icc_profile=None)
    return output.getvalue()


def canvas_size(
    width: int, height: int, ratio: str = "original", max_pixels: int = 48000000
) -> tuple[int, int]:
    _positive_integer(width, "width")
    _positive_integer(height, "height")
    _positive_integer(max_pixels, "max_pixels")
    _check_pixels(width, height, max_pixels)
    if ratio == "original":
        return width, height
    if ratio == "1:1":
        side = max(width, height)
        _check_pixels(side, side, max_pixels)
        return side, side
    if ratio != "4:3":
        raise AppError(
            "VALIDATION_ERROR",
            "当前仅支持 original、1:1 和 4:3 比例。",
            details=[{"field": "/ratio", "reason": "unsupported_ratio"}],
        )
    factor = max((width + 3) // 4, (height + 2) // 3)
    size = (4 * factor, 3 * factor)
    _check_pixels(*size, max_pixels)
    return size


def _trimmed(image: Image.Image) -> Image.Image:
    """Drop transparent padding so authored overlay/asset placements stay honest."""
    rgba = image.convert("RGBA")
    box = rgba.getchannel("A").getbbox()
    return rgba.crop(box) if box is not None else rgba


def _resized_layer(overlay: Image.Image, target_width: int, max_height: int, opacity: float):
    layer = _trimmed(overlay)
    scale = min(target_width / layer.width, max_height / layer.height)
    size = (max(1, round(layer.width * scale)), max(1, round(layer.height * scale)))
    layer = layer.resize(size, Image.Resampling.LANCZOS)
    if opacity != 1:
        layer.putalpha(layer.getchannel("A").point([round(a * opacity) for a in range(256)]))
    return layer


def _place_logo(canvas: Image.Image, overlay: Image.Image) -> None:
    profile = LAYOUT_PROFILE["logo"]
    width, height = canvas.size
    layer = _resized_layer(
        overlay,
        max(1, round(width * profile["width_fraction"])),
        max(1, round(height * _OVERLAY_MAX_HEIGHT_FRACTION)),
        profile["opacity"],
    )
    x = min(round(width * profile["margin_x_fraction"]), max(0, width - layer.width))
    y = min(round(height * profile["margin_y_fraction"]), max(0, height - layer.height))
    canvas.alpha_composite(layer, (max(0, x), max(0, y)))


def _place_watermark(canvas: Image.Image, overlay: Image.Image) -> None:
    profile = LAYOUT_PROFILE["watermark"]
    width, height = canvas.size
    rgba = overlay.convert("RGBA")
    # Pre-faded watermark sheets (like the designed fixed-position PNG) stay as authored;
    # an opaque mark would cover the product, so it is faded before compositing.
    faint = rgba.getchannel("A").getextrema()[1] <= profile["faint_alpha_max"]
    layer = _resized_layer(
        rgba,
        max(1, round(width * profile["width_fraction"])),
        max(1, round(height * _OVERLAY_MAX_HEIGHT_FRACTION)),
        1.0 if faint else profile["opacity"],
    )
    x = max(
        0, min(round(width * profile["center_x_fraction"] - layer.width / 2), width - layer.width)
    )
    y = max(
        0,
        min(round(height * profile["center_y_fraction"] - layer.height / 2), height - layer.height),
    )
    backdrop = canvas.crop((x, y, x + layer.width, y + layer.height)).convert("L")
    dark = backdrop.point(lambda value: 255 if value < 128 else 0)
    colour = layer.convert("RGB")
    lighter = Image.blend(colour, Image.new("RGB", colour.size, (255, 255, 255)), 0.72)
    target = Image.composite(lighter, colour, dark).convert("RGBA")
    target.putalpha(layer.getchannel("A"))
    canvas.alpha_composite(target, (x, y))


def _place_product(canvas: Image.Image, foreground: Image.Image, brightness: float) -> None:
    profile = LAYOUT_PROFILE["product"]
    width, height = canvas.size
    layer = _trimmed(foreground)
    scale = min(
        width * profile["max_width_fraction"] / layer.width,
        height * profile["max_height_fraction"] / layer.height,
    )
    size = (max(1, round(layer.width * scale)), max(1, round(layer.height * scale)))
    layer = layer.resize(size, Image.Resampling.LANCZOS)
    if brightness != 1.0:
        layer = ImageEnhance.Brightness(layer).enhance(brightness)
    x = round(width * profile["center_x_fraction"] - size[0] / 2)
    y = round(height * profile["center_y_fraction"] - size[1] / 2)
    canvas.alpha_composite(
        layer,
        (max(0, min(x, width - size[0])), max(0, min(y, height - size[1]))),
    )


def compose(
    foreground: Image.Image,
    background: str | Image.Image,
    ratio: str = "original",
    logo: Image.Image | None = None,
    watermark: Image.Image | None = None,
    max_pixels: int = 48000000,
    brightness: float = 1.0,
) -> Image.Image:
    """Compose normalized assets; foreground must already be a real RGBA cutout."""
    size = canvas_size(*foreground.size, ratio, max_pixels)
    if foreground.mode != "RGBA":
        raise AppError("VALIDATION_ERROR", "前景必须是已完成抠图的 RGBA 图片。")
    if isinstance(brightness, bool) or not isinstance(brightness, (int, float)):
        raise AppError("VALIDATION_ERROR", "产品亮度必须是数字。")
    brightness = float(brightness)
    if not 0.5 <= brightness <= 2.0:
        raise AppError("VALIDATION_ERROR", "产品亮度必须在 50%–200% 之间。")
    for overlay in (logo, watermark):
        if overlay is not None and not isinstance(overlay, Image.Image):
            raise AppError("VALIDATION_ERROR", "Logo 和水印必须是图片。")
    for asset in (background, logo, watermark):
        if isinstance(asset, Image.Image):
            _positive_integer(asset.width, "width")
            _positive_integer(asset.height, "height")
            _check_pixels(*asset.size, max_pixels)
    if isinstance(background, str):
        if not re.fullmatch(r"#[0-9a-fA-F]{6}", background):
            raise AppError("VALIDATION_ERROR", "纯色背景必须使用 #RRGGBB。")
        canvas = Image.new("RGBA", size, background)
    elif isinstance(background, Image.Image):
        canvas = ImageOps.fit(background.convert("RGBA"), size, Image.Resampling.LANCZOS)
    else:
        raise AppError("VALIDATION_ERROR", "背景必须是 #RRGGBB 或图片。")
    canvas.info.clear()
    below = bool(LAYOUT_PROFILE["watermark"].get("below_product"))
    if watermark is not None and below:
        _place_watermark(canvas, watermark)
    _place_product(canvas, foreground, brightness)
    if watermark is not None and not below:
        _place_watermark(canvas, watermark)
    if logo is not None:
        _place_logo(canvas, logo)
    return canvas
