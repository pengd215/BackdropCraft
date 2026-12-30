"""Encrypted local storage for user-supplied cloud cutout API keys (Windows DPAPI)."""

from __future__ import annotations

import base64
import ctypes
import hashlib
import json
import os
import threading
import time
from ctypes import wintypes

from .errors import AppError

PROVIDERS = ("fal", "photoroom")
_METADATA_KEY = "cloud_credentials_v1"
_PREFIX = "dpapi:v1:"
_ENTROPY = b"BackdropCraft-cloud-api-v1"
_CRYPTPROTECT_UI_FORBIDDEN = 0x1


class _DataBlob(ctypes.Structure):
    _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_ubyte))]


def _blob(data: bytes):
    buffer = ctypes.create_string_buffer(data, len(data))
    return _DataBlob(len(data), ctypes.cast(buffer, ctypes.POINTER(ctypes.c_ubyte))), buffer


def _crypt32():
    if os.name != "nt":
        raise AppError(
            "CREDENTIAL_STORAGE_UNAVAILABLE", "当前系统不支持 Windows DPAPI 加密存储。", 503
        )
    crypt32 = ctypes.windll.crypt32
    kernel32 = ctypes.windll.kernel32
    crypt32.CryptProtectData.argtypes = [
        ctypes.POINTER(_DataBlob),
        wintypes.LPCWSTR,
        ctypes.POINTER(_DataBlob),
        ctypes.c_void_p,
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.POINTER(_DataBlob),
    ]
    crypt32.CryptProtectData.restype = wintypes.BOOL
    crypt32.CryptUnprotectData.argtypes = [
        ctypes.POINTER(_DataBlob),
        ctypes.c_void_p,
        ctypes.POINTER(_DataBlob),
        ctypes.c_void_p,
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.POINTER(_DataBlob),
    ]
    crypt32.CryptUnprotectData.restype = wintypes.BOOL
    kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    kernel32.LocalFree.restype = ctypes.c_void_p
    return crypt32, kernel32


def protect(secret: str) -> str:
    crypt32, kernel32 = _crypt32()
    raw = secret.encode("utf-8")
    data_in, keep_in = _blob(raw)
    entropy, keep_entropy = _blob(_ENTROPY)
    data_out = _DataBlob()
    if not crypt32.CryptProtectData(
        ctypes.byref(data_in),
        "BackdropCraft cloud API key",
        ctypes.byref(entropy),
        None,
        None,
        _CRYPTPROTECT_UI_FORBIDDEN,
        ctypes.byref(data_out),
    ):
        raise AppError("CREDENTIAL_STORAGE_UNAVAILABLE", "无法加密保存 API Key。", 503)
    try:
        encrypted = ctypes.string_at(data_out.pbData, data_out.cbData)
    finally:
        kernel32.LocalFree(ctypes.cast(data_out.pbData, ctypes.c_void_p))
    del keep_in, keep_entropy
    return _PREFIX + base64.b64encode(encrypted).decode("ascii")


def unprotect(token: str) -> str:
    if not isinstance(token, str) or not token.startswith(_PREFIX):
        raise AppError("API_KEY_UNREADABLE", "API Key 存储格式无效，请重新填写。", 422)
    try:
        raw = base64.b64decode(token[len(_PREFIX) :], validate=True)
    except ValueError as error:
        raise AppError("API_KEY_UNREADABLE", "API Key 存储格式无效，请重新填写。", 422) from error
    if not raw or len(raw) > 64 * 1024:
        raise AppError("API_KEY_UNREADABLE", "API Key 存储格式无效，请重新填写。", 422)
    crypt32, kernel32 = _crypt32()
    data_in, keep_in = _blob(raw)
    entropy, keep_entropy = _blob(_ENTROPY)
    data_out = _DataBlob()
    if not crypt32.CryptUnprotectData(
        ctypes.byref(data_in),
        None,
        ctypes.byref(entropy),
        None,
        None,
        _CRYPTPROTECT_UI_FORBIDDEN,
        ctypes.byref(data_out),
    ):
        raise AppError("API_KEY_UNREADABLE", "API Key 无法解密，请重新填写。", 422)
    try:
        plain = ctypes.string_at(data_out.pbData, data_out.cbData)
    finally:
        kernel32.LocalFree(ctypes.cast(data_out.pbData, ctypes.c_void_p))
    del keep_in, keep_entropy
    try:
        return plain.decode("utf-8")
    except UnicodeDecodeError as error:
        raise AppError("API_KEY_UNREADABLE", "API Key 无法读取，请重新填写。", 422) from error


def validate_key(value: str) -> str:
    key = (value or "").strip()
    if not 8 <= len(key) <= 512 or any(not 33 <= ord(char) <= 126 for char in key):
        raise AppError(
            "VALIDATION_ERROR",
            "API Key 格式无效：请粘贴厂商控制台生成的密钥，不要包含空格或换行。",
            422,
        )
    return key


class CloudCredentials:
    """Per-user DPAPI-encrypted key records in application_metadata. Never returns plaintext keys."""

    def __init__(self, store):
        self.store = store
        self._lock = threading.Lock()

    def _load(self, connection=None) -> dict:
        def read(source):
            row = source.execute(
                "SELECT value FROM application_metadata WHERE key = ?", (_METADATA_KEY,)
            ).fetchone()
            if row is None:
                return {}
            try:
                data = json.loads(row["value"])
            except ValueError:
                return {}
            providers = data.get("providers") if isinstance(data, dict) else None
            return providers if isinstance(providers, dict) else {}

        if connection is not None:
            return read(connection)
        with self.store.connect() as opened:
            return read(opened)

    def _write(self, connection, providers: dict) -> None:
        connection.execute(
            "INSERT OR REPLACE INTO application_metadata VALUES (?, ?)",
            (_METADATA_KEY, json.dumps({"version": 1, "providers": providers})),
        )

    @staticmethod
    def _snapshot_from(records: dict) -> dict:
        return {
            "providers": [
                {
                    "id": provider,
                    "configured": isinstance(records.get(provider), dict)
                    and bool(records[provider].get("ciphertext")),
                    "last4": records.get(provider, {}).get("last4"),
                    "saved_at": records.get(provider, {}).get("saved_at"),
                    "tested_at": records.get(provider, {}).get("tested_at"),
                }
                for provider in PROVIDERS
            ]
        }

    def snapshot(self) -> dict:
        return self._snapshot_from(self._load())

    def configured_ids(self) -> set[str]:
        records = self._load()
        return {
            provider
            for provider in PROVIDERS
            if isinstance(records.get(provider), dict) and records[provider].get("ciphertext")
        }

    def is_configured(self, provider: str) -> bool:
        return provider in self.configured_ids()

    def get(self, provider: str) -> str:
        if provider not in PROVIDERS:
            raise AppError("VALIDATION_ERROR", "不支持的 API 厂商。", 422)
        record = self._load().get(provider)
        if not isinstance(record, dict) or not record.get("ciphertext"):
            raise AppError("API_KEY_MISSING", "尚未配置该厂商的 API Key。", 422)
        return unprotect(record["ciphertext"])

    def save(self, provider: str, key: str, *, latency_ms: int | None = None) -> None:
        key = validate_key(key)
        with self._lock, self.store.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            providers = self._load(connection)
            previous = providers.get(provider) if isinstance(providers.get(provider), dict) else {}
            now = int(time.time())
            providers[provider] = {
                "ciphertext": protect(key),
                "last4": key[-4:],
                "saved_at": previous.get("saved_at") or now,
                "tested_at": now,
                "latency_ms": latency_ms,
            }
            self._write(connection, providers)

    def clear(self, provider: str) -> None:
        if provider not in PROVIDERS:
            raise AppError("VALIDATION_ERROR", "不支持的 API 厂商。", 422)
        with self._lock, self.store.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            providers = self._load(connection)
            providers.pop(provider, None)
            self._write(connection, providers)

    def test_and_save(self, provider: str, api_key: str | None, scope: str, tester):
        """Test the supplied (or stored) key, then store it encrypted. Idempotent per scope."""
        if provider not in PROVIDERS:
            raise AppError("VALIDATION_ERROR", "不支持的 API 厂商。", 422)
        key = validate_key(api_key) if api_key else self.get(provider)
        fingerprint = key_fingerprint(provider, key)
        with self.store.connect() as connection:
            replay = self.store.replay(connection, scope, fingerprint)
            if replay:
                return replay
        latency_ms = tester(provider, key)
        encrypted = protect(key)
        with self._lock, self.store.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            replay = self.store.replay(connection, scope, fingerprint)
            if replay:
                return replay
            providers = self._load(connection)
            previous = providers.get(provider) if isinstance(providers.get(provider), dict) else {}
            now = int(time.time())
            providers[provider] = {
                "ciphertext": encrypted,
                "last4": key[-4:],
                "saved_at": previous.get("saved_at") or now,
                "tested_at": now,
                "latency_ms": latency_ms,
            }
            self._write(connection, providers)
            response = {
                "ok": True,
                "provider": provider,
                "latency_ms": latency_ms,
                "credentials": self._snapshot_from(providers),
            }
            connection.execute(
                "INSERT OR REPLACE INTO idempotency VALUES (?, ?, 200, ?)",
                (scope, fingerprint, json.dumps(response)),
            )
        return 200, response, False

    def clear_scoped(self, provider: str, scope: str):
        if provider not in PROVIDERS:
            raise AppError("VALIDATION_ERROR", "不支持的 API 厂商。", 422)
        fingerprint = hashlib.sha256(f"clear:{provider}".encode()).hexdigest()
        with self._lock, self.store.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            replay = self.store.replay(connection, scope, fingerprint)
            if replay:
                return replay
            providers = self._load(connection)
            providers.pop(provider, None)
            self._write(connection, providers)
            response = {
                "provider": provider,
                "cleared": True,
                "credentials": self._snapshot_from(providers),
            }
            connection.execute(
                "INSERT OR REPLACE INTO idempotency VALUES (?, ?, 200, ?)",
                (scope, fingerprint, json.dumps(response)),
            )
        return 200, response, False


def key_fingerprint(provider: str, key: str) -> str:
    digest = hashlib.sha256(key.encode("utf-8")).hexdigest()
    return hashlib.sha256(f"{provider}:{digest}".encode()).hexdigest()


__all__ = [
    "PROVIDERS",
    "CloudCredentials",
    "key_fingerprint",
    "protect",
    "unprotect",
    "validate_key",
]
