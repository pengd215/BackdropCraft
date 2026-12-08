"""Remembered native launch choice. Stores no secrets and never downloads weights."""

import json
import os
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

from .errors import AppError
from .models import MODEL_SELECTIONS, matches_spec, model_spec
from .paths import checked_local_path

PREFERENCES_VERSION = 1
PREFERENCES_NAME = "startup-choice.json"


def preferences_path(data_dir: Path) -> Path:
    return checked_local_path(Path(data_dir).absolute() / PREFERENCES_NAME, must_exist=False)


def _read(data_dir: Path) -> dict | None:
    try:
        path = preferences_path(data_dir)
        if not path.is_file():
            return None
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (AppError, OSError, ValueError):
        return None
    return payload if isinstance(payload, dict) else None


def resolve(data_dir: Path) -> dict | None:
    """Return the remembered choice, or None when the launcher must ask again.

    A stale memory (weight replaced, moved, or deleted) is dropped so the caller is
    forced through the visible confirmation instead of loading an unverified file.
    """
    payload = _read(data_dir)
    if payload is None or payload.get("version") != PREFERENCES_VERSION:
        return None
    selection = payload.get("model_selection")
    if selection is None:
        return (
            {"model_selection": None, "model_dir": None}
            if payload.get("declined_model") is True
            else None
        )
    if selection not in MODEL_SELECTIONS or not isinstance(payload.get("model_dir"), str):
        return None
    try:
        spec = model_spec(selection)
        root = checked_local_path(Path(payload["model_dir"]), must_exist=True)
    except AppError:
        return None
    if payload.get("model_sha256") != spec["sha256"] or not matches_spec(root, selection):
        return None
    return {"model_selection": selection, "model_dir": root}


def save(data_dir: Path, selection: str | None, model_dir: Path | None = None) -> dict:
    folder = checked_local_path(Path(data_dir).absolute(), must_exist=False)
    folder.mkdir(parents=True, exist_ok=True)
    checked_local_path(folder)
    if selection is None:
        payload = {
            "version": PREFERENCES_VERSION,
            "declined_model": True,
            "recorded_at": datetime.now(UTC).isoformat(timespec="seconds"),
        }
    else:
        spec = model_spec(selection)
        root = checked_local_path(Path(model_dir).absolute(), must_exist=False)
        payload = {
            "version": PREFERENCES_VERSION,
            "declined_model": False,
            "model_selection": selection,
            "model_id": spec["model_id"],
            "model_dir": str(root),
            "model_sha256": spec["sha256"],
            "acknowledged_experimental": True,
            "recorded_at": datetime.now(UTC).isoformat(timespec="seconds"),
        }
    path = folder / PREFERENCES_NAME
    temporary = folder / f".{PREFERENCES_NAME}.{uuid4().hex}.tmp"
    try:
        with temporary.open("x", encoding="utf-8") as stream:
            stream.write(json.dumps(payload, ensure_ascii=False, indent=2) + "\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    except OSError as error:
        raise AppError(
            "PREFERENCES_WRITE_FAILED", "无法记录本机启动选择，本次仍可使用。", 503
        ) from error
    finally:
        try:
            if temporary.exists():
                temporary.unlink()
        except OSError:
            pass
    return payload


def clear(data_dir: Path) -> bool:
    try:
        path = preferences_path(data_dir)
        if not path.is_file():
            return False
        path.unlink()
    except (AppError, OSError):
        return False
    return True
