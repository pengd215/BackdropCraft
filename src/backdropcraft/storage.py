import hashlib
import json
import os
import secrets
import sqlite3
import stat
import threading
import time
import uuid
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

from .config import Settings
from .errors import AppError
from .images import decode_image, thumbnail_png
from .paths import checked_local_path
from .security import utc_timestamp


def identifier(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex}"


def device_for_storage(value: int) -> int:
    # sqlite3 only binds signed 64-bit integers, while st_dev is an unsigned file
    # identity; folding it keeps every value lossless instead of crashing on some volumes.
    return value - (1 << 64) if value >= (1 << 63) else value


def device_from_storage(value: int) -> int:
    return value % (1 << 64)


def display_name(value: str | None) -> str:
    name = (value or "image").replace("\\", "/").rsplit("/", 1)[-1]
    name = "".join(char for char in name if ord(char) >= 32 and char not in '<>:"/\\|?*')
    name = name.strip(" .")[:180].rstrip(" .")
    if not name:
        name = "image"
    if name.split(".")[0].upper() in {
        "CON",
        "PRN",
        "AUX",
        "NUL",
        *(f"COM{i}" for i in range(1, 10)),
        *(f"LPT{i}" for i in range(1, 10)),
    }:
        name = f"image-{name}"
    return name


class Store:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.root = checked_local_path(settings.data_dir, must_exist=False)
        self.root.mkdir(parents=True, exist_ok=True)
        self.blobs = self.root / "inputs"
        checked_local_path(self.blobs, must_exist=False).mkdir(exist_ok=True)
        self.db_path = checked_local_path(self.root / "backdropcraft.sqlite3", must_exist=False)
        self._write_lock = threading.Lock()
        existed = self.db_path.exists()
        with self.connect() as connection:
            version = connection.execute("PRAGMA user_version").fetchone()[0]
            if version > 5:
                raise AppError(
                    "DATABASE_VERSION_UNSUPPORTED",
                    "数据来自更新版本，请使用相应版本程序，不能降级覆盖。",
                    409,
                )
            if existed and version < 5:
                backup = checked_local_path(
                    self.root / f"backdropcraft.schema-v{version}-{uuid.uuid4().hex}.sqlite3",
                    must_exist=False,
                )
                with backup.open("xb"):
                    pass
                destination = sqlite3.connect(backup)
                try:
                    connection.backup(destination)
                finally:
                    destination.close()
            connection.executescript("""
                PRAGMA journal_mode = WAL;
                BEGIN IMMEDIATE;
                CREATE TABLE IF NOT EXISTS resources (
                    id TEXT PRIMARY KEY, kind TEXT NOT NULL,
                    metadata TEXT NOT NULL, original_path TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS media (
                    id TEXT PRIMARY KEY, resource_id TEXT NOT NULL REFERENCES resources(id),
                    filename TEXT NOT NULL, sha256 TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS idempotency (
                    scope TEXT PRIMARY KEY, fingerprint TEXT NOT NULL,
                    status INTEGER NOT NULL, response TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS preparations (
                    id TEXT PRIMARY KEY, kind TEXT NOT NULL,
                    metadata TEXT NOT NULL, payload TEXT NOT NULL,
                    result TEXT, request_id TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS preparation_refs (
                    preparation_id TEXT NOT NULL REFERENCES preparations(id),
                    resource_id TEXT NOT NULL REFERENCES resources(id),
                    PRIMARY KEY (preparation_id, resource_id)
                );
                CREATE TABLE IF NOT EXISTS resource_sources (
                    resource_id TEXT PRIMARY KEY REFERENCES resources(id),
                    device INTEGER NOT NULL, inode TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS application_metadata (
                    key TEXT PRIMARY KEY, value TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS image_operations (
                    id TEXT PRIMARY KEY, metadata TEXT NOT NULL,
                    intent TEXT, receipt TEXT
                );
                CREATE TABLE IF NOT EXISTS jobs (
                    id TEXT PRIMARY KEY, metadata TEXT NOT NULL, context TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS job_items (
                    id TEXT PRIMARY KEY, job_id TEXT NOT NULL REFERENCES jobs(id),
                    sequence INTEGER NOT NULL, metadata TEXT NOT NULL, frozen TEXT NOT NULL,
                    intent TEXT, receipt TEXT, UNIQUE(job_id, sequence)
                );
                CREATE TABLE IF NOT EXISTS job_runs (
                    sequence INTEGER PRIMARY KEY AUTOINCREMENT, id TEXT NOT NULL UNIQUE,
                    job_id TEXT NOT NULL REFERENCES jobs(id), metadata TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS job_attempts (
                    id TEXT PRIMARY KEY, item_id TEXT NOT NULL REFERENCES job_items(id),
                    run_id TEXT NOT NULL REFERENCES job_runs(id), metadata TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS job_attempts_item ON job_attempts(item_id);
                CREATE INDEX IF NOT EXISTS job_runs_job ON job_runs(job_id);
                CREATE TABLE IF NOT EXISTS output_reservations (
                    path_key TEXT PRIMARY KEY, job_id TEXT NOT NULL REFERENCES jobs(id),
                    item_id TEXT NOT NULL UNIQUE REFERENCES job_items(id)
                );
                CREATE TABLE IF NOT EXISTS output_media (
                    id TEXT PRIMARY KEY, item_id TEXT NOT NULL REFERENCES job_items(id),
                    kind TEXT NOT NULL, path TEXT NOT NULL, metadata TEXT NOT NULL
                );
                INSERT OR IGNORE INTO application_metadata (key, value) VALUES (
                    'queue_state',
                    '{"revision":1,"dispatch_state":"open","recovery_generation":null,"interrupted_job_ids":[]}'
                );
                CREATE TABLE IF NOT EXISTS output_commits (
                    attempt_id TEXT PRIMARY KEY REFERENCES job_attempts(id),
                    item_id TEXT NOT NULL REFERENCES job_items(id),
                    fingerprint TEXT NOT NULL, intent TEXT NOT NULL,
                    receipt TEXT, input_info TEXT, output_info TEXT
                );
                PRAGMA user_version = 5;
                COMMIT;
            """)
            connection.execute(
                "INSERT OR IGNORE INTO application_metadata VALUES ('cursor_secret', ?)",
                (secrets.token_hex(32),),
            )

    @contextmanager
    def connect(self):
        connection = sqlite3.connect(self.db_path, timeout=5)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        try:
            with connection:
                yield connection
        finally:
            connection.close()

    @staticmethod
    def replay(connection: sqlite3.Connection, scope: str, fingerprint: str):
        row = connection.execute("SELECT * FROM idempotency WHERE scope = ?", (scope,)).fetchone()
        if row is None:
            return None
        if row["fingerprint"] != fingerprint:
            raise AppError(
                "IDEMPOTENCY_KEY_REUSED", "此请求编号已用于不同内容，请重新发起操作。", 409
            )
        return row["status"], json.loads(row["response"]), True

    def lookup_import(self, scope: str, payload: dict):
        fingerprint = hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()
        with self.connect() as connection:
            return self.replay(connection, scope, fingerprint)

    def save_input(
        self,
        data: bytes,
        filename: str | None,
        role: str | None,
        scope: str,
        import_payload: dict | None = None,
        source_identity: dict | None = None,
    ) -> tuple[int, dict, bool]:
        name = display_name(filename)
        content_hash = hashlib.sha256(data).hexdigest()
        payload = import_payload or {"name": name, "role": role, "sha256": content_hash}
        fingerprint = hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()
        with self._write_lock, self.connect() as connection:
            replay = self.replay(connection, scope, fingerprint)
            if replay:
                return replay
            decoded = decode_image(data, self.settings.upload_bytes, self.settings.input_pixels)
            try:
                thumbnail = thumbnail_png(decoded.image)
                resource_id = identifier("ast" if role else "upl")
                media_id = identifier("med")
                now = time.time()
                metadata = {
                    "asset_id" if role else "upload_id": resource_id,
                    "original_name": name,
                    "format": decoded.format,
                    "bytes": len(data),
                    "width": decoded.image.width,
                    "height": decoded.image.height,
                    "content_sha256": content_hash,
                    "thumbnail_media_id": media_id,
                    "expires_at": utc_timestamp(now + 86_400),
                }
                if role:
                    metadata.update(
                        role=role, has_alpha=decoded.has_alpha, created_at=utc_timestamp(now)
                    )
                filenames = (f"{resource_id}.source", f"{media_id}.png")
                written: list[Path] = []
                try:
                    for blob_name, content in zip(filenames, (data, thumbnail)):
                        path = checked_local_path(self.blobs / blob_name, must_exist=False)
                        with path.open("xb") as stream:
                            written.append(path)
                            stream.write(content)
                            stream.flush()
                            os.fsync(stream.fileno())
                    encoded = json.dumps(metadata, ensure_ascii=False)
                    connection.execute(
                        "INSERT INTO resources VALUES (?, ?, ?, ?)",
                        (resource_id, "asset" if role else "upload", encoded, filenames[0]),
                    )
                    if source_identity is not None:
                        connection.execute(
                            "INSERT INTO resource_sources VALUES (?, ?, ?)",
                            (
                                resource_id,
                                device_for_storage(source_identity["device"]),
                                str(source_identity["inode"]),
                            ),
                        )
                    connection.execute(
                        "INSERT INTO media VALUES (?, ?, ?, ?)",
                        (
                            media_id,
                            resource_id,
                            filenames[1],
                            hashlib.sha256(thumbnail).hexdigest(),
                        ),
                    )
                    connection.execute(
                        "INSERT INTO idempotency VALUES (?, ?, ?, ?)",
                        (scope, fingerprint, 201, encoded),
                    )
                    connection.commit()
                except BaseException:
                    connection.rollback()
                    for path in written:
                        path.unlink(missing_ok=True)
                    raise
                return 201, metadata, False
            finally:
                decoded.image.close()

    def resource_metadata(self, connection, resource_id: str, kind: str) -> dict:
        row = connection.execute(
            "SELECT metadata FROM resources WHERE id = ? AND kind = ?", (resource_id, kind)
        ).fetchone()
        if row is None:
            raise AppError("NOT_FOUND", "输入资源不存在或类型不匹配。", 404)
        metadata = json.loads(row["metadata"])
        if kind == "asset":
            saved = connection.execute(
                "SELECT value FROM application_metadata WHERE key='material_presets'"
            ).fetchone()
            if saved and any(
                value and value.get("asset_id") == resource_id
                for preset in json.loads(saved["value"])
                for value in preset["globals"].values()
            ):
                metadata["expires_at"] = None
                return metadata
        references = connection.execute(
            "SELECT p.metadata FROM preparations p JOIN preparation_refs r "
            "ON p.id = r.preparation_id WHERE r.resource_id = ?",
            (resource_id,),
        )
        for reference in references:
            plan = json.loads(reference["metadata"])
            if plan["status"] in {"queued", "preparing", "consumed"} or (
                plan["status"] == "ready" and not is_expired(plan["expires_at"])
            ):
                metadata["expires_at"] = None
                break
        return metadata

    def presets(self, scope=None, payload=None, remove=None):
        with self.connect() as connection:
            if scope:
                connection.execute("BEGIN IMMEDIATE")
                fingerprint = hashlib.sha256(
                    json.dumps([payload, remove], sort_keys=True).encode()
                ).hexdigest()
                replay = self.replay(connection, scope, fingerprint)
                if replay:
                    return replay[1]
            row = connection.execute(
                "SELECT value FROM application_metadata WHERE key='material_presets'"
            ).fetchone()
            items = json.loads(row["value"]) if row else []
            if not scope:
                return items
            if remove:
                items = [item for item in items if item["id"] != remove]
                result = {"id": remove}
            else:
                if any(item["name"].casefold() == payload["name"].casefold() for item in items):
                    raise AppError("PRESET_EXISTS", "已有同名方案，请换一个名称。", 409)
                for role, value in payload["globals"].items():
                    if value and "asset_id" in value:
                        asset = self.resource_metadata(connection, value["asset_id"], "asset")
                        if asset["role"] != role:
                            raise AppError("ASSET_ROLE_MISMATCH", "素材用途不匹配。")
                        if is_expired(asset["expires_at"]):
                            raise AppError("RESOURCE_EXPIRED", "素材已过期，请重新导入。", 410)
                result = {"id": identifier("preset"), **payload}
                items.insert(0, result)
            connection.execute(
                "INSERT OR REPLACE INTO application_metadata VALUES ('material_presets', ?)",
                (json.dumps(items),),
            )
            connection.execute(
                "INSERT INTO idempotency VALUES (?, ?, 200, ?)",
                (scope, fingerprint, json.dumps(result)),
            )
            return result

    def get_asset(self, asset_id: str) -> dict:
        with self.connect() as connection:
            return self.resource_metadata(connection, asset_id, "asset")

    def read_resource(self, resource_id: str) -> bytes:
        with self.connect() as connection:
            row = connection.execute(
                "SELECT metadata, original_path FROM resources WHERE id = ?", (resource_id,)
            ).fetchone()
        if row is None:
            raise AppError("NOT_FOUND", "输入资源不存在。", 404)
        metadata = json.loads(row["metadata"])
        try:
            data, _ = read_import(
                str(self.blobs / row["original_path"]), self.settings.upload_bytes
            )
        except AppError as error:
            raise AppError("RESOURCE_UNAVAILABLE", "保存的输入副本无法安全读取。", 410) from error
        if hashlib.sha256(data).hexdigest() != metadata["content_sha256"]:
            raise AppError("RESOURCE_UNAVAILABLE", "保存的输入副本已经改变，请重新导入。", 410)
        return data

    def read_media(self, media_id: str) -> bytes:
        with self.connect() as connection:
            row = connection.execute("SELECT * FROM media WHERE id = ?", (media_id,)).fetchone()
        if row is None:
            raise AppError("NOT_FOUND", "预览不存在。", 404)
        try:
            path = checked_local_path(self.blobs / row["filename"])
            with path.open("rb") as stream:
                content = stream.read(1024 * 1024 + 1)
            if len(content) > 1024 * 1024 or hashlib.sha256(content).hexdigest() != row["sha256"]:
                raise AppError("MEDIA_UNAVAILABLE", "预览文件已改变，请重新导入图片。", 410)
            return content
        except (OSError, AppError) as error:
            raise AppError("MEDIA_UNAVAILABLE", "预览文件不可用，历史记录仍保留。", 410) from error


def is_expired(value: str | None) -> bool:
    return value is not None and datetime.fromisoformat(value).timestamp() <= time.time()


def read_import(path_value: str, max_bytes: int, *, with_identity: bool = False):
    path = checked_local_path(path_value)
    try:
        before = path.stat(follow_symlinks=False)
        if not stat.S_ISREG(before.st_mode):
            raise AppError("INVALID_PATH", "请选择一个本地图片文件。")
        if before.st_size > max_bytes:
            raise AppError("UPLOAD_TOO_LARGE", "图片超过大小限制。", 413)
        with path.open("rb") as stream:
            opened = os.fstat(stream.fileno())
            if (before.st_dev, before.st_ino) != (opened.st_dev, opened.st_ino):
                raise AppError("SOURCE_CHANGED", "素材已改变，请重新选择。", 409)
            data = stream.read(max_bytes + 1)
            after = os.fstat(stream.fileno())
        checked_local_path(path)
        current = path.stat(follow_symlinks=False)

        def identity(stat):
            return stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns

        if identity(before) != identity(after) or identity(after) != identity(current):
            raise AppError("SOURCE_CHANGED", "素材已改变，请重新选择。", 409)
        if len(data) > max_bytes:
            raise AppError("UPLOAD_TOO_LARGE", "图片超过大小限制。", 413)
        if with_identity:
            return data, path.name, {"device": before.st_dev, "inode": before.st_ino}
        return data, path.name
    except OSError as error:
        raise AppError("INPUT_UNREADABLE", "无法读取素材，请检查文件权限。") from error
