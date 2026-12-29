from datetime import datetime

from .config import Settings
from .images import LAYOUT_PROFILE


def capabilities(settings: Settings, runtime: dict | None = None) -> dict:
    return {
        "api_version": "v1",
        "capabilities_revision": 1,
        "timezone": str(datetime.now().astimezone().tzinfo),
        "input_formats": ["jpeg", "png", "bmp", "webp"],
        "output_formats": ["png"],
        "ratios": ["original", "1:1", "4:3"],
        "composition_policy": "expand_canvas",
        "layout_profile": LAYOUT_PROFILE,
        "limits": {
            "upload_bytes": settings.upload_bytes,
            "input_pixels": settings.input_pixels,
            "output_pixels": settings.output_pixels,
            "scan_candidates": 2000,
            "page_size_max": 200,
        },
        "expiry_seconds": {"unbound_input": 86400, "scan": 86400, "ready_plan": 1800},
        "features": {"cancel": True, "retry": True, "incremental_skip": False},
        "runtime": runtime
        if runtime is not None
        else {
            "model_ready": False,
            "worker_ready": False,
            "model_id": None,
            "model_digest": None,
            "pipeline_version": "foundation-v1",
            "blocking_reasons": ["MODEL_NOT_READY", "WORKER_NOT_READY"],
        },
    }
