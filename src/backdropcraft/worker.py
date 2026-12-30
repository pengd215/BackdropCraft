import errno
import hashlib
import logging
import multiprocessing
import os
import sqlite3
import stat
import threading
import time
from contextlib import ExitStack
from copy import deepcopy
from dataclasses import replace
from io import BytesIO
from pathlib import Path, PurePosixPath
from uuid import uuid4

from PIL import Image

from .capabilities import capabilities
from .cloud import CLOUD_PROVIDERS, CloudCutoutSession, cloud_spec
from .credentials import CloudCredentials
from .engines import active_engine
from .errors import AppError
from .images import LAYOUT_PROFILE, compose, decode_image, thumbnail_png
from .inference import CutoutSession, _dependencies
from .models import matches_spec, model_spec, verified_model_bytes
from .outputs import write_png_no_replace
from .paths import checked_local_path
from .processing import PIPELINE_VERSION
from .reconciliation import record_publication
from .storage import Store

MODEL_REVERIFY_SECONDS = 30

logger = logging.getLogger(__name__)
SYSTEM_ERRORS = {
    "MODEL_NOT_READY",
    "MODEL_LOAD_FAILED",
    "MODEL_DEPENDENCIES_UNAVAILABLE",
    "MODEL_RUNTIME_MISMATCH",
    "MODEL_INTEGRITY_FAILED",
    "MODEL_VERSION_UNAVAILABLE",
    "DISK_FULL",
    "OUTPUT_UNWRITABLE",
    "OUTPUT_COMMIT_UNSUPPORTED",
    "OUTPUT_COMMIT_UNRECORDED",
    "OUTPUT_INTENT_UNRECORDED",
    "OUTPUT_CHANGED",
    "API_KEY_MISSING",
    "API_KEY_INVALID",
    "API_KEY_UNREADABLE",
    "CREDENTIAL_STORAGE_UNAVAILABLE",
}


class EngineSessions:
    """Create local/cloud sessions lazily for the engine frozen into each plan."""

    def __init__(self, store, settings):
        self.store = store
        self.settings = settings
        self._local = None

    def for_snapshot(self, snapshot):
        engine_id = snapshot.get("engine", "local")
        if engine_id == "local":
            if not self.settings.model_selection or not self.settings.model_dir:
                raise AppError("MODEL_NOT_READY", "尚未启用模型，或处理依赖尚未就绪。", 503)
            if self._local is None:
                self._local = CutoutSession(self.settings.model_dir, self.settings.model_selection)
            session = self._local
        else:
            if engine_id not in CLOUD_PROVIDERS:
                raise AppError("MODEL_VERSION_UNAVAILABLE", "任务冻结的抠图引擎当前不可用。", 409)
            # Fresh session per job so a replaced API key is picked up without restarting.
            session = CloudCutoutSession(self.store, engine_id)
        if (
            snapshot.get("model_id") != session.model["model_id"]
            or snapshot.get("model_digest") != session.model["sha256"]
            or snapshot.get("pipeline_version") != PIPELINE_VERSION
            or snapshot.get("layout_profile") != LAYOUT_PROFILE
        ):
            raise AppError(
                "MODEL_VERSION_UNAVAILABLE", "任务冻结的处理版本与当前环境不符，未执行。", 409
            )
        return session


class InstanceLock:
    def __init__(self, root: Path, filename="service.lock"):
        root = checked_local_path(root, must_exist=False)
        root.mkdir(parents=True, exist_ok=True)
        path = checked_local_path(root / filename, must_exist=False)
        try:
            self.stream = path.open("x+b")
            self.stream.write(b"0")
            self.stream.flush()
        except FileExistsError:
            self.stream = path.open("r+b")
        try:
            self.stream.seek(0)
            if os.name == "nt":
                import msvcrt

                msvcrt.locking(self.stream.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(self.stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as error:
            self.stream.close()
            raise AppError(
                "SERVICE_ALREADY_RUNNING", "此数据目录已有本机服务运行，请使用原启动链接。", 409
            ) from error

    def close(self):
        self.stream.close()


def _blob(jobs, item_id, image, kind, edge):
    try:
        root = checked_local_path(jobs.store.root / "previews", must_exist=False)
        root.mkdir(exist_ok=True)
        path = checked_local_path(root / f"{uuid4().hex}.png", must_exist=False)
        data = thumbnail_png(image, edge)
        with path.open("xb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
            info = os.fstat(stream.fileno())
    except OSError as error:
        code = (
            "DISK_FULL"
            if error.errno == errno.ENOSPC or getattr(error, "winerror", None) == 112
            else "OUTPUT_UNWRITABLE"
        )
        raise AppError(code, "无法保存任务预览，请检查数据目录权限及剩余空间。", 503) from error
    with Image.open(BytesIO(data)) as preview:
        dimensions = {"width": preview.width, "height": preview.height}
    return jobs.register_media(
        item_id,
        kind,
        path,
        {
            **dimensions,
            "sha256": hashlib.sha256(data).hexdigest(),
            "bytes": len(data),
            "device": info.st_dev,
            "inode": info.st_ino,
        },
    )


def parent_alive():
    parent = multiprocessing.parent_process()
    return parent is None or parent.is_alive()


def require_parent():
    if not parent_alive():
        raise AppError("WORKER_INTERRUPTED", "本机服务已退出，工作进程停止写入。", 503)


def execute_item(jobs, session, claimed, selected, attempt_id):
    from .storage import read_import

    frozen = selected["frozen"]
    item_id = selected["item_id"]
    context = claimed["context"]
    request = context["request"]
    settings = jobs.store.settings
    snapshot = context["snapshot"]
    if (
        snapshot.get("engine", "local") != getattr(session, "engine_id", "local")
        or snapshot["model_id"] != session.model["model_id"]
        or snapshot["model_digest"] != session.model["sha256"]
        or snapshot["pipeline_version"] != PIPELINE_VERSION
        or snapshot["layout_profile"] != LAYOUT_PROFILE
    ):
        raise AppError(
            "MODEL_VERSION_UNAVAILABLE", "任务冻结的处理版本与当前环境不符，未执行。", 409
        )
    if frozen["preflight_error"]:
        previous = frozen["preflight_error"]
        raise AppError(previous["code"], previous["message"], 422)
    with ExitStack() as stack:
        if request["source"]["kind"] == "single":
            source_content = jobs.store.read_resource(request["source"]["upload_id"])
        else:
            source = checked_local_path(
                Path(context["input_root"]).joinpath(*PurePosixPath(frozen["relative_path"]).parts)
            )
            source_content, _ = read_import(str(source), settings.upload_bytes)
        if hashlib.sha256(source_content).hexdigest() != frozen["content_sha256"]:
            raise AppError("INPUT_CHANGED", "原图内容已改变，请重新扫描并创建任务。", 409)
        decoded = decode_image(source_content, settings.upload_bytes, settings.input_pixels)
        stack.callback(decoded.image.close)
        del source_content
        product = decoded.image
        input_info = {
            "width": product.width,
            "height": product.height,
            "thumbnail_media_id": _blob(jobs, item_id, product, "input_thumbnail", 256),
        }
        if request["source"]["kind"] == "single":
            input_info["preview_media_id"] = _blob(jobs, item_id, product, "input_preview", 1280)
        assets = {item["asset_id"]: item for item in snapshot["assets"]}
        images = {}
        for role, value in frozen["effective"].items():
            if value is None or "asset_id" not in value:
                continue
            content = jobs.store.read_resource(value["asset_id"])
            if hashlib.sha256(content).hexdigest() != assets[value["asset_id"]]["content_sha256"]:
                raise AppError("RESOURCE_UNAVAILABLE", "任务素材副本已改变，未执行。", 410)
            asset = decode_image(content, settings.upload_bytes, settings.input_pixels)
            stack.callback(asset.image.close)
            images[role] = asset.image
        require_parent()
        jobs.stage(item_id, attempt_id, "removing_background")
        foreground = session.cutout(product)
        stack.callback(foreground.close)
        jobs.stage(item_id, attempt_id, "compositing")
        background = images.get("background")
        if background is None:
            background = frozen["effective"]["background"]["color"]
        result = compose(
            foreground,
            background,
            request["ratio"],
            logo=images.get("logo"),
            watermark=images.get("watermark"),
            max_pixels=settings.output_pixels,
            brightness=request.get("brightness", 100) / 100,
        )
        stack.callback(result.close)
        if result.size != (frozen["output_width"], frozen["output_height"]):
            raise AppError("PLAN_STALE", "成品尺寸与任务快照不符，未写入。", 409)
        if request["source"]["kind"] == "folder":
            current, _ = read_import(str(source), settings.upload_bytes)
            if hashlib.sha256(current).hexdigest() != frozen["content_sha256"]:
                raise AppError("INPUT_CHANGED", "推理期间原图改变，未写出成品。", 409)
        jobs.stage(item_id, attempt_id, "saving")
        target = checked_local_path(
            Path(request["output_root"]).joinpath(
                *PurePosixPath(frozen["output_relative_path"]).parts
            ),
            must_exist=False,
        )
        output_info = {
            "width": result.width,
            "height": result.height,
            "format": "png",
            "relative_path": frozen["output_relative_path"],
            "thumbnail_media_id": _blob(jobs, item_id, result, "output_thumbnail", 256),
            "preview_media_id": _blob(jobs, item_id, result, "output_preview", 1280),
        }

        def committed(receipt):
            record_publication(jobs, item_id, attempt_id, receipt, input_info, output_info)
            output_info["content_media_id"] = jobs.register_media(
                item_id,
                "output_content",
                target,
                {
                    "sha256": receipt["sha256"],
                    "bytes": receipt["bytes"],
                    "device": receipt["target_identity"]["device"],
                    "inode": receipt["target_identity"]["inode"],
                    "width": result.width,
                    "height": result.height,
                    "filename": target.name,
                },
            )
            jobs.succeed(item_id, attempt_id, receipt, input_info, output_info)

        def record_intent(intent):
            require_parent()
            jobs.record_intent(item_id, intent)

        require_parent()
        product_mode = request.get("product_mode")
        options = {}
        if product_mode:
            from .products import folder_for, prepare_folder

            try:
                prepare_folder(folder_for(request["output_root"], frozen))
            except OSError as exc:
                from .outputs import _io_code

                if _io_code(exc) == "DISK_FULL":
                    raise AppError("DISK_FULL", "磁盘空间不足。") from exc
                raise AppError(
                    "PRODUCT_DIRECTORY_UNAVAILABLE", "成图目录不可写，请检查权限。"
                ) from exc
            if frozen.get("previous"):
                if context.get("existing_action") != "replace" or frozen["existing"] != "verified":
                    raise AppError("OUTPUT_CONFLICT", "未授权覆盖成图。")
                options["replace_verified"] = frozen["previous"]
        try:
            write_png_no_replace(
                result,
                target,
                operation_id=uuid4().hex,
                record_intent=record_intent,
                record_committed=committed,
                **options,
            )
        except AppError as error:
            if product_mode and error.code == "OUTPUT_UNWRITABLE":
                raise AppError(
                    "PRODUCT_DIRECTORY_UNAVAILABLE", "无法写入此产品的成图目录，请检查权限。"
                ) from error
            raise


def run_claimed(jobs, session, claimed, stop):
    if stop.is_set() or not parent_alive():
        jobs.recover()
        return
    try:
        if hasattr(session, "for_snapshot"):
            session = session.for_snapshot(claimed["context"]["snapshot"])
        session.prepare()
    except AppError as error:
        if stop.is_set() or not parent_alive():
            jobs.recover()
        else:
            jobs.finish_run(claimed["job_id"], error)
        return
    if stop.is_set() or not parent_alive():
        jobs.recover()
        return
    if not jobs.running(claimed["job_id"]):
        jobs.finish_run(claimed["job_id"])
        return
    for selected in claimed["items"]:
        if stop.is_set() or not parent_alive():
            jobs.recover()
            return
        attempt_id = jobs.start_item(claimed["job_id"], selected["item_id"])
        if attempt_id is None:
            # Cancellation or a yield to a single image was committed by start_item.
            return
        try:
            execute_item(jobs, session, claimed, selected, attempt_id)
        except sqlite3.Error:
            raise
        except Exception as error:
            if not isinstance(error, AppError):
                logger.exception("Image attempt failed")
                error = AppError("IMAGE_PROCESSING_FAILED", "图片处理失败，请查看本机日志。", 500)
            uncertain = error.code in {
                "OUTPUT_COMMIT_UNRECORDED",
                "OUTPUT_CHANGED",
                "WORKER_INTERRUPTED",
            }
            jobs.fail_item(selected["item_id"], attempt_id, error, interrupted=uncertain)
            if stop.is_set() or not parent_alive():
                jobs.recover()
                return
            if (
                uncertain
                or jobs.get_item(claimed["job_id"], selected["item_id"])["status"] == "interrupted"
            ):
                jobs.recover()
                return
            if error.code in SYSTEM_ERRORS:
                jobs.finish_run(claimed["job_id"], error)
                return
    if stop.is_set() or not parent_alive():
        jobs.recover()
    else:
        jobs.finish_run(claimed["job_id"])


def worker_main(settings, stop, wake, sender):
    from .jobs import JobService

    lease = None
    try:
        require_parent()
        lease = InstanceLock(settings.data_dir, "worker.lock")
        require_parent()
        store = Store(settings)
        local_ready = bool(
            settings.model_selection
            and settings.acknowledge_experimental
            and settings.model_dir
            and matches_spec(settings.model_dir, settings.model_selection)
        )
        if local_ready:
            CutoutSession(settings.model_dir, settings.model_selection)
            _, ort = _dependencies()
            if "CPUExecutionProvider" not in ort.get_available_providers():
                raise AppError("MODEL_RUNTIME_MISMATCH", "CPU 推理执行器不可用。", 503)
        sender.send({"ready": True, "model_ready": local_ready})
        engines = EngineSessions(store, settings)
        jobs = JobService(store)
        while not stop.is_set() and parent_alive():
            claimed = jobs.claim_run()
            if claimed is None:
                wake.wait(0.5)
                wake.clear()
                continue
            run_claimed(jobs, engines, claimed, stop)
    except Exception as error:
        logger.exception("Inference worker stopped")
        try:
            sender.send(
                {
                    "ready": False,
                    "code": error.code if isinstance(error, AppError) else "WORKER_UNAVAILABLE",
                }
            )
        except (BrokenPipeError, OSError):
            pass
    finally:
        if lease is not None:
            lease.close()
        sender.close()


class WorkerRuntime:
    def __init__(self, store):
        from .jobs import JobService

        self.store = store
        self.process = None
        self._thread = None
        self._lock = threading.Lock()
        self._closing = False
        self._model_check: tuple[object, float] | None = None
        self._local_reason: str | None = "MODEL_NOT_READY"
        self.credentials = CloudCredentials(store)
        self._status = capabilities(store.settings)["runtime"]
        self.jobs = JobService(store, self.snapshot)
        lease = InstanceLock(store.root, "worker.lock")
        try:
            self.jobs.recover()
        finally:
            lease.close()
        self._changing = threading.RLock()
        self._start_model()

    def change_model(self, selection: str | None, directory: Path | None):
        with self._changing:
            self.close()
            self.process = self._thread = self._model_check = None
            self._closing = False
            self.store.settings = replace(
                self.store.settings,
                model_selection=selection,
                model_dir=directory,
                acknowledge_experimental=selection is not None,
            )
            self._status = capabilities(self.store.settings)["runtime"]
            self._start_model()

    def ensure_worker(self):
        """Start the worker after the first cloud key is saved when no local model is active."""
        with self._changing:
            if self.process is not None and self.process.is_alive():
                return
            if self.process is not None:
                self.close()
                self.process = self._thread = self._model_check = None
            self._closing = False
            self._start_model()

    def _start_model(self):
        settings = self.store.settings
        self._status["pipeline_version"] = PIPELINE_VERSION
        local_ready = False
        local_reason = "MODEL_NOT_READY"
        if settings.model_selection is not None:
            if not settings.acknowledge_experimental or settings.model_dir is None:
                local_reason = "MODEL_ACKNOWLEDGEMENT_REQUIRED"
                self._status["blocking_reasons"] = [local_reason]
            else:
                try:
                    spec = model_spec(settings.model_selection)
                    verified_model_bytes(settings.model_dir, settings.model_selection)
                    self._model_check = (self._model_identity(), time.monotonic())
                    local_ready = True
                    local_reason = None
                    self._status.update(
                        model_id=spec["model_id"],
                        model_digest=spec["sha256"],
                        experimental_only=True,
                        blocking_reasons=["WORKER_NOT_READY"],
                    )
                except AppError as error:
                    local_reason = error.code
                    self._status["blocking_reasons"] = [error.code, "WORKER_NOT_READY"]
        self._local_reason = local_reason
        if not local_ready and not self.credentials.configured_ids():
            return
        context = multiprocessing.get_context("spawn")
        self.stop = context.Event()
        self.wake = context.Event()
        receiver, sender = context.Pipe(duplex=False)
        self.process = context.Process(
            target=worker_main,
            args=(settings, self.stop, self.wake, sender),
            name="backdropcraft-inference",
        )
        try:
            self.process.start()
        except (OSError, RuntimeError) as error:
            receiver.close()
            self.process = None
            self._status["blocking_reasons"] = ["WORKER_UNAVAILABLE"]
            raise AppError("WORKER_UNAVAILABLE", "处理服务无法启动，请重试。", 503) from error
        finally:
            sender.close()
        self._thread = threading.Thread(
            target=self._watch, args=(receiver,), daemon=True, name="worker-monitor"
        )
        self._thread.start()

    def _watch(self, receiver):
        try:
            while True:
                message = receiver.recv()
                with self._lock:
                    ready = message["ready"]
                    self._status.update(
                        model_ready=bool(message.get("model_ready", ready)) if ready else False,
                        worker_ready=ready,
                        blocking_reasons=[] if ready else [message["code"]],
                    )
        except (EOFError, OSError):
            self.process.join()
            with self._lock:
                self._status.update(worker_ready=False, blocking_reasons=["WORKER_UNAVAILABLE"])
            if not self._closing:
                try:
                    self.jobs.recover()
                except Exception:
                    logger.exception("Unable to persist worker interruption")
        finally:
            receiver.close()

    def snapshot(self):
        with self._changing:
            return self._snapshot()

    def _snapshot(self):
        with self._lock:
            result = deepcopy(self._status)
        if self.process is not None and not self.process.is_alive():
            result.update(worker_ready=False, blocking_reasons=["WORKER_UNAVAILABLE"])
        if result["model_ready"]:
            try:
                self._reverify_model()
            except AppError as error:
                result.update(model_ready=False, blocking_reasons=[error.code])
        local_ready = bool(
            result["model_ready"] and result["worker_ready"] and not result["blocking_reasons"]
        )
        if local_ready:
            local_reason = None
        elif result["blocking_reasons"]:
            local_reason = result["blocking_reasons"][0]
        else:
            local_reason = self._local_reason or "MODEL_NOT_READY"
        engines = [
            {
                "id": "local",
                "label": "本机模型",
                "ready": local_ready,
                "model_id": result.get("model_id"),
                "model_digest": result.get("model_digest"),
                "reason": local_reason,
            }
        ]
        configured = self.credentials.configured_ids()
        for provider in CLOUD_PROVIDERS:
            spec = cloud_spec(provider)
            has_key = provider in configured
            engines.append(
                {
                    "id": provider,
                    "label": spec["label"],
                    "ready": has_key,
                    "model_id": spec["model_id"],
                    "model_digest": spec["digest"],
                    "reason": None if has_key else "API_KEY_MISSING",
                }
            )
        result["engines"] = engines
        selected = active_engine(self.store)
        if selected != "local" and selected not in configured:
            selected = "local"
        result["active_engine"] = selected
        return result

    def _model_identity(self):
        settings = self.store.settings
        target = Path(settings.model_dir) / model_spec(settings.model_selection)["filename"]
        try:
            info = target.lstat()
        except OSError:
            return None
        return (
            info.st_dev,
            info.st_ino,
            info.st_size,
            info.st_mtime_ns,
            stat.S_ISREG(info.st_mode),
            getattr(info, "st_file_attributes", 0),
        )

    def _reverify_model(self) -> None:
        """Status polling must not re-hash a 168 MiB weight every second.

        The file identity short-circuits repeat hashing; any change forces a full
        SHA-256 check, and the bounded TTL still catches same-size in-place swaps.
        Every inference re-verifies the bytes before the model is used.
        """
        settings = self.store.settings
        identity = self._model_identity()
        checked = self._model_check
        now = time.monotonic()
        if (
            identity is not None
            and checked is not None
            and identity == checked[0]
            and now - checked[1] < MODEL_REVERIFY_SECONDS
        ):
            return
        verified_model_bytes(settings.model_dir, settings.model_selection)
        self._model_check = (self._model_identity(), now)

    def notify(self):
        if self.process is not None:
            self.wake.set()

    def close(self):
        self._closing = True
        if self.process is not None:
            self.stop.set()
            self.wake.set()
            self.process.join()
            self._thread.join()
