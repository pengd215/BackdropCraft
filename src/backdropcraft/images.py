import re
import struct
import warnings
from dataclasses import dataclass
from io import BytesIO

from PIL import Image, ImageCms, ImageOps, UnidentifiedImageError

from .errors import AppError

LAYOUT_PROFILE = {
    "id": "layout-draft-v1",
    "margin_fraction_of_short_side": 0.03,
    "logo": {"anchor": "top_right", "width_fraction": 0.12, "opacity": 1.0},
    "watermark": {"anchor": "bottom_right", "width_fraction": 0.20, "opacity": 0.25},
}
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
    if ratio != "4:3":
        raise AppError(
            "VALIDATION_ERROR",
            "当前仅支持 original 和 4:3 比例。",
            details=[{"field": "/ratio", "reason": "unsupported_ratio"}],
        )
    factor = max((width + 3) // 4, (height + 2) // 3)
    size = (4 * factor, 3 * factor)
    _check_pixels(*size, max_pixels)
    return size


def _place_overlay(canvas: Image.Image, overlay: Image.Image, role: str) -> None:
    profile = LAYOUT_PROFILE[role]
    width, height = canvas.size
    margin = min(
        round(min(width, height) * LAYOUT_PROFILE["margin_fraction_of_short_side"]),
        (width - 1) // 2,
        (height - 1) // 2,
    )
    box_width = min(width - 2 * margin, max(1, round(width * profile["width_fraction"])))
    box_height = height - 2 * margin
    if overlay.width * box_height >= overlay.height * box_width:
        size = (box_width, max(1, overlay.height * box_width // overlay.width))
    else:
        size = (max(1, overlay.width * box_height // overlay.height), box_height)
    layer = overlay.convert("RGBA").resize(size, Image.Resampling.LANCZOS)
    if profile["opacity"] != 1:
        layer.putalpha(
            layer.getchannel("A").point([round(a * profile["opacity"]) for a in range(256)])
        )
    x = width - margin - layer.width
    y = margin if profile["anchor"] == "top_right" else height - margin - layer.height
    canvas.alpha_composite(layer, (x, y))


def compose(
    foreground: Image.Image,
    background: str | Image.Image,
    ratio: str = "original",
    logo: Image.Image | None = None,
    watermark: Image.Image | None = None,
    max_pixels: int = 48000000,
) -> Image.Image:
    """Compose normalized assets; foreground must already be a real RGBA cutout."""
    size = canvas_size(*foreground.size, ratio, max_pixels)
    if foreground.mode != "RGBA":
        raise AppError("VALIDATION_ERROR", "前景必须是已完成抠图的 RGBA 图片。")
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
    offset = ((size[0] - foreground.width) // 2, (size[1] - foreground.height) // 2)
    canvas.alpha_composite(foreground, offset)
    if logo is not None:
        _place_overlay(canvas, logo, "logo")
    if watermark is not None:
        _place_overlay(canvas, watermark, "watermark")
    return canvas
