"""Resolve cutout engine readiness for planning, job submission and workers."""

from __future__ import annotations

from .errors import AppError


def engine_entry(runtime: dict, engine_id: str = "local") -> dict | None:
    engines = runtime.get("engines")
    if isinstance(engines, list):
        for entry in engines:
            if isinstance(entry, dict) and entry.get("id") == engine_id:
                return entry
        return None
    # Older snapshots (and tests) only expose the local model fields.
    if engine_id != "local":
        return None
    blocking = runtime.get("blocking_reasons") or []
    ready = bool(runtime.get("model_ready")) and not blocking
    reason = None if ready else (blocking[0] if blocking else "MODEL_NOT_READY")
    return {
        "id": "local",
        "label": "本机模型",
        "ready": ready,
        "model_id": runtime.get("model_id"),
        "model_digest": runtime.get("model_digest"),
        "reason": reason,
    }


def require_model_runtime(runtime: dict, snapshot: dict) -> None:
    """Raise the same stable errors as before for local plans; explicit errors for cloud."""
    engine_id = snapshot.get("engine", "local")
    if engine_id == "local":
        if not runtime.get("model_ready") or runtime.get("blocking_reasons"):
            raise AppError("MODEL_NOT_READY", "模型或处理依赖尚未就绪。", 503)
        if any(
            not runtime.get(key) or runtime[key] != snapshot.get(key)
            for key in ("model_id", "model_digest")
        ):
            raise AppError("MODEL_VERSION_UNAVAILABLE", "计划指定的模型版本已不可用。", 409)
        if isinstance(runtime.get("engines"), list):
            entry = engine_entry(runtime, "local")
            if entry is None or not entry.get("ready"):
                raise AppError("MODEL_NOT_READY", "模型或处理依赖尚未就绪。", 503)
        return
    entry = engine_entry(runtime, engine_id)
    if entry is None:
        raise AppError(
            "MODEL_VERSION_UNAVAILABLE", "计划指定的外部抠图引擎不可用，请重新检查配置。", 409
        )
    if not entry.get("ready"):
        reason = entry.get("reason")
        if reason == "API_KEY_MISSING":
            raise AppError(
                "MODEL_VERSION_UNAVAILABLE",
                "计划使用的外部 API 密钥已被清除，请重新配置后重新检查。",
                409,
            )
        raise AppError("MODEL_NOT_READY", "外部抠图引擎尚未就绪，请检查系统设置。", 503)
    if entry.get("model_id") != snapshot.get("model_id") or entry.get(
        "model_digest"
    ) != snapshot.get("model_digest"):
        raise AppError("MODEL_VERSION_UNAVAILABLE", "计划指定的模型版本已不可用。", 409)
