import argparse
import hashlib
import json
import re
import sqlite3
import sys
import time
from contextlib import ExitStack
from copy import deepcopy
from pathlib import Path
from uuid import uuid4

from .config import Settings
from .errors import AppError
from .images import LAYOUT_PROFILE, canvas_size, compose, decode_image
from .inference import CutoutSession
from .models import MODEL_SELECTIONS
from .outputs import write_png_no_replace
from .paths import _check_ancestors, checked_local_path
from .planning import _output_relative_path
from .security import utc_timestamp
from .storage import Store, display_name, read_import

PIPELINE_VERSION = "single-u2netp-v1"


class SingleImageProcessor:
    def __init__(self, store: Store, session: CutoutSession):
        self.store = store
        self.session = session

    def process(
        self,
        input_path: Path,
        output_root: Path,
        *,
        background: str | Path = "#FFFFFF",
        ratio: str = "original",
        logo: Path | None = None,
        watermark: Path | None = None,
        acknowledge_opaque_overlays: bool = False,
    ) -> dict:
        settings = self.store.settings
        source = checked_local_path(input_path)
        destination = checked_local_path(output_root, must_exist=False)
        target = checked_local_path(
            destination / _output_relative_path(display_name(source.name)), must_exist=False
        )
        if _check_ancestors(target, must_exist=False) is not None:
            raise AppError("OUTPUT_CONFLICT", "输出目标已经存在，未覆盖，请更换输出目录。", 409)
        if isinstance(background, str) and not re.fullmatch(r"#[0-9a-fA-F]{6}", background):
            raise AppError("VALIDATION_ERROR", "纯色背景必须使用 #RRGGBB。", 422)
        operation_id = uuid4().hex
        started = time.perf_counter()
        with ExitStack() as stack:
            inputs = {}
            images = {}
            for role, path in (
                ("product", source),
                ("background", background),
                ("logo", logo),
                ("watermark", watermark),
            ):
                if path is None or role == "background" and isinstance(path, str):
                    continue
                local = checked_local_path(path)
                content, name = read_import(str(local), settings.upload_bytes)
                decoded = decode_image(content, settings.upload_bytes, settings.input_pixels)
                stack.callback(decoded.image.close)
                images[role] = decoded.image
                inputs[role] = {
                    "path": str(local),
                    "name": name,
                    "content_sha256": hashlib.sha256(content).hexdigest(),
                    "bytes": len(content),
                    "width": decoded.image.width,
                    "height": decoded.image.height,
                    "has_alpha": decoded.has_alpha,
                }
            size = canvas_size(*images["product"].size, ratio, settings.output_pixels)
            warnings = [
                {
                    "code": "OPAQUE_OVERLAY",
                    "role": role,
                    "message": "素材没有透明像素，可能遮挡商品。",
                }
                for role in ("logo", "watermark")
                if role in inputs and not inputs[role]["has_alpha"]
            ]
            if warnings and not acknowledge_opaque_overlays:
                raise AppError(
                    "WARNINGS_NOT_ACKNOWLEDGED",
                    "请确认不透明 Logo/水印警告后重新执行。",
                    409,
                    details=[
                        {"field": f"/{warning['role']}", "reason": warning["code"]}
                        for warning in warnings
                    ],
                )
            metadata = {
                "operation_id": operation_id,
                "status": "running",
                "stage": "removing_background",
                "started_at": utc_timestamp(time.time()),
                "finished_at": None,
                "elapsed_ms": None,
                "inputs": inputs,
                "output": None,
                "warnings": warnings,
                "error": None,
                "snapshot": {
                    "pipeline_version": PIPELINE_VERSION,
                    "model": deepcopy(self.session.model),
                    "ratio": ratio,
                    "output_format": "png",
                    "layout_profile": deepcopy(LAYOUT_PROFILE),
                    "background": background
                    if isinstance(background, str)
                    else {"content_sha256": inputs["background"]["content_sha256"]},
                    "output_width": size[0],
                    "output_height": size[1],
                    "target_path": str(target),
                },
            }
            with self.store.connect() as connection:
                connection.execute(
                    "INSERT INTO image_operations VALUES (?, ?, NULL, NULL)",
                    (operation_id, json.dumps(metadata)),
                )

            def save_metadata():
                with self.store.connect() as connection:
                    connection.execute(
                        "UPDATE image_operations SET metadata = ? WHERE id = ?",
                        (json.dumps(metadata), operation_id),
                    )

            def record_intent(intent):
                updated = {**metadata, "status": "commit_pending", "stage": "committing"}
                with self.store.connect() as connection:
                    connection.execute(
                        "UPDATE image_operations SET metadata = ?, intent = ? WHERE id = ?",
                        (json.dumps(updated), json.dumps(intent), operation_id),
                    )
                metadata.update(updated)

            def record_committed(receipt):
                updated = {
                    **metadata,
                    "status": "succeeded",
                    "stage": "completed",
                    "output": receipt,
                    "finished_at": receipt["committed_at"],
                    "elapsed_ms": round((time.perf_counter() - started) * 1000, 3),
                }
                with self.store.connect() as connection:
                    connection.execute(
                        "UPDATE image_operations SET metadata = ?, receipt = ? WHERE id = ?",
                        (json.dumps(updated), json.dumps(receipt), operation_id),
                    )
                metadata.update(updated)

            try:
                foreground = self.session.cutout(images["product"])
                stack.callback(foreground.close)
                if foreground.mode != "RGBA" or foreground.size != images["product"].size:
                    raise AppError(
                        "MODEL_OUTPUT_INVALID", "抠图结果尺寸或颜色模式异常，未生成成品。", 500
                    )
                metadata.update(stage="compositing", runtime=deepcopy(self.session.runtime_details))
                save_metadata()
                result = compose(
                    foreground,
                    images.get("background", background),
                    ratio,
                    logo=images.get("logo"),
                    watermark=images.get("watermark"),
                    max_pixels=settings.output_pixels,
                )
                stack.callback(result.close)
                for item in inputs.values():
                    current, _ = read_import(item["path"], settings.upload_bytes)
                    if hashlib.sha256(current).hexdigest() != item["content_sha256"]:
                        raise AppError(
                            "INPUT_CHANGED", "推理期间输入或素材已改变，未写出成品。", 409
                        )
                metadata["stage"] = "writing"
                save_metadata()
                receipt = write_png_no_replace(
                    result,
                    target,
                    operation_id=operation_id,
                    record_intent=record_intent,
                    record_committed=record_committed,
                )
                return {**metadata, "output": receipt}
            except Exception as error:
                if not isinstance(error, AppError):
                    error = AppError(
                        "IMAGE_PROCESSING_FAILED", "单图处理失败，请检查本地运行环境。", 500
                    )
                error.details.append(
                    {"field": None, "reason": "operation_record", "operation_id": operation_id}
                )
                try:
                    with self.store.connect() as connection:
                        row = connection.execute(
                            "SELECT intent, receipt FROM image_operations WHERE id = ?",
                            (operation_id,),
                        ).fetchone()
                    metadata.update(
                        status="interrupted"
                        if row["intent"] is not None or row["receipt"] is not None
                        else "failed",
                        finished_at=utc_timestamp(time.time()),
                        elapsed_ms=round((time.perf_counter() - started) * 1000, 3),
                        error=error.payload(f"req_{operation_id}")["error"],
                    )
                    save_metadata()
                except sqlite3.Error:
                    error.details.append(
                        {
                            "field": None,
                            "reason": "journal_unavailable",
                            "operation_id": operation_id,
                        }
                    )
                raise error from None


def get_operation(store: Store, operation_id: str) -> dict:
    with store.connect() as connection:
        row = connection.execute(
            "SELECT * FROM image_operations WHERE id = ?", (operation_id,)
        ).fetchone()
    if row is None:
        raise AppError("NOT_FOUND", "单图开发操作记录不存在。", 404)
    metadata = json.loads(row["metadata"])
    return {
        **metadata,
        "commit_intent": json.loads(row["intent"]) if row["intent"] else None,
        "commit_receipt": json.loads(row["receipt"]) if row["receipt"] else None,
        "requires_reconciliation": metadata["status"] == "interrupted"
        or (
            row["receipt"] is None
            and (row["intent"] is not None or metadata["status"] == "running")
        ),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="真实单图开发流水线；不是任务队列或最终用户界面")
    commands = parser.add_subparsers(dest="action", required=True)
    run = commands.add_parser("run", help="显式使用本地模型处理一张图片")
    run.add_argument("--input", type=Path, required=True)
    run.add_argument("--output-root", type=Path, required=True)
    run.add_argument("--model", choices=list(MODEL_SELECTIONS), required=True)
    run.add_argument("--model-dir", type=Path, required=True)
    run.add_argument("--data-dir", type=Path, required=True)
    run.add_argument("--ratio", choices=["original", "1:1", "4:3"], default="original")
    backgrounds = run.add_mutually_exclusive_group()
    backgrounds.add_argument("--background", default="#FFFFFF")
    backgrounds.add_argument("--background-image", type=Path)
    run.add_argument("--logo", type=Path)
    run.add_argument("--watermark", type=Path)
    run.add_argument("--acknowledge-opaque-overlays", action="store_true")
    show = commands.add_parser("show", help="读取提交意图及成品记录；不自动恢复或删除文件")
    show.add_argument("--operation-id", required=True)
    show.add_argument("--data-dir", type=Path, required=True)
    args = parser.parse_args()
    try:
        store = Store(Settings(data_dir=args.data_dir.absolute()))
        if args.action == "show":
            result = get_operation(store, args.operation_id)
        else:
            session = CutoutSession(args.model_dir.absolute(), args.model)
            processor = SingleImageProcessor(store, session)
            result = processor.process(
                args.input.absolute(),
                args.output_root.absolute(),
                background=args.background_image.absolute()
                if args.background_image
                else args.background,
                ratio=args.ratio,
                logo=args.logo.absolute() if args.logo else None,
                watermark=args.watermark.absolute() if args.watermark else None,
                acknowledge_opaque_overlays=args.acknowledge_opaque_overlays,
            )
        print(json.dumps(result, ensure_ascii=False))
    except (AppError, sqlite3.Error, OSError) as error:
        if not isinstance(error, AppError):
            error = AppError(
                "LOCAL_STORAGE_UNAVAILABLE", "无法访问本地操作记录或文件，请检查空间和权限。", 503
            )
        print(json.dumps(error.payload(f"req_{uuid4().hex}"), ensure_ascii=False), file=sys.stderr)
        raise SystemExit(1) from None


if __name__ == "__main__":
    main()
