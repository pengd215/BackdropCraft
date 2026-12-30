import io
import json
import urllib.error
from email.message import Message

import pytest
from PIL import Image, ImageDraw

from backdropcraft import cloud
from backdropcraft.errors import AppError


class FakeResponse:
    def __init__(self, data=b"", headers=None, url="https://example.test/"):
        self._buffer = io.BytesIO(data)
        self.headers = Message()
        for key, value in (headers or {}).items():
            self.headers[key] = value
        self.url = url
        self.status = 200

    def read(self, size=-1):
        return self._buffer.read(size)

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()

    def close(self):
        self._buffer.close()


def json_response(payload):
    return FakeResponse(json.dumps(payload).encode("utf-8"), {"Content-Type": "application/json"})


def png_response(image):
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return FakeResponse(buffer.getvalue(), {"Content-Type": "image/png"})


def http_error(code):
    return urllib.error.HTTPError(
        "https://provider.test/", code, "error", Message(), io.BytesIO(b"{}")
    )


def returned_cutout(size=(100, 60)):
    image = Image.new("RGBA", size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    draw.rectangle(
        (size[0] // 5, size[1] // 6, size[0] * 4 // 5, size[1] * 5 // 6), fill=(0, 0, 0, 255)
    )
    return image


def test_fal_queue_flow_uses_original_pixels_and_keeps_key_off_download(monkeypatch):
    monkeypatch.setattr(cloud, "_FAL_POLL_INTERVAL", 0)
    returned = returned_cutout()
    buffer = io.BytesIO()
    returned.save(buffer, format="PNG")
    queue = "https://queue.fal.run/fal-ai/birefnet/requests/req-1"
    responses = [
        json_response(
            {"request_id": "req-1", "status_url": queue + "/status", "response_url": queue}
        ),
        json_response({"status": "IN_PROGRESS"}),
        json_response({"status": "COMPLETED", "response_url": queue}),
        json_response(
            {"image": {"url": "https://v3.fal.media/files/out.png", "content_type": "image/png"}}
        ),
        FakeResponse(
            buffer.getvalue(), {"Content-Type": "image/png"}, "https://v3.fal.media/files/out.png"
        ),
    ]
    requests = []

    def fake_urlopen(request, timeout=0):
        requests.append(request)
        return responses.pop(0)

    monkeypatch.setattr(cloud.urllib.request, "urlopen", fake_urlopen)
    original = Image.new("RGBA", (200, 120), (10, 20, 30, 255))
    session = cloud.CloudCutoutSession(None, "fal", key="fal-key-123456")
    result = session.cutout(original)
    try:
        assert result.size == (200, 120) and result.mode == "RGBA"
        assert result.convert("RGB").tobytes() == original.convert("RGB").tobytes()
        low, high = result.getchannel("A").getextrema()
        assert low < 40 and high > 200
        assert result.getpixel((100, 60))[3] > 200
        assert result.getpixel((1, 1))[3] < 60
    finally:
        result.close()
        original.close()

    submit = requests[0]
    assert submit.full_url == "https://queue.fal.run/fal-ai/birefnet/v2"
    assert submit.get_method() == "POST"
    assert submit.headers["Authorization"] == "Key fal-key-123456"
    payload = json.loads(submit.data)
    assert payload["model"] == "General Use (Light)"
    assert payload["operating_resolution"] == "1024x1024"
    assert payload["refine_foreground"] is True
    assert payload["output_format"] == "png"
    assert payload["image_url"].startswith("data:image/jpeg;base64,")
    assert "Authorization" not in requests[-1].headers
    assert requests[-1].full_url == "https://v3.fal.media/files/out.png"


def test_fal_errors_are_mapped_without_leaking_key(monkeypatch):
    monkeypatch.setattr(cloud, "_FAL_POLL_INTERVAL", 0)
    original = Image.new("RGBA", (32, 32), (10, 20, 30, 255))

    monkeypatch.setattr(
        cloud.urllib.request,
        "urlopen",
        lambda request, timeout=0: (_ for _ in ()).throw(http_error(401)),
    )
    with pytest.raises(AppError) as caught:
        cloud.CloudCutoutSession(None, "fal", key="fal-key-secret").cutout(original)
    assert caught.value.code == "API_KEY_INVALID"
    assert "fal-key-secret" not in caught.value.message

    monkeypatch.setattr(
        cloud.urllib.request,
        "urlopen",
        lambda request, timeout=0: (_ for _ in ()).throw(http_error(429)),
    )
    with pytest.raises(AppError) as caught:
        cloud.CloudCutoutSession(None, "fal", key="fal-key-secret").cutout(original)
    assert caught.value.code == "PROVIDER_RATE_LIMITED"

    monkeypatch.setattr(
        cloud.urllib.request,
        "urlopen",
        lambda request, timeout=0: (_ for _ in ()).throw(urllib.error.URLError("offline")),
    )
    with pytest.raises(AppError) as caught:
        cloud.CloudCutoutSession(None, "fal", key="fal-key-secret").cutout(original)
    assert caught.value.code == "PROVIDER_UNAVAILABLE"
    assert caught.value.retryable is True


def test_fal_rejects_untrusted_result_url(monkeypatch):
    monkeypatch.setattr(cloud, "_FAL_POLL_INTERVAL", 0)
    queue = "https://queue.fal.run/fal-ai/birefnet/requests/req-2"
    responses = [
        json_response(
            {"request_id": "req-2", "status_url": queue + "/status", "response_url": queue}
        ),
        json_response({"status": "COMPLETED", "response_url": queue}),
        json_response({"image": {"url": "https://evil.example/files/out.png"}}),
    ]
    monkeypatch.setattr(
        cloud.urllib.request, "urlopen", lambda request, timeout=0: responses.pop(0)
    )
    original = Image.new("RGBA", (32, 32), (10, 20, 30, 255))
    with pytest.raises(AppError) as caught:
        cloud.CloudCutoutSession(None, "fal", key="fal-key-123456").cutout(original)
    assert caught.value.code == "PROVIDER_RESPONSE_INVALID"


def test_photoroom_multipart_request_and_alpha_merge(monkeypatch):
    returned = returned_cutout()
    buffer = io.BytesIO()
    returned.save(buffer, format="PNG")
    monkeypatch.setattr(
        cloud.urllib.request,
        "urlopen",
        lambda request, timeout=0: FakeResponse(buffer.getvalue(), {"Content-Type": "image/png"}),
    )
    original = Image.new("RGBA", (200, 120), (90, 80, 70, 255))
    session = cloud.CloudCutoutSession(None, "photoroom", key="pr-key-123456")
    result = session.cutout(original)
    try:
        assert result.size == (200, 120)
        assert result.convert("RGB").tobytes() == original.convert("RGB").tobytes()
        assert result.getpixel((100, 60))[3] > 200
    finally:
        result.close()
        original.close()


def test_photoroom_request_shape(monkeypatch):
    returned = returned_cutout()
    buffer = io.BytesIO()
    returned.save(buffer, format="PNG")
    requests = []

    def fake_urlopen(request, timeout=0):
        requests.append(request)
        return FakeResponse(buffer.getvalue(), {"Content-Type": "image/png"})

    monkeypatch.setattr(cloud.urllib.request, "urlopen", fake_urlopen)
    original = Image.new("RGBA", (80, 60), (90, 80, 70, 128))
    cloud.CloudCutoutSession(None, "photoroom", key="pr-key-123456").cutout(original).close()
    request = requests[0]
    headers = {key.lower(): value for key, value in request.headers.items()}
    assert request.full_url == "https://sdk.photoroom.com/v1/segment"
    assert headers["x-api-key"] == "pr-key-123456"
    assert headers["content-type"].startswith("multipart/form-data; boundary=")
    body = request.data
    assert b'name="image_file"' in body and b'name="format"' in body
    assert b"\r\n\r\npng\r\n" in body and b"\r\n\r\nrgba\r\n" in body
    assert b"\x89PNG" in body


@pytest.mark.parametrize(
    ("code", "expected"),
    [
        (403, "API_KEY_INVALID"),
        (402, "API_KEY_QUOTA"),
        (429, "PROVIDER_RATE_LIMITED"),
        (500, "PROVIDER_UNAVAILABLE"),
    ],
)
def test_photoroom_errors(monkeypatch, code, expected):
    monkeypatch.setattr(
        cloud.urllib.request,
        "urlopen",
        lambda request, timeout=0: (_ for _ in ()).throw(http_error(code)),
    )
    original = Image.new("RGBA", (32, 32), (1, 2, 3, 255))
    with pytest.raises(AppError) as caught:
        cloud.CloudCutoutSession(None, "photoroom", key="pr-key-123456").cutout(original)
    assert caught.value.code == expected


def test_missing_alpha_is_rejected(monkeypatch):
    buffer = io.BytesIO()
    Image.new("RGB", (64, 64), (255, 255, 255)).save(buffer, format="PNG")
    monkeypatch.setattr(
        cloud.urllib.request,
        "urlopen",
        lambda request, timeout=0: FakeResponse(buffer.getvalue(), {"Content-Type": "image/png"}),
    )
    original = Image.new("RGBA", (64, 64), (1, 2, 3, 255))
    with pytest.raises(AppError) as caught:
        cloud.CloudCutoutSession(None, "photoroom", key="pr-key-123456").cutout(original)
    assert caught.value.code == "PROVIDER_RESPONSE_INVALID"


def test_upload_payload_preserves_transparency_and_uses_jpeg_for_opaque():
    opaque = Image.new("RGBA", (64, 64), (200, 100, 50, 255))
    data, mime = cloud.upload_payload(opaque)
    assert mime == "image/jpeg" and data.startswith(b"\xff\xd8")
    transparent = Image.new("RGBA", (64, 64), (200, 100, 50, 0))
    data, mime = cloud.upload_payload(transparent)
    assert mime == "image/png" and data.startswith(b"\x89PNG")


def test_test_connection_validates_transparent_result(monkeypatch):
    def ok(provider, key, payload, mime):
        image = Image.new("RGBA", (256, 256), (0, 0, 0, 0))
        ImageDraw.Draw(image).rectangle((64, 64, 192, 192), fill=(0, 0, 0, 255))
        return png_response(image).read()

    monkeypatch.setattr(cloud, "call_provider", ok)
    assert isinstance(cloud.test_connection("fal", "fal-key-123456"), int)

    def empty(provider, key, payload, mime):
        image = Image.new("RGBA", (256, 256), (0, 0, 0, 255))
        return png_response(image).read()

    monkeypatch.setattr(cloud, "call_provider", empty)
    with pytest.raises(AppError) as caught:
        cloud.test_connection("fal", "fal-key-123456")
    assert caught.value.code == "PROVIDER_RESPONSE_INVALID"
