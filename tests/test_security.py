import asyncio
import json
import uuid

from backdropcraft.app import LocalBoundary
from backdropcraft.config import Settings
from backdropcraft.security import Sessions


def test_streaming_body_limit_does_not_trust_content_length(tmp_path):
    settings = Settings(data_dir=tmp_path, upload_bytes=10)
    sessions = Sessions(86400, 300)
    cookie, session = sessions.exchange(sessions.issue_bootstrap())
    invoked = False

    async def endpoint(scope, receive, send):
        nonlocal invoked
        invoked = True

    boundary = LocalBoundary(endpoint, settings, sessions)
    scope = {
        "type": "http",
        "method": "POST",
        "scheme": "http",
        "path": "/api/v1/uploads",
        "query_string": b"",
        "headers": [
            (b"host", settings.host.encode()),
            (b"origin", settings.origin.encode()),
            (b"cookie", f"backdropcraft_session={cookie}".encode()),
            (b"x-csrf-token", session.csrf_token.encode()),
            (b"idempotency-key", str(uuid.uuid4()).encode()),
        ],
    }
    messages = []
    chunks = iter(
        [
            {"type": "http.request", "body": b"x" * 65000, "more_body": True},
            {"type": "http.request", "body": b"x" * 1000, "more_body": False},
        ]
    )

    async def receive():
        return next(chunks)

    async def send(message):
        messages.append(message)

    asyncio.run(boundary(scope, receive, send))
    assert invoked is False
    assert messages[0]["status"] == 413
    assert json.loads(messages[1]["body"])["error"]["code"] == "UPLOAD_TOO_LARGE"
    assert not boundary.preparing.locked()


def test_simultaneous_preparation_is_bounded_without_blocking_health(tmp_path):
    settings = Settings(data_dir=tmp_path)
    sessions = Sessions(86400, 300)
    cookie, session = sessions.exchange(sessions.issue_bootstrap())
    messages = []

    async def endpoint(scope, receive, send):
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b"{}"})

    boundary = LocalBoundary(endpoint, settings, sessions)
    headers = [
        (b"host", settings.host.encode()),
        (b"origin", settings.origin.encode()),
        (b"cookie", f"backdropcraft_session={cookie}".encode()),
        (b"x-csrf-token", session.csrf_token.encode()),
        (b"idempotency-key", str(uuid.uuid4()).encode()),
    ]

    async def receive():
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(message):
        messages.append(message)

    async def exercise():
        await boundary.preparing.acquire()
        try:
            await boundary(
                {
                    "type": "http",
                    "method": "POST",
                    "path": "/api/v1/uploads",
                    "scheme": "http",
                    "query_string": b"",
                    "headers": headers,
                },
                receive,
                send,
            )
            assert messages[0]["status"] == 429
            assert (b"retry-after", b"1") in messages[0]["headers"]
            messages.clear()
            await boundary(
                {
                    "type": "http",
                    "method": "GET",
                    "path": "/api/v1/health",
                    "scheme": "http",
                    "query_string": b"",
                    "headers": headers,
                },
                receive,
                send,
            )
            assert messages[0]["status"] == 200
        finally:
            boundary.preparing.release()

    asyncio.run(exercise())
