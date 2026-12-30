"""Encrypted local storage for user-supplied cloud cutout API credentials (Windows DPAPI)."""

from __future__ import annotations

import base64
import ctypes
import hashlib
import json
import os
import re
import threading
import time
from ctypes import wintypes

from .errors import AppError

PROVIDERS = ("tencent", "volcengine", "fal", "photoroom")
FIELD_SCHEMAS: dict[str, tuple[dict, ...]] = {
    "fal": (
        {
            "name": "api_key",
            "label": "API Key",
            "secret": True,
            "placeholder": "fal.ai 控制台生成的 API Key",
        },
    ),
    "photoroom": (
        {
            "name": "api_key",
            "label": "API Key",
            "secret": True,
            "placeholder": "Photoroom 控制台生成的 API Key",
        },
    ),
    "volcengine": (
        {
            "name": "api_key",
            "label": "API Key",
            "secret": True,
            "placeholder": "火山引擎 AI MediaKit 的 API Key",
        },
    ),
    "tencent": (
        {
            "name": "secret_id",
            "label": "SecretId",
            "secret": True,
            "placeholder": "访问管理 → API 密钥管理中的 SecretId",
        },
        {
            "name": "secret_key",
            "label": "SecretKey",
            "secret": True,
            "placeholder": "同一 API 密钥的 SecretKey",
        },
        {
            "name": "bucket",
            "label": "Bucket（名称-APPID）",
            "secret": False,
            "placeholder": "例如 examplebucket-1250000000",
        },
        {
            "name": "region",
            "label": "Region",
            "secret": False,
            "placeholder": "例如 ap-guangzhou",
        },
    ),
}
_METADATA_KEY = "cloud_credentials_v1"
_PREFIX = "dpapi:v1:"
_ENTROPY = b"BackdropCraft-cloud-api-v1"
_CRYPTPROTECT_UI_FORBIDDEN = 0x1
_BUCKET_RE = re.compile(r"^[a-z0-9][a-z0-9-]{1,62}-\d{4,}$")
_REGION_RE = re.compile(r"^[a-z0-9][a-z0-9-]{2,31}$")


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
    raw = secret.encode()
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


def credential_fields(provider: str) -> list[dict]:
    if provider not in FIELD_SCHEMAS:
        raise AppError("VALIDATION_ERROR", "不支持的 API 厂商。", 422)
    return [dict(field) for field in FIELD_SCHEMAS[provider]]


def normalize_fields(provider: str, value: str | dict | None) -> dict[str, str] | None:
    """Accept a bare key for single-key providers, a dict for any provider, or None."""
    if value is None:
        return None
    schema = FIELD_SCHEMAS.get(provider)
    if schema is None:
        raise AppError("VALIDATION_ERROR", "不支持的 API 厂商。", 422)
    if isinstance(value, str):
        if len(schema) != 1:
            raise AppError("VALIDATION_ERROR", "该厂商需要填写完整配置字段。", 422)
        return {schema[0]["name"]: value}
    if not isinstance(value, dict):
        raise AppError("VALIDATION_ERROR", "凭据格式无效。", 422)
    return value


def validate_fields(provider: str, fields: dict) -> dict[str, str]:
    schema = FIELD_SCHEMAS.get(provider)
    if schema is None:
        raise AppError("VALIDATION_ERROR", "不支持的 API 厂商。", 422)
    allowed = {field["name"] for field in schema}
    if any(not isinstance(key, str) or key not in allowed for key in fields):
        raise AppError("VALIDATION_ERROR", "包含未知的配置字段。", 422)
    cleaned: dict[str, str] = {}
    for field in schema:
        name, label = field["name"], field["label"]
        raw = fields.get(name)
        if not isinstance(raw, str) or not raw.strip():
            raise AppError("VALIDATION_ERROR", f"请填写 {label}。", 422)
        text = raw.strip()
        if field["secret"]:
            text = validate_key(text)
        elif provider == "tencent" and name == "bucket":
            if not _BUCKET_RE.fullmatch(text):
                raise AppError(
                    "VALIDATION_ERROR",
                    "Bucket 格式无效：请填写 COS 存储桶完整名称，例如 examplebucket-1250000000。",
                    422,
                )
        elif provider == "tencent" and name == "region":
            if not _REGION_RE.fullmatch(text):
                raise AppError(
                    "VALIDATION_ERROR", "Region 格式无效：请填写地域代码，例如 ap-guangzhou。", 422
                )
        elif len(text) > 512 or any(not 32 <= ord(char) <= 126 for char in text):
            raise AppError("VALIDATION_ERROR", f"{label} 格式无效。", 422)
        cleaned[name] = text
    return cleaned


def primary_secret(provider: str) -> str:
    schema = FIELD_SCHEMAS[provider]
    names = {field["name"] for field in schema}
    for preferred in ("secret_key", "api_key"):
        if preferred in names:
            return preferred
    return schema[0]["name"]


def call_credential(provider: str, fields: dict[str, str]):
    """Single-key providers keep the historical bare string; Tencent passes the field dict."""
    schema = FIELD_SCHEMAS[provider]
    if len(schema) == 1:
        return fields[schema[0]["name"]]
    return dict(fields)


def _public_display(provider: str, fields: dict[str, str]) -> dict[str, str]:
    return {
        field["name"]: fields[field["name"]]
        for field in FIELD_SCHEMAS[provider]
        if not field["secret"]
    }


def _summary(provider: str, fields: dict[str, str]) -> str:
    public = _public_display(provider, fields)
    mask = "****" + fields[primary_secret(provider)][-4:]
    return " · ".join([*public.values(), mask])


class CloudCredentials:
    """Per-user DPAPI-encrypted credential records in application_metadata. Never returns secrets."""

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
        items = []
        for provider in PROVIDERS:
            record = records.get(provider)
            record = record if isinstance(record, dict) else {}
            items.append(
                {
                    "id": provider,
                    "configured": bool(record.get("ciphertext")),
                    "last4": record.get("last4"),
                    "summary": record.get("summary")
                    or ("****" + record["last4"] if record.get("last4") else None),
                    "saved_at": record.get("saved_at"),
                    "tested_at": record.get("tested_at"),
                }
            )
        return {"providers": items}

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

    def get_fields(self, provider: str) -> dict[str, str]:
        if provider not in PROVIDERS:
            raise AppError("VALIDATION_ERROR", "不支持的 API 厂商。", 422)
        record = self._load().get(provider)
        if not isinstance(record, dict) or not record.get("ciphertext"):
            raise AppError("API_KEY_MISSING", "尚未配置该厂商的凭据。", 422)
        plain = unprotect(record["ciphertext"])
        if plain.startswith("{"):
            try:
                value = json.loads(plain)
            except ValueError:
                value = None
            if isinstance(value, dict):
                return validate_fields(provider, value)
        # Records written before multi-field support stored the bare key.
        schema = FIELD_SCHEMAS[provider]
        if len(schema) == 1:
            return validate_fields(provider, {schema[0]["name"]: plain})
        raise AppError("API_KEY_UNREADABLE", "凭据存储格式无效，请重新填写。", 422)

    def get(self, provider: str) -> str:
        fields = self.get_fields(provider)
        return fields[primary_secret(provider)]

    def save(self, provider: str, value: str | dict, *, latency_ms: int | None = None) -> None:
        fields = validate_fields(provider, normalize_fields(provider, value) or {})
        encrypted = protect(json.dumps(fields, ensure_ascii=False, sort_keys=True))
        secret = fields[primary_secret(provider)]
        with self._lock, self.store.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            providers = self._load(connection)
            previous = providers.get(provider) if isinstance(providers.get(provider), dict) else {}
            now = int(time.time())
            providers[provider] = {
                "ciphertext": encrypted,
                "last4": secret[-4:],
                "summary": _summary(provider, fields),
                "display": _public_display(provider, fields),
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

    def test_and_save(self, provider: str, value: str | dict | None, scope: str, tester):
        """Test the supplied (or stored) credentials, then store them encrypted."""
        if provider not in PROVIDERS:
            raise AppError("VALIDATION_ERROR", "不支持的 API 厂商。", 422)
        fields = normalize_fields(provider, value)
        if fields is None:
            fields = self.get_fields(provider)
        fields = validate_fields(provider, fields)
        secret_names = {field["name"] for field in FIELD_SCHEMAS[provider] if field["secret"]}
        fingerprint_source = {
            name: ("<secret>" if name in secret_names else value) for name, value in fields.items()
        }
        fingerprint_source["_hash"] = hashlib.sha256(
            json.dumps(fields, sort_keys=True).encode()
        ).hexdigest()
        fingerprint = hashlib.sha256(
            f"{provider}:{json.dumps(fingerprint_source, sort_keys=True)}".encode()
        ).hexdigest()
        with self.store.connect() as connection:
            replay = self.store.replay(connection, scope, fingerprint)
            if replay:
                return replay
        latency_ms = tester(provider, call_credential(provider, fields))
        encrypted = protect(json.dumps(fields, ensure_ascii=False, sort_keys=True))
        secret = fields[primary_secret(provider)]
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
                "last4": secret[-4:],
                "summary": _summary(provider, fields),
                "display": _public_display(provider, fields),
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
    "FIELD_SCHEMAS",
    "PROVIDERS",
    "CloudCredentials",
    "call_credential",
    "credential_fields",
    "key_fingerprint",
    "normalize_fields",
    "primary_secret",
    "protect",
    "unprotect",
    "validate_fields",
    "validate_key",
]
