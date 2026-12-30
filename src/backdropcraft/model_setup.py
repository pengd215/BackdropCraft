"""Local model selection and explicit, cancellable installs for the workbench."""

import logging
import sys
import threading
import time
from pathlib import Path

from . import desktop, engines, models, startup
from .errors import AppError
from .paths import checked_local_path

logger = logging.getLogger(__name__)
BUSY = {"browsing", "downloading", "cancelling", "verifying", "starting"}


class ModelSetup:
    def __init__(self, runtime):
        self.runtime = runtime
        self.settings = runtime.store.settings
        self.destination = self.settings.data_dir / "models"
        self._lock = threading.Lock()
        self._job_gate = threading.Lock()
        self._stop = threading.Event()
        self._thread = None
        self._requests = {}
        self._download_started = 0.0
        self._state = {"prompt": self.settings.show_model_setup, "phase": "idle"}

    def snapshot(self):
        with self._lock:
            result = dict(self._state)
            if result["phase"] == "downloading":
                elapsed = time.monotonic() - self._download_started
                if elapsed >= 1 and result["received"] > 0:
                    result["bytes_per_second"] = round(result["received"] / elapsed)
            return result

    def busy(self) -> bool:
        with self._lock:
            return self._state.get("phase") in BUSY

    def catalog(self, directory: str | None = None):
        roots = [self.runtime.store.settings.model_dir, self.settings.model_dir, self.destination]
        if not getattr(sys, "frozen", False):
            roots.append(Path(__file__).resolve().parents[2] / "models")
        if directory:
            roots = [checked_local_path(directory)]
        found = {}
        for root in dict.fromkeys(roots):
            if root is None:
                continue
            for name in models.MODEL_SELECTIONS:
                if name not in found and models.matches_spec(root, name):
                    found[name] = str(root)
        if directory and not found:
            names = "、".join(
                models.model_spec(name)["filename"] for name in models.MODEL_SELECTIONS
            )
            raise AppError("MODEL_NOT_FOUND", f"这个文件夹里没有校验通过的模型文件（{names}）。")
        return {
            "installed": found,
            "destination": str(self.destination),
            "can_browse": sys.platform == "win32",
        }

    def job_command(self, command, *args):
        # A submission that passed its snapshot check must commit before a model swap.
        if not self._job_gate.acquire(blocking=False):
            raise AppError("MODEL_BUSY", "模型正在切换，请稍后再试。", 409)
        try:
            return command(*args)
        finally:
            self._job_gate.release()

    def submit(self, key, choice):
        with self._lock:
            if key in self._requests:
                if self._requests[key] != choice:
                    raise AppError("IDEMPOTENCY_CONFLICT", "请求编号已用于其他模型设置。", 409)
                if self._state.get("operation") != key:
                    raise AppError(
                        "MODEL_OPERATION_CHANGED", "已有更新的设置，请检查当前模型。", 409
                    )
                return
            if self._state["phase"] in BUSY:
                raise AppError("MODEL_BUSY", "另一项模型设置正在进行。", 409)
            if choice is None or isinstance(choice, str):
                self._requests[key] = choice
                self._state = {
                    "prompt": self._state["prompt"],
                    "operation": key,
                    "phase": "browsing",
                    "purpose": choice or "models",
                }
                self._thread = threading.Thread(
                    target=self._browse, args=(choice,), name="folder-picker", daemon=True
                )
                self._thread.start()
                return
            name = choice.selection
            if name and not choice.acknowledge_experimental:
                raise AppError("MODEL_ACKNOWLEDGEMENT_REQUIRED", "请先确认模型的来源与质量限制。")
            if choice.download:
                if not name or choice.directory:
                    raise AppError("INVALID_REQUEST", "只能安装到默认模型目录。")
                directory = self.destination
            elif name:
                if not choice.directory:
                    raise AppError("INVALID_REQUEST", "请选择已校验的模型目录。")
                directory = checked_local_path(choice.directory)
            else:
                if choice.directory or choice.acknowledge_experimental:
                    raise AppError("INVALID_REQUEST", "仅查看历史时不需要模型。")
                directory = None
            self._requests[key] = choice
            self._download_started = time.monotonic()
            self._state = {
                "prompt": self._state["prompt"],
                "operation": key,
                "selection": name,
                "phase": "downloading" if choice.download else "verifying",
                "received": 0,
                "total": models.model_spec(name)["bytes"] if name else 0,
            }
            self._thread = threading.Thread(
                target=self._run, args=(choice, directory), name="model-setup", daemon=True
            )
            self._thread.start()

    def _browse(self, purpose):
        try:
            if sys.platform != "win32":
                raise AppError("PICKER_UNAVAILABLE", "请粘贴完整路径。")
            if purpose is None:
                path = desktop.browse_models()
            else:
                title = "选择原图文件夹" if purpose == "input" else "选择成品保存文件夹"
                path = desktop.choose_directory(title)
            with self._lock:
                self._state.update(phase="browsed", directory=path or "")
        except Exception:
            logger.exception("Native directory picker unavailable")
            with self._lock:
                self._state.update(phase="failed", message="无法打开文件夹窗口，请粘贴完整路径。")

    def cancel(self, operation):
        with self._lock:
            if self._state.get("operation") != operation:
                raise AppError("MODEL_OPERATION_CHANGED", "模型操作已改变，请刷新状态。", 409)
            if self._state["phase"] == "downloading":
                self._state["phase"] = "cancelling"
            elif self._state["phase"] not in {"cancelling", "cancelled"}:
                raise AppError("MODEL_BUSY", "下载已经结束，正在更新模型状态。", 409)

    def _progress(self, received=None):
        with self._lock:
            if self._state["phase"] == "cancelling" or self._stop.is_set():
                raise AppError("MODEL_CANCELLED", "已取消下载。")
            if received is None:
                self._state["phase"] = "verifying"
            else:
                self._state["received"] = received

    def _check_queue(self, name):
        queue = self.runtime.jobs.queue()
        if queue["active_job_id"] or queue["queued_count"]:
            if (
                not queue["active_job_id"]
                and queue["dispatch_state"] == "recovery_required"
                and name
                and self.runtime.jobs.queued_for_model(models.model_spec(name))
            ):
                return
            raise AppError(
                "MODEL_QUEUE_BUSY", "请等任务完成后再切换。待恢复的队列只能启用原模型。", 409
            )

    def _run(self, choice, directory):
        name = choice.selection
        try:
            self._check_queue(name)
            if choice.download:
                models.install_model(
                    directory,
                    name,
                    acknowledge_experimental=choice.acknowledge_experimental,
                    progress=self._progress,
                    before_publish=self._progress,
                )
            self._progress()
            if name and not models.matches_spec(directory, name):
                raise AppError(
                    "MODEL_INTEGRITY_FAILED", "模型文件已改变，请重新检测或选择其他目录。"
                )
            with self._job_gate:
                self._check_queue(name)
                if self._stop.is_set():
                    return
                with self._lock:
                    self._state["phase"] = "starting"
                previous = self.runtime.store.settings
                try:
                    self.runtime.change_model(name, directory)
                    if name:
                        deadline = time.monotonic() + 240
                        while not self._stop.is_set():
                            status = self.runtime.snapshot()
                            if status["worker_ready"] and status["model_ready"]:
                                break
                            if (
                                time.monotonic() >= deadline
                                or not status["model_id"]
                                or "WORKER_NOT_READY" not in status["blocking_reasons"]
                            ):
                                raise AppError(
                                    "MODEL_START_FAILED", "模型启动失败，请检查推理依赖后重试。"
                                )
                            self._stop.wait(0.2)
                    if self._stop.is_set():
                        return
                    startup.save(self.settings.data_dir, name, directory)
                    if name:
                        engines.save_active_engine(self.runtime.store, "local")
                except Exception:
                    self.runtime.change_model(previous.model_selection, previous.model_dir)
                    raise
            with self._lock:
                self._state.update(phase="done", prompt=False)
        except AppError as error:
            with self._lock:
                cancelled = error.code == "MODEL_CANCELLED" or self._state["phase"] == "cancelling"
                self._state.update(
                    phase="cancelled" if cancelled else "failed",
                    message="已取消下载。" if cancelled else error.message,
                )
        except Exception:
            logger.exception("Model setup failed")
            with self._lock:
                self._state.update(
                    phase="failed", message="设置失败，请检查模型目录与写入权限后重试。"
                )

    def close(self):
        self._stop.set()
        if self._thread and self.snapshot()["phase"] != "browsing":
            self._thread.join()
