"""Render one product preview for brightness tuning before a job is submitted.

Only the first processable item of a ready plan is cut out; the cutout and its
overlays are cached so moving the brightness slider only re-composites. Nothing is
published, reserved or written to the output folder here.
"""

from __future__ import annotations

import hashlib
import json
import threading
from io import BytesIO
from pathlib import Path, PurePosixPath

from .cloud import CLOUD_PROVIDERS, CloudCutoutSession, cloud_spec
from .errors import AppError
from .images import compose, decode_image
from .inference import CutoutSession
from .paths import checked_local_path
from .storage import read_import

_SKIPPED_EXISTING = {"verified", "protected"}


def first_preview_item(result: dict) -> dict | None:
    for item in result.get("items", []):
        if item.get("preflight_error"):
            continue
        if item.get("existing") in _SKIPPED_EXISTING:
            continue
        return item
    return None


class PreviewService:
    """Plan-scoped preview cache; one cutout at a time to bound memory."""

    def __init__(self, store):
        self.store = store
        self._lock = threading.Lock()
        self._session: CutoutSession | None = None
        self._cache: dict | None = None

    def _session_for(self) -> CutoutSession:
        settings = self.store.settings
        if not settings.model_selection or not settings.model_dir:
            raise AppError("MODEL_NOT_READY", "尚未启用模型，不能生成预览。", 503)
        if self._session is None:
            self._session = CutoutSession(settings.model_dir, settings.model_selection)
        return self._session

    def _engine_for(self, request: dict):
        engine = request.get("engine", "local")
        if engine == "local":
            return self._session_for()
        if engine not in CLOUD_PROVIDERS:
            raise AppError("PREVIEW_UNAVAILABLE", "计划使用的抠图引擎不可用。", 409)
        session = CloudCutoutSession(self.store, engine)
        try:
            session.prepare()
        except AppError as error:
            raise AppError("PREVIEW_UNAVAILABLE", error.message, 409) from error
        return session

    def _close_cache(self) -> None:
        if self._cache is not None:
            for image in self._cache["images"].values():
                image.close()
            self._cache["cutout"].close()
            self._cache = None

    def release(self) -> None:
        with self._lock:
            self._close_cache()
            self._session = None

    def _load(self, plan_id: str) -> dict:
        settings = self.store.settings
        with self.store.connect() as connection:
            row = connection.execute(
                "SELECT metadata, payload, result FROM preparations WHERE id = ? AND kind = 'plan'",
                (plan_id,),
            ).fetchone()
            if row is None:
                raise AppError("NOT_FOUND", "计划不存在。", 404)
            metadata = json.loads(row["metadata"])
            if metadata.get("status") != "ready":
                raise AppError("PREVIEW_UNAVAILABLE", "计划当前不能预览，请重新检查配置。", 409)
            context = json.loads(row["payload"])
            result = json.loads(row["result"])
            request = context["request"]
            engine = request.get("engine", "local")
            snapshot = result.get("snapshot") or {}
            if snapshot.get("engine", "local") != engine:
                raise AppError("PREVIEW_UNAVAILABLE", "计划的抠图引擎已变化，请重新检查配置。", 409)
            if engine != "local":
                if engine not in CLOUD_PROVIDERS:
                    raise AppError("PREVIEW_UNAVAILABLE", "计划使用的抠图引擎不可用。", 409)
                spec = cloud_spec(engine)
                if (
                    snapshot.get("model_id") != spec["model_id"]
                    or snapshot.get("model_digest") != spec["digest"]
                ):
                    raise AppError(
                        "PREVIEW_UNAVAILABLE", "计划的抠图引擎版本已变化，请重新检查配置。", 409
                    )
            item = first_preview_item(result)
            if item is None:
                raise AppError("PREVIEW_UNAVAILABLE", "没有可预览的产品图。", 409)
            scan = None
            if request["source"]["kind"] == "folder":
                scan_row = connection.execute(
                    "SELECT metadata FROM preparations WHERE id = ? AND kind = 'scan'",
                    (request["source"]["scan_id"],),
                ).fetchone()
                if scan_row is None:
                    raise AppError("PREVIEW_UNAVAILABLE", "来源扫描已失效，请重新扫描。", 409)
                scan = json.loads(scan_row["metadata"])

        if request["source"]["kind"] == "single":
            content = self.store.read_resource(request["source"]["upload_id"])
        else:
            source = checked_local_path(
                Path(scan["input_root"]).joinpath(*PurePosixPath(item["relative_path"]).parts)
            )
            content, _ = read_import(str(source), settings.upload_bytes)
        if hashlib.sha256(content).hexdigest() != item["content_sha256"]:
            raise AppError("PREVIEW_UNAVAILABLE", "原图已改变，请重新扫描后再预览。", 409)
        decoded = decode_image(content, settings.upload_bytes, settings.input_pixels)
        try:
            cutout = self._engine_for(request).cutout(decoded.image)
        finally:
            decoded.image.close()

        assets = {asset["asset_id"]: asset for asset in result["snapshot"]["assets"]}
        images: dict[str, object] = {}
        try:
            for role, value in item["effective"].items():
                if not value or "asset_id" not in value:
                    continue
                payload = self.store.read_resource(value["asset_id"])
                if (
                    hashlib.sha256(payload).hexdigest()
                    != assets[value["asset_id"]]["content_sha256"]
                ):
                    raise AppError("PREVIEW_UNAVAILABLE", "素材副本已改变，请重新检查配置。", 409)
                image = decode_image(payload, settings.upload_bytes, settings.input_pixels)
                images[role] = image.image
        except Exception:
            cutout.close()
            for image in images.values():
                image.close()
            raise
        background = images.get("background")
        if background is None:
            background = item["effective"]["background"]["color"]
        return {
            "key": (plan_id, item["sequence"], item["content_sha256"]),
            "cutout": cutout,
            "images": images,
            "background": background,
            "ratio": request["ratio"],
        }

    def render(self, plan_id: str, brightness: int) -> bytes:
        if isinstance(brightness, bool) or not isinstance(brightness, int):
            raise AppError("VALIDATION_ERROR", "产品亮度必须是整数。", 422)
        if not 50 <= brightness <= 200:
            raise AppError("VALIDATION_ERROR", "产品亮度必须在 50–200% 之间。", 422)
        with self._lock:
            if self._cache is None or self._cache["key"][0] != plan_id:
                loaded = self._load(plan_id)
                self._close_cache()
                self._cache = loaded
            cache = self._cache
            result = compose(
                cache["cutout"],
                cache["background"],
                cache["ratio"],
                logo=cache["images"].get("logo"),
                watermark=cache["images"].get("watermark"),
                max_pixels=self.store.settings.output_pixels,
                brightness=brightness / 100,
            )
            try:
                output = BytesIO()
                result.save(output, format="PNG")
                return output.getvalue()
            finally:
                result.close()
