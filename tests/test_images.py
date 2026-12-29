import struct
import zlib
from io import BytesIO

import pytest
from PIL import Image, ImageCms, PngImagePlugin

from backdropcraft.errors import AppError
from backdropcraft.images import (
    LAYOUT_PROFILE,
    canvas_size,
    compose,
    decode_image,
    thumbnail_png,
)


@pytest.fixture
def encode():
    def make(image, image_format="PNG", **options):
        stream = BytesIO()
        image.save(stream, format=image_format, **options)
        return stream.getvalue()

    return make


@pytest.fixture
def foreground():
    image = Image.new("RGBA", (9, 12))
    image.paste((255, 0, 0, 255), (2, 3, 7, 9))
    image.putpixel((4, 6), (255, 255, 255, 255))
    return image


def assert_error(code, function, *args, status=422, **kwargs):
    with pytest.raises(AppError) as caught:
        function(*args, **kwargs)
    assert caught.value.code == code
    assert caught.value.status == status
    assert caught.value.retryable is False
    assert isinstance(caught.value.details, list)
    return caught.value


@pytest.mark.parametrize("image_format", ["JPEG", "PNG", "BMP", "WEBP"])
def test_decode_supported_content(encode, image_format):
    decoded = decode_image(encode(Image.new("RGB", (11, 7), (23, 45, 67)), image_format))
    assert decoded.format == image_format.lower()
    assert decoded.image.mode == "RGBA"
    assert decoded.image.size == (11, 7)
    assert decoded.has_alpha is False
    assert decoded.image.getpixel((0, 0))[3] == 255


@pytest.mark.parametrize("alpha, expected", [(0, True), (128, True), (254, True), (255, False)])
@pytest.mark.parametrize("image_format", ["PNG", "WEBP"])
def test_has_alpha_means_used_transparency(encode, alpha, expected, image_format):
    image = Image.new("RGBA", (5, 3), (11, 22, 33, 255))
    image.putpixel((2, 1), (44, 55, 66, alpha))
    decoded = decode_image(encode(image, image_format, lossless=True))
    assert decoded.has_alpha is expected
    assert decoded.image.getpixel((2, 1))[3] == alpha


@pytest.mark.parametrize("use_transparent_index", [False, True])
def test_palette_transparency_counts_actual_pixels(encode, use_transparent_index):
    image = Image.new("P", (2, 2), 1)
    image.putpalette([255, 0, 0, 0, 255, 0] + [0] * 762)
    if use_transparent_index:
        image.putpixel((0, 0), 0)
    decoded = decode_image(encode(image, transparency=0))
    assert decoded.has_alpha is use_transparent_index
    assert decoded.image.getpixel((1, 1)) == (0, 255, 0, 255)


def test_rgb_transparency_key(encode):
    image = Image.new("RGB", (2, 1), (1, 2, 3))
    image.putpixel((1, 0), (4, 5, 6))
    decoded = decode_image(encode(image, transparency=(1, 2, 3)))
    assert decoded.has_alpha
    assert decoded.image.getpixel((0, 0))[3] == 0
    assert decoded.image.getpixel((1, 0))[3] == 255


@pytest.mark.parametrize(
    "orientation, method",
    [
        (1, None),
        (2, Image.Transpose.FLIP_LEFT_RIGHT),
        (3, Image.Transpose.ROTATE_180),
        (4, Image.Transpose.FLIP_TOP_BOTTOM),
        (5, Image.Transpose.TRANSPOSE),
        (6, Image.Transpose.ROTATE_270),
        (7, Image.Transpose.TRANSVERSE),
        (8, Image.Transpose.ROTATE_90),
    ],
)
def test_exif_all_orientations_are_applied_once_and_removed(encode, orientation, method):
    image = Image.new("RGBA", (3, 2))
    for y in range(2):
        for x in range(3):
            image.putpixel((x, y), (x * 80, y * 120, 30, 255))
    exif = Image.Exif()
    exif[274] = orientation
    exif[315] = "generated fixture"
    decoded = decode_image(encode(image, exif=exif))
    expected = image if method is None else image.transpose(method)
    assert decoded.image.size == expected.size
    assert decoded.image.tobytes() == expected.tobytes()
    assert not decoded.image.getexif()
    assert "exif" not in decoded.image.info
    second = decode_image(encode(decoded.image))
    assert second.image.size == expected.size
    assert second.image.tobytes() == expected.tobytes()


def test_jpeg_exif_corrects_dimensions(encode):
    exif = Image.Exif()
    exif[274] = 6
    decoded = decode_image(encode(Image.new("RGB", (9, 12), "red"), "JPEG", exif=exif))
    assert decoded.image.size == (12, 9)
    assert not decoded.image.getexif()


def test_icc_conversion_uses_profile_and_preserves_alpha(encode, monkeypatch):
    image = Image.new("RGBA", (3, 1), (40, 80, 120, 0))
    image.putpixel((1, 0), (90, 60, 30, 128))
    image.putpixel((2, 0), (200, 160, 120, 255))
    profile = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()
    transform = ImageCms.profileToProfile
    calls = []

    def record(*args, **kwargs):
        calls.append(kwargs["outputMode"])
        return transform(*args, **kwargs)

    monkeypatch.setattr(ImageCms, "profileToProfile", record)
    decoded = decode_image(encode(image, icc_profile=profile))
    assert calls == ["RGB"]
    assert decoded.image.tobytes() == image.tobytes()
    assert decoded.has_alpha
    assert "icc_profile" not in decoded.image.info


def test_invalid_icc_is_not_silently_ignored(encode):
    data = encode(Image.new("RGB", (2, 2)), icc_profile=b"not an ICC profile")
    assert_error("INVALID_IMAGE", decode_image, data)


def test_unprofiled_cmyk_converts_to_rgb(encode):
    decoded = decode_image(encode(Image.new("CMYK", (3, 2), (0, 255, 255, 0)), "JPEG"))
    assert decoded.image.getpixel((1, 1)) == (255, 0, 0, 255)
    assert decoded.image.mode == "RGBA"


@pytest.mark.parametrize(
    "data", [b"", b"not a picture.jpg", b"\xff\xd8\xffbroken", b"\x89PNG\r\n\x1a\nbroken"]
)
def test_invalid_and_forged_data(data):
    assert_error("INVALID_IMAGE", decode_image, data)


@pytest.mark.parametrize("image_format", ["JPEG", "PNG", "BMP", "WEBP"])
def test_truncated_images_are_rejected(encode, image_format):
    data = encode(Image.new("RGB", (20, 15), (30, 80, 150)), image_format)
    assert_error("INVALID_IMAGE", decode_image, data[: len(data) // 2])


@pytest.mark.parametrize("image_format", ["JPEG", "PNG", "WEBP"])
def test_truncated_file_trailer_is_rejected(encode, image_format):
    data = encode(Image.new("RGB", (20, 15), (30, 80, 150)), image_format)
    assert_error("INVALID_IMAGE", decode_image, data[:-1])


@pytest.mark.parametrize("offset", [29, -1])
def test_png_bad_checksum_is_rejected(encode, offset):
    data = bytearray(encode(Image.new("RGB", (5, 4))))
    data[offset] ^= 1
    assert_error("INVALID_IMAGE", decode_image, bytes(data))


@pytest.mark.parametrize("image_format", ["GIF", "TIFF", "PPM"])
def test_other_real_formats_are_unsupported(encode, image_format):
    data = encode(Image.new("RGB", (5, 4)), image_format)
    assert_error("UNSUPPORTED_IMAGE_FORMAT", decode_image, data, status=415)


@pytest.mark.parametrize("prefix", [b"", b"\xef\xbb\xbf  ", b'<?xml version="1.0"?>'])
def test_svg_is_unsupported(prefix):
    assert_error(
        "UNSUPPORTED_IMAGE_FORMAT",
        decode_image,
        prefix + b'<svg xmlns="http://www.w3.org/2000/svg"/>',
        status=415,
    )


@pytest.mark.parametrize("image_format", ["PNG", "WEBP", "GIF", "TIFF"])
def test_animation_and_multipage_are_rejected(encode, image_format):
    frames = [Image.new("RGB", (4, 3), color) for color in ["red", "blue"]]
    data = encode(
        frames[0], image_format, save_all=True, append_images=frames[1:], duration=80, loop=0
    )
    assert_error("UNSUPPORTED_IMAGE_FORMAT", decode_image, data, status=415)


def test_single_frame_apng_is_rejected(encode):
    def chunk(name, payload):
        return (
            struct.pack(">I", len(payload))
            + name
            + payload
            + struct.pack(">I", zlib.crc32(name + payload))
        )

    png = encode(Image.new("RGB", (4, 3), "red"))
    control = chunk(b"acTL", struct.pack(">II", 1, 0))
    frame = chunk(b"fcTL", struct.pack(">IIIIIHHBB", 0, 4, 3, 0, 0, 1, 10, 0, 0))
    data = png[:33] + control + frame + png[33:]
    with Image.open(BytesIO(data)) as source:
        assert source.n_frames == 1
        assert source.get_format_mimetype() == "image/apng"
    assert_error("UNSUPPORTED_IMAGE_FORMAT", decode_image, data, status=415)


def test_invalid_apng_cannot_fall_back_to_static_png(encode):
    png = encode(Image.new("RGB", (4, 3), "red"))
    payload = b"acTL" + struct.pack(">II", 0, 0)
    control = struct.pack(">I", 8) + payload + struct.pack(">I", zlib.crc32(payload))
    assert_error("INVALID_IMAGE", decode_image, png[:33] + control + png[33:])


def test_single_frame_animated_webp_is_rejected(encode):
    def chunk(name, payload):
        return name + struct.pack("<I", len(payload)) + payload + b"\x00" * (len(payload) % 2)

    static = encode(Image.new("RGB", (4, 3), "red"), "WEBP", lossless=True)
    dimensions = (3).to_bytes(3, "little") + (2).to_bytes(3, "little")
    extended = chunk(b"VP8X", b"\x02\x00\x00\x00" + dimensions)
    animation = chunk(b"ANIM", b"\x00" * 6)
    frame_header = b"\x00" * 6 + dimensions + (80).to_bytes(3, "little") + b"\x02"
    frame = chunk(b"ANMF", frame_header + static[12:])
    payload = b"WEBP" + extended + animation + frame
    data = b"RIFF" + struct.pack("<I", len(payload)) + payload
    with Image.open(BytesIO(data)) as source:
        assert source.n_frames == 1
        source.load()
    assert_error("UNSUPPORTED_IMAGE_FORMAT", decode_image, data, status=415)


def test_extended_static_webp_with_icc_is_allowed(encode):
    profile = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()
    data = encode(
        Image.new("RGBA", (4, 3), (10, 20, 30, 128)), "WEBP", icc_profile=profile, lossless=True
    )
    assert data[12:16] == b"VP8X"
    decoded = decode_image(data)
    assert decoded.image.getpixel((0, 0)) == (10, 20, 30, 128)
    assert decoded.has_alpha


def test_byte_limit_is_checked_before_open(monkeypatch):
    def forbidden(*args, **kwargs):
        pytest.fail("oversized bytes must not reach Pillow")

    monkeypatch.setattr(Image, "open", forbidden)
    assert_error("UPLOAD_TOO_LARGE", decode_image, b"1234", max_bytes=3, status=413)


def test_decode_limits_allow_exact_boundary(encode):
    data = encode(Image.new("RGB", (7, 5)))
    assert decode_image(data, max_bytes=len(data), max_pixels=35).image.size == (7, 5)


def test_pixel_limit_is_checked_before_decode(encode, monkeypatch):
    data = encode(Image.new("RGB", (7, 5)))

    def forbidden(*args, **kwargs):
        pytest.fail("oversized image must not load pixels")

    monkeypatch.setattr(PngImagePlugin.PngImageFile, "load", forbidden)
    assert_error("PIXEL_LIMIT_EXCEEDED", decode_image, data, max_pixels=34)


def test_huge_header_is_rejected_without_allocating(encode):
    data = bytearray(encode(Image.new("RGB", (1, 1))))
    data[16:24] = struct.pack(">II", 100000, 100000)
    data[29:33] = struct.pack(">I", zlib.crc32(data[12:29]))
    assert_error("PIXEL_LIMIT_EXCEEDED", decode_image, bytes(data))


@pytest.mark.parametrize("pillow_limit", [10, 20])
def test_pillow_bomb_warning_and_error_map_to_pixel_limit(encode, monkeypatch, pillow_limit):
    data = encode(Image.new("RGB", (7, 5)))
    monkeypatch.setattr(Image, "MAX_IMAGE_PIXELS", pillow_limit)
    assert_error("PIXEL_LIMIT_EXCEEDED", decode_image, data)
    assert Image.MAX_IMAGE_PIXELS == pillow_limit


@pytest.mark.parametrize(
    "size, edge, expected",
    [
        ((900, 1200), 256, (192, 256)),
        ((7, 3), 256, (7, 3)),
        ((1, 1001), 256, (1, 256)),
        ((1001, 1), 256, (256, 1)),
        ((3, 5), 1, (1, 1)),
    ],
)
def test_thumbnail_is_png_proportional_and_never_enlarges(size, edge, expected):
    image = Image.new("RGBA", size, (10, 20, 30, 128))
    image.info["exif"] = b"private metadata"
    before = image.tobytes()
    data = thumbnail_png(image, edge)
    with Image.open(BytesIO(data)) as thumbnail:
        thumbnail.load()
        assert thumbnail.format == "PNG"
        assert thumbnail.size == expected
        assert thumbnail.getchannel("A").getextrema() == (128, 128)
        assert not thumbnail.getexif()
    assert image.size == size
    assert image.tobytes() == before
    assert image.info["exif"] == b"private metadata"


@pytest.mark.parametrize(
    "width, height, ratio, expected",
    [
        (900, 1200, "4:3", (1600, 1200)),
        (901, 1201, "4:3", (1604, 1203)),
        (1201, 899, "4:3", (1204, 903)),
        (1, 1, "4:3", (4, 3)),
        (1, 1000, "4:3", (1336, 1002)),
        (1000, 1, "4:3", (1000, 750)),
        (900, 1200, "1:1", (1200, 1200)),
        (1201, 899, "1:1", (1201, 1201)),
        (1, 1, "1:1", (1, 1)),
        (7, 13, "1:1", (13, 13)),
        (901, 1201, "original", (901, 1201)),
    ],
)
def test_canvas_sizes_use_integer_ceiling(width, height, ratio, expected):
    assert canvas_size(width, height, ratio) == expected
    assert expected[0] >= width and expected[1] >= height


def test_canvas_pixel_limits_include_expansion():
    assert_error("PIXEL_LIMIT_EXCEEDED", canvas_size, 900, 1200, "4:3", max_pixels=1080000)
    assert_error("PIXEL_LIMIT_EXCEEDED", canvas_size, 100, 100, max_pixels=9999)
    assert canvas_size(900, 1200, "4:3", max_pixels=1920000) == (1600, 1200)
    assert_error("PIXEL_LIMIT_EXCEEDED", canvas_size, 10**100, 1)


@pytest.mark.parametrize("value", [0, -1, True, 1.5, "2", None])
def test_invalid_dimensions_are_structured(value):
    error = assert_error("VALIDATION_ERROR", canvas_size, value, 10)
    assert error.details == [{"field": "/width", "reason": "positive_integer_required"}]
    assert_error("VALIDATION_ERROR", canvas_size, 10, value)


@pytest.mark.parametrize("ratio", ["3:4", "16:9", "", None])
def test_unsupported_ratios(ratio):
    assert_error("VALIDATION_ERROR", canvas_size, 9, 12, ratio)


def test_invalid_limits_and_edge(foreground):
    assert_error("VALIDATION_ERROR", decode_image, b"x", max_bytes=0)
    assert_error("VALIDATION_ERROR", decode_image, b"x", max_pixels=-1)
    assert_error("VALIDATION_ERROR", decode_image, "not bytes")
    assert_error("VALIDATION_ERROR", canvas_size, 1, 1, max_pixels=0)
    assert_error("VALIDATION_ERROR", thumbnail_png, foreground, edge=0)


def _non_white_bbox(image):
    from PIL import ImageChops

    difference = ImageChops.difference(
        image.convert("RGB"), Image.new("RGB", image.size, (255, 255, 255))
    )
    mask = difference.convert("L").point(lambda value: 255 if value > 10 else 0)
    return mask.getbbox()


def test_product_is_trimmed_fitted_and_placed_below_center():
    foreground = Image.new("RGBA", (1000, 1000), (0, 0, 0, 0))
    foreground.paste((0, 0, 0, 255), (100, 100, 300, 220))
    result = compose(foreground, "#FFFFFF")
    assert result.size == (1000, 1000)
    assert _non_white_bbox(result) == (190, 384, 810, 756)
    assert result.getpixel((190, 384)) == (0, 0, 0, 255)
    assert result.getpixel((189, 384)) == (255, 255, 255, 255)
    assert result.getpixel((500, 570)) == (0, 0, 0, 255)


def test_original_canvas_and_partial_alpha():
    foreground = Image.new("RGBA", (1, 1), (255, 0, 0, 128))
    assert compose(foreground, "#0000ff").getpixel((0, 0)) == (128, 0, 127, 255)


def test_background_is_centered_cover_not_stretched():
    background = Image.new("RGBA", (30, 10), "red")
    background.paste("green", (10, 0, 20, 10))
    background.paste("blue", (20, 0, 30, 10))
    background.info["exif"] = b"private metadata"
    foreground = Image.new("RGBA", (10, 10))
    result = compose(foreground, background)
    assert result.getpixel((0, 0)) == (0, 128, 0, 255)
    assert result.getpixel((9, 9)) == (0, 128, 0, 255)
    assert result.info == {}
    assert background.size == (30, 10)
    assert background.info["exif"] == b"private metadata"


def test_transparent_background_is_preserved():
    result = compose(Image.new("RGBA", (3, 2)), Image.new("RGBA", (6, 4), (1, 2, 3, 80)))
    assert result.getchannel("A").getextrema() == (80, 80)


def test_layout_profile_exposes_product_v2_values():
    assert LAYOUT_PROFILE == {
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


def test_logo_is_trimmed_and_placed_top_left():
    logo = Image.new("RGBA", (200, 200), (0, 0, 0, 0))
    logo.paste((0, 255, 0, 255), (20, 20, 80, 50))
    result = compose(Image.new("RGBA", (1000, 1000)), "#FFFFFF", logo=logo)
    assert _non_white_bbox(result) == (60, 35, 300, 155)
    assert result.getpixel((60, 35)) == (0, 255, 0, 255)
    assert logo.getpixel((0, 0)) == (0, 0, 0, 0)


def test_faint_watermark_is_trimmed_centred_and_keeps_its_own_alpha():
    watermark = Image.new("RGBA", (200, 200), (0, 0, 0, 0))
    watermark.paste((0, 0, 255, 20), (10, 10, 110, 60))
    before = watermark.tobytes()
    result = compose(Image.new("RGBA", (1000, 1000)), "#FFFFFF", watermark=watermark)
    assert _non_white_bbox(result) == (295, 380, 705, 585)
    assert result.getpixel((295, 380)) == (235, 235, 255, 255)
    assert watermark.tobytes() == before


def test_opaque_watermark_is_faded_before_compositing():
    watermark = Image.new("RGBA", (200, 200), (0, 0, 0, 0))
    watermark.paste((0, 0, 255, 255), (10, 10, 110, 60))
    result = compose(Image.new("RGBA", (1000, 1000)), "#FFFFFF", watermark=watermark)
    assert result.getpixel((295, 380)) == (224, 224, 255, 255)


def test_watermark_sits_above_product_and_logo_stays_on_top():
    foreground = Image.new("RGBA", (1000, 1000), (0, 0, 0, 0))
    foreground.paste((0, 0, 0, 255), (450, 400, 550, 700))
    watermark = Image.new("RGBA", (200, 200), (0, 0, 0, 0))
    watermark.paste((0, 0, 255, 255), (10, 10, 110, 60))
    logo = Image.new("RGBA", (200, 200), (0, 0, 0, 0))
    logo.paste((0, 255, 0, 255), (20, 20, 80, 50))
    result = compose(foreground, "#FFFFFF", logo=logo, watermark=watermark)
    assert result.getpixel((300, 482)) == (224, 224, 255, 255)
    assert result.getpixel((500, 482)) == (22, 22, 31, 255)
    assert result.getpixel((60, 35)) == (0, 255, 0, 255)


@pytest.mark.parametrize("size", [(1, 1), (1, 101), (101, 1), (7, 9), (101, 99)])
@pytest.mark.parametrize("overlay_size", [(1, 10000), (10000, 1), (3, 5)])
def test_extreme_overlays_stay_inside_canvas(size, overlay_size):
    foreground = Image.new("RGBA", size)
    logo = Image.new("RGBA", overlay_size, "red")
    result = compose(foreground, "#000000", logo=logo)
    bbox = result.getchannel("R").getbbox()
    assert result.size == size
    assert bbox is not None
    assert 0 <= bbox[0] < bbox[2] <= size[0]
    assert 0 <= bbox[1] < bbox[3] <= size[1]
    watermark_result = compose(foreground, "#000000", watermark=logo)
    watermark_bbox = watermark_result.getchannel("R").getbbox()
    assert watermark_bbox is not None
    assert 0 <= watermark_bbox[0] < watermark_bbox[2] <= size[0]
    assert 0 <= watermark_bbox[1] < watermark_bbox[3] <= size[1]


def test_product_brightness_scales_only_the_product():
    foreground = Image.new("RGBA", (1000, 1000), (0, 0, 0, 0))
    foreground.paste((100, 100, 100, 255), (100, 100, 300, 220))
    normal = compose(foreground, "#FFFFFF")
    lighter = compose(foreground, "#FFFFFF", brightness=1.5)
    assert normal.getpixel((500, 570)) == (100, 100, 100, 255)
    assert lighter.getpixel((500, 570)) == (150, 150, 150, 255)
    assert lighter.getpixel((0, 0)) == (255, 255, 255, 255)
    assert lighter.getchannel("A").getextrema() == (255, 255)


@pytest.mark.parametrize("value", [0.4, 2.1, True, "1.2", None])
def test_invalid_brightness_is_rejected(foreground, value):
    assert_error("VALIDATION_ERROR", compose, foreground, "#ffffff", brightness=value)


def test_overlay_widths_use_final_canvas_not_foreground():
    foreground = Image.new("RGBA", (90, 120))
    logo = Image.new("RGBA", (1, 1), "red")
    result = compose(foreground, "#000000", "4:3", logo=logo)
    assert result.size == (160, 120)
    assert result.getchannel("R").getbbox() == (10, 4, 48, 42)


def test_compose_checks_canvas_limit_before_allocating(foreground, monkeypatch):
    def forbidden(*args, **kwargs):
        pytest.fail("resource check must precede allocation")

    monkeypatch.setattr(Image, "new", forbidden)
    assert_error("PIXEL_LIMIT_EXCEEDED", compose, foreground, "#ffffff", "4:3", max_pixels=108)


@pytest.mark.parametrize(
    "background", ["red", "#fff", "#12345678", "#zzzzzz", "#ffffff\n", None, 12]
)
def test_invalid_background(foreground, background):
    assert_error("VALIDATION_ERROR", compose, foreground, background)


def test_compose_rejects_non_rgba_foreground_without_faking_cutout():
    assert_error("VALIDATION_ERROR", compose, Image.new("RGB", (3, 2), "white"), "#000000")


def test_compose_rejects_bad_overlay_types(foreground):
    assert_error("VALIDATION_ERROR", compose, foreground, "#ffffff", logo="not an image")
    assert_error("VALIDATION_ERROR", compose, foreground, "#ffffff", watermark=42)


def test_compose_checks_asset_pixels_before_resize(foreground):
    oversized = Image.new("RGBA", (21, 10))
    assert_error("PIXEL_LIMIT_EXCEEDED", compose, foreground, oversized, max_pixels=200)
    assert_error(
        "PIXEL_LIMIT_EXCEEDED", compose, foreground, "#ffffff", logo=oversized, max_pixels=200
    )
