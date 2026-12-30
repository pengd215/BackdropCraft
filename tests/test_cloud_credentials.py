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


def test_tencent_fields_are_encrypted_and_summary_hides_secrets(tmp_path):
    credentials = CloudCredentials(store_at(tmp_path))
    fields = {
        "secret_id": "AKIDexample123456",
        "secret_key": "secretkey1234567890",
        "bucket": "examplebucket-1250000000",
        "region": "ap-guangzhou",
    }
    tested = []
    credentials.test_and_save(
        "tencent", fields, "tencent-scope", lambda p, c: tested.append((p, c)) or 88
    )
    assert tested == [("tencent", fields)]
    snapshot = credentials.snapshot()
    tencent = next(item for item in snapshot["providers"] if item["id"] == "tencent")
    assert tencent["configured"] is True
    assert tencent["last4"] == "7890"
    assert tencent["summary"] == "examplebucket-1250000000 · ap-guangzhou · ****7890"
    assert "secretkey1234567890" not in json.dumps(snapshot)
    assert credentials.get_fields("tencent") == fields
    raw = (tmp_path / "runtime" / "backdropcraft.sqlite3").read_bytes()
    assert b"secretkey1234567890" not in raw


def test_tencent_field_validation_and_stored_test(tmp_path):
    credentials = CloudCredentials(store_at(tmp_path))
    valid = {
        "secret_id": "AKIDexample123456",
        "secret_key": "secretkey1234567890",
        "bucket": "examplebucket-1250000000",
        "region": "ap-guangzhou",
    }
    for bad in (
        {**valid, "bucket": "examplebucket"},
        {**valid, "bucket": "ExampleBucket-1250000000"},
        {**valid, "region": "ap guangzhou"},
        {**valid, "secret_key": "short"},
        {key: value for key, value in valid.items() if key != "region"},
        {**valid, "extra": "x"},
    ):
        with pytest.raises(AppError) as caught:
            credentials.save("tencent", bad)
        assert caught.value.code == "VALIDATION_ERROR"

    calls = []
    credentials.test_and_save("tencent", valid, "scope-1", lambda p, c: calls.append(c) or 10)
    credentials.test_and_save("tencent", None, "scope-2", lambda p, c: calls.append(c) or 11)
    assert calls == [valid, valid]


def test_legacy_bare_key_record_still_loads(tmp_path):
    store = store_at(tmp_path)
    credentials = CloudCredentials(store)
    encrypted = protect("legacy-fal-key-123456")
    with store.connect() as connection:
        payload = {"version": 1, "providers": {"fal": {"ciphertext": encrypted, "last4": "3456"}}}
        connection.execute(
            "INSERT OR REPLACE INTO application_metadata VALUES ('cloud_credentials_v1', ?)",
            (json.dumps(payload),),
        )
    assert credentials.get_fields("fal") == {"api_key": "legacy-fal-key-123456"}
    assert credentials.get("fal") == "legacy-fal-key-123456"
    fal = next(item for item in credentials.snapshot()["providers"] if item["id"] == "fal")
    assert fal["summary"] == "****3456"
