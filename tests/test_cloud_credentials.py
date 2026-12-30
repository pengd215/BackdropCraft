import json

import pytest

from backdropcraft.config import Settings
from backdropcraft.credentials import CloudCredentials, protect, unprotect, validate_key
from backdropcraft.errors import AppError
from backdropcraft.storage import Store


def store_at(tmp_path):
    return Store(Settings(data_dir=tmp_path / "runtime"))


def test_dpapi_roundtrip_and_tamper_rejection():
    secret = "fal-test-key:1234567890"
    encrypted = protect(secret)
    assert encrypted.startswith("dpapi:v1:")
    assert secret not in encrypted
    assert unprotect(encrypted) == secret
    with pytest.raises(AppError) as caught:
        unprotect(encrypted[:-4] + "AAAA")
    assert caught.value.code == "API_KEY_UNREADABLE"


def test_key_validation_rejects_control_or_short_values():
    with pytest.raises(AppError):
        validate_key(" short ")
    with pytest.raises(AppError):
        validate_key("line\nbreak-key")
    assert validate_key("  fal-key-123456  ") == "fal-key-123456"


def test_test_save_replay_and_clear_never_expose_or_store_plaintext(tmp_path):
    store = store_at(tmp_path)
    credentials = CloudCredentials(store)
    calls = []

    def tester(provider, key):
        calls.append((provider, key))
        return 37

    status, data, replayed = credentials.test_and_save(
        "fal", "fal-secret-123456", "test-scope-1", tester
    )
    assert status == 200 and replayed is False
    assert data["ok"] is True and data["latency_ms"] == 37
    assert "fal-secret-123456" not in json.dumps(data)
    snapshot = credentials.snapshot()
    fal = next(item for item in snapshot["providers"] if item["id"] == "fal")
    assert fal["configured"] is True and fal["last4"] == "3456"
    assert "fal-secret-123456" not in json.dumps(snapshot)
    assert credentials.get("fal") == "fal-secret-123456"
    assert calls == [("fal", "fal-secret-123456")]
    raw = store.db_path.read_bytes()
    assert b"fal-secret-123456" not in raw

    # Replaying the same idempotency scope must not call the provider again.
    status, data, replayed = credentials.test_and_save(
        "fal", "fal-secret-123456", "test-scope-1", tester
    )
    assert replayed is True and data["latency_ms"] == 37
    assert calls == [("fal", "fal-secret-123456")]

    status, data, replayed = credentials.clear_scoped("fal", "clear-scope-1")
    assert status == 200 and data["cleared"] is True
    assert credentials.configured_ids() == set()
    with pytest.raises(AppError) as caught:
        credentials.get("fal")
    assert caught.value.code == "API_KEY_MISSING"
    status, data, replayed = credentials.clear_scoped("fal", "clear-scope-1")
    assert replayed is True and data["cleared"] is True


def test_failed_test_is_not_saved_and_invalid_key_never_calls_provider(tmp_path):
    credentials = CloudCredentials(store_at(tmp_path))
    calls = []

    def failing(provider, key):
        calls.append((provider, key))
        raise AppError("API_KEY_INVALID", "bad key", 422)

    with pytest.raises(AppError):
        credentials.test_and_save("photoroom", "pr-secret-123456", "scope-fail", failing)
    assert calls == [("photoroom", "pr-secret-123456")]
    assert credentials.configured_ids() == set()

    with pytest.raises(AppError):
        credentials.test_and_save("photoroom", "bad key", "scope-bad", failing)
    assert len(calls) == 1


def test_testing_stored_key_without_retyping(tmp_path):
    credentials = CloudCredentials(store_at(tmp_path))
    calls = []

    def tester(provider, key):
        calls.append((provider, key))
        return 5

    credentials.test_and_save("photoroom", "pr-secret-123456", "scope-a", tester)
    status, data, replayed = credentials.test_and_save("photoroom", None, "scope-b", tester)
    assert status == 200 and not replayed and data["latency_ms"] == 5
    assert calls == [
        ("photoroom", "pr-secret-123456"),
        ("photoroom", "pr-secret-123456"),
    ]
