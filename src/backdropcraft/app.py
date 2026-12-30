import asyncio
import logging
import re
import sys
import uuid
from contextlib import AsyncExitStack, asynccontextmanager
from pathlib import Path
from typing import Annotated, Literal

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from pydantic import BaseModel, ConfigDict, Field, field_validator
from starlette.background import BackgroundTask
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import UploadFile
from starlette.exceptions import HTTPException
from starlette.responses import FileResponse, JSONResponse, PlainTextResponse, Response

from . import cloud, engines
from .capabilities import capabilities
from .config import Settings
from .credentials import CloudCredentials
from .desktop import desktop_directory
from .errors import AppError
from .media import registered_media
from .model_setup import ModelSetup
from .paths import checked_local_path
from .plan_models import GlobalMaterials, PlanRequest, ScanRequest
from .preparation import PreparationService
from .preview import PreviewService
from .security import COOKIE_NAME, Sessions
from .storage import Store, read_import
from .update_install import UpdateInstaller
from .updates import TAG, Updates
from .worker import InstanceLock, WorkerRuntime

logger = logging.getLogger(__name__)
API = "/api/v1"


def error_response(error: AppError, request_id: str) -> JSONResponse:
    headers = {"X-Request-ID": request_id, "Cache-Control": "no-store"}
    if error.status == 429:
        headers["Retry-After"] = "1"
    return JSONResponse(error.payload(request_id), status_code=error.status, headers=headers)


class LocalBoundary:
    def __init__(self, app, settings: Settings, sessions: Sessions):
        self.app = app
        self.settings = settings
        self.sessions = sessions
        self.preparing = asyncio.Semaphore(1)

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        request_id = f"req_{uuid.uuid4().hex}"
        state = scope.setdefault("state", {})
        state["request_id"] = request_id
        request = Request(scope, receive)
        acquired = False
        try:
            if request.headers.getlist("host") != [self.settings.host]:
                raise AppError("HOST_FORBIDDEN", "请求的本机地址不被允许。", 403)
            origins = request.headers.getlist("origin")
            writing = request.method not in {"GET", "HEAD", "OPTIONS"}
            if origins and origins != [self.settings.origin] or writing and not origins:
                raise AppError("ORIGIN_FORBIDDEN", "只能从本机应用页面发起此请求。", 403)
            if request.headers.get("sec-fetch-site") == "cross-site":
                raise AppError("ORIGIN_FORBIDDEN", "不接受跨站请求。", 403)
            exchange = request.url.path == f"{API}/session/exchange" and request.method == "POST"
            public = (
                request.url.path == f"{API}/health"
                and request.method == "GET"
                or not request.url.path.startswith("/api/")
                and request.method in {"GET", "HEAD"}
            )
            if not public and not exchange:
                session = self.sessions.require(request.cookies.get(COOKIE_NAME))
                state["session"] = session
                if writing:
                    self.sessions.require_csrf(session, request.headers.get("x-csrf-token"))
                    keys = request.headers.getlist("idempotency-key")
                    try:
                        if len(keys) != 1:
                            raise ValueError
                        state["idempotency_key"] = str(uuid.UUID(keys[0]))
                    except ValueError as error:
                        raise AppError(
                            "INVALID_IDEMPOTENCY_KEY", "请求需要一个 UUID 幂等编号。", 422
                        ) from error
            if writing:
                if self.preparing.locked():
                    raise AppError(
                        "PREPARATION_BUSY", "正在接收另一项操作，请稍后重试。", 429, retryable=True
                    )
                await self.preparing.acquire()
                acquired = True
                limit = 4096 if exchange else self.settings.upload_bytes + 65_536
                lengths = request.headers.getlist("content-length")
                if lengths:
                    try:
                        if len(lengths) != 1 or int(lengths[0]) < 0:
                            raise ValueError
                        length = int(lengths[0])
                    except ValueError as error:
                        raise AppError("INVALID_REQUEST", "请求长度无效。", 400) from error
                    if length > limit:
                        raise AppError("UPLOAD_TOO_LARGE", "请求超过大小限制。", 413)
                body = bytearray()
                async for chunk in request.stream():
                    if len(body) + len(chunk) > limit:
                        raise AppError("UPLOAD_TOO_LARGE", "请求超过大小限制。", 413)
                    body.extend(chunk)
                consumed = False

                async def body_receive():
                    nonlocal consumed
                    if not consumed:
                        consumed = True
                        return {"type": "http.request", "body": bytes(body), "more_body": False}
                    return await receive()

                incoming = body_receive
            else:
                incoming = receive

            async def outgoing(message):
                if message["type"] == "http.response.start":
                    headers = [
                        (key, value)
                        for key, value in message["headers"]
                        if key.lower() not in {b"x-request-id", b"cache-control"}
                    ]
                    headers.extend(
                        [
                            (b"x-request-id", request_id.encode()),
                            (
                                b"cache-control",
                                b"private, no-cache"
                                if request.url.path.startswith(f"{API}/media/")
                                and message["status"] in {200, 304}
                                else b"no-store",
                            ),
                            (b"x-content-type-options", b"nosniff"),
                            (b"referrer-policy", b"no-referrer"),
                            (
                                b"content-security-policy",
                                b"default-src 'none'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' blob: data:; connect-src 'self'; font-src 'self'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'",
                            ),
                        ]
                    )
                    message = {**message, "headers": headers}
                await send(message)

            await self.app(scope, incoming, outgoing)
        except AppError as error:
            await error_response(error, request_id)(scope, receive, send)
        finally:
            if acquired:
                self.preparing.release()


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class Exchange(StrictModel):
    bootstrap_token: Annotated[str, Field(min_length=1, max_length=256)]


class UpdatePreferences(StrictModel):
    automatic: bool
    skipped: Annotated[str, Field(pattern=TAG)] | None


class UpdateTagRequest(StrictModel):
    tag: Annotated[str, Field(pattern=TAG)]


class Preferences(StrictModel):
    language: Literal["zh-CN", "en"]
    single_priority: bool


class ModelChoice(StrictModel):
    selection: Literal["u2net", "birefnet-lite", "u2netp"] | None
    directory: Annotated[str, Field(min_length=1, max_length=4096)] | None = None
    acknowledge_experimental: bool = False
    download: bool = False


class CloudKeyChoice(StrictModel):
    provider: Literal["tencent", "volcengine", "fal", "photoroom"]
    api_key: Annotated[str, Field(max_length=512)] | None = None
    fields: dict[str, Annotated[str, Field(max_length=512)]] | None = None


class CloudClearChoice(StrictModel):
    provider: Literal["tencent", "volcengine", "fal", "photoroom"]


class ActiveModelChoice(StrictModel):
    engine: Literal["local", "tencent", "volcengine", "fal", "photoroom"]


class MaterialPreset(StrictModel):
    name: Annotated[str, Field(min_length=1, max_length=40)]
    globals: GlobalMaterials
    ratio: Literal["original", "1:1", "4:3"]

    @field_validator("name")
    @classmethod
    def clean_name(cls, value):
        if not value.strip():
            raise ValueError("请填写方案名称。")
        return value.strip()


class AssetImport(StrictModel):
    role: Literal["background", "logo", "watermark"]
    path: Annotated[str, Field(min_length=1, max_length=4096)]


class JobRequest(StrictModel):
    existing_action: Literal["skip", "replace"] | None = None
    plan_id: Annotated[str, Field(min_length=1, max_length=128)]
    expected_plan_revision: Annotated[int, Field(ge=1)]
    acknowledge_warning_ids: Annotated[list[str], Field(max_length=10000)]


class CancelRequest(StrictModel):
    expected_revision: Annotated[int, Field(ge=1)]


class FailedSelection(StrictModel):
    kind: Literal["failed"]


class UnfinishedSelection(StrictModel):
    kind: Literal["unfinished"]


class ItemsSelection(StrictModel):
    kind: Literal["items"]
    item_ids: Annotated[
        list[Annotated[str, Field(min_length=1, max_length=128)]],
        Field(min_length=1, max_length=2000),
    ]

    @field_validator("item_ids")
    @classmethod
    def unique_items(cls, value):
        if len(value) != len(set(value)):
            raise ValueError("图片编号不能重复。")
        return value


class RetryRequest(CancelRequest):
    selection: Annotated[
        FailedSelection | ItemsSelection | UnfinishedSelection, Field(discriminator="kind")
    ]


class RecoveryRequest(StrictModel):
    expected_revision: Annotated[int, Field(ge=1)]
    recovery_generation: Annotated[str, Field(min_length=1, max_length=128)]


def create_app(settings: Settings) -> FastAPI:
    sessions = Sessions(settings.session_seconds, settings.bootstrap_seconds)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        async with AsyncExitStack() as stack:
            lease = await run_in_threadpool(InstanceLock, settings.data_dir)
            stack.push_async_callback(run_in_threadpool, lease.close)
            app.state.store = await run_in_threadpool(Store, settings)
            app.state.credentials = CloudCredentials(app.state.store)
            app.state.updates = Updates(app.state.store)
            app.state.preview = await run_in_threadpool(PreviewService, app.state.store)
            stack.push_async_callback(run_in_threadpool, app.state.preview.release)
            app.state.runtime = await run_in_threadpool(WorkerRuntime, app.state.store)
            stack.push_async_callback(run_in_threadpool, app.state.runtime.close)
            app.state.jobs = app.state.runtime.jobs
            app.state.models = ModelSetup(app.state.runtime)
            stack.push_async_callback(run_in_threadpool, app.state.models.close)
            app.state.preparation = await run_in_threadpool(
                PreparationService, app.state.store, app.state.runtime.snapshot
            )
            stack.push_async_callback(run_in_threadpool, app.state.preparation.close)
            app.state.update_installer = UpdateInstaller(app.state.store, app.state.updates)
            stack.push_async_callback(run_in_threadpool, app.state.update_installer.close)
            yield

    app = FastAPI(
        title="BackdropCraft", docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan
    )
    app.state.sessions = sessions
    app.state.request_exit = None
    app.add_middleware(LocalBoundary, settings=settings, sessions=sessions)

    @app.exception_handler(AppError)
    async def business_error(request: Request, error: AppError):
        return error_response(error, request.state.request_id)

    @app.exception_handler(RequestValidationError)
    async def invalid_request(request: Request, error: RequestValidationError):
        details = [
            {"field": "/" + "/".join(str(part) for part in item["loc"]), "reason": item["type"]}
            for item in error.errors()
        ]
        malformed = any(item["type"] == "json_invalid" for item in error.errors())
        return error_response(
            AppError(
                "INVALID_REQUEST",
                "请求字段或格式无效。",
                400 if malformed else 422,
                details=details,
            ),
            request.state.request_id,
        )

    @app.exception_handler(HTTPException)
    async def http_error(request: Request, error: HTTPException):
        code = "NOT_FOUND" if error.status_code == 404 else "INVALID_REQUEST"
        message = "接口或资源不存在。" if error.status_code == 404 else "请求格式或方法无效。"
        return error_response(AppError(code, message, error.status_code), request.state.request_id)

    @app.exception_handler(Exception)
    async def internal_error(request: Request, error: Exception):
        logger.error("Unexpected request failure %s", request.state.request_id, exc_info=error)
        return error_response(
            AppError("INTERNAL_ERROR", "本机服务处理失败，请查看本地日志。", 500),
            request.state.request_id,
        )

    @app.get(f"{API}/health")
    async def health():
        return {"status": "ok", "api_version": "v1"}

    @app.post(f"{API}/session/exchange")
    async def exchange(payload: Exchange):
        cookie, session = sessions.exchange(payload.bootstrap_token)
        response = JSONResponse(session.response())
        response.set_cookie(
            COOKIE_NAME,
            cookie,
            httponly=True,
            samesite="strict",
            path="/",
            max_age=settings.session_seconds,
        )
        return response

    @app.get(f"{API}/session")
    async def get_session(request: Request):
        return request.state.session.response()

    @app.get(f"{API}/capabilities")
    def get_capabilities():
        return {
            **capabilities(settings, app.state.runtime.snapshot()),
            "model_setup": app.state.models.snapshot(),
            "folder_picker": sys.platform == "win32",
            "desktop_directory": desktop_directory(),
        }

    @app.get(f"{API}/models")
    def list_models(directory: str | None = None):
        return app.state.models.catalog(directory)

    @app.post(f"{API}/models/browse", status_code=202)
    def browse_models(request: Request):
        key = request.state.idempotency_key
        app.state.models.submit(key, None)
        return {"operation": key}

    @app.post(f"{API}/models/choice", status_code=202)
    def choose_model(payload: ModelChoice, request: Request):
        key = request.state.idempotency_key
        app.state.models.submit(key, payload)
        return {"operation": key}

    @app.post(f"{API}/models/{{operation}}/cancel")
    def cancel_download(operation: str):
        app.state.models.cancel(operation)
        return {"operation": operation}

    @app.post(f"{API}/models/active")
    def set_active_model(payload: ActiveModelChoice):
        if payload.engine != "local" and not app.state.credentials.is_configured(payload.engine):
            raise AppError(
                "API_KEY_MISSING", "请先填写并测试连接该外部 API 的密钥，再启用外部模型。", 422
            )
        if payload.engine == "local":
            runtime = app.state.runtime.snapshot()
            local = next(
                (
                    item
                    for item in runtime.get("engines", [])
                    if isinstance(item, dict) and item.get("id") == "local"
                ),
                None,
            )
            if local is None or not local.get("ready"):
                raise AppError("MODEL_NOT_READY", "请先启用本机模型，再切换回本机。", 409)
        engines.save_active_engine(app.state.store, payload.engine)
        app.state.preview.release()
        app.state.runtime.ensure_worker()
        return {"engine": payload.engine, "active_engine": payload.engine}

    def operation_scope(request: Request) -> str:
        return f"{request.method}:{request.url.path}:{request.state.idempotency_key}"

    @app.get(f"{API}/cloud-credentials")
    def cloud_credentials():
        data = app.state.credentials.snapshot()
        data["providers"] = [
            {**cloud.cloud_provider_status(item["id"]), **item} for item in data["providers"]
        ]
        data["active_engine"] = engines.active_engine(app.state.store)
        return data

    @app.post(f"{API}/cloud-credentials/test")
    def test_cloud_credentials(payload: CloudKeyChoice, request: Request):
        value = payload.fields if payload.fields is not None else payload.api_key
        status, data, replayed = app.state.credentials.test_and_save(
            payload.provider,
            value,
            operation_scope(request),
            cloud.test_connection,
        )
        if not replayed:
            app.state.preview.release()
            app.state.runtime.ensure_worker()
        return JSONResponse(
            data,
            status_code=status,
            headers={"Idempotency-Replayed": "true"} if replayed else {},
        )

    @app.post(f"{API}/cloud-credentials/clear")
    def clear_cloud_credentials(payload: CloudClearChoice, request: Request):
        queue = app.state.jobs.queue()
        if queue.get("active_job_id") or queue.get("queued_count"):
            raise AppError("QUEUE_BUSY", "请等任务完成后再清除密钥。", 409)
        status, data, replayed = app.state.credentials.clear_scoped(
            payload.provider, operation_scope(request)
        )
        if not replayed:
            if engines.active_engine(app.state.store) == payload.provider:
                engines.save_active_engine(app.state.store, "local")
            app.state.preview.release()
            app.state.runtime.ensure_worker()
        return JSONResponse(
            data,
            status_code=status,
            headers={"Idempotency-Replayed": "true"} if replayed else {},
        )

    @app.get(f"{API}/updates")
    def updates():
        return app.state.updates.snapshot()

    @app.get(f"{API}/updates/check")
    def check_updates(automatic: bool = False):
        return app.state.updates.check(automatic)

    @app.post(f"{API}/updates/preferences")
    def save_update_preferences(payload: UpdatePreferences, request: Request):
        status, data, replayed = app.state.updates.save(
            payload.model_dump(), operation_scope(request)
        )
        return JSONResponse(
            data,
            status_code=status,
            headers={"Idempotency-Replayed": "true"} if replayed else {},
        )

    @app.get(f"{API}/updates/download")
    def get_update_download():
        return app.state.update_installer.snapshot()

    @app.post(f"{API}/updates/download", status_code=202)
    def start_update_download(payload: UpdateTagRequest):
        return app.state.update_installer.start(payload.tag)

    @app.post(f"{API}/updates/download/cancel")
    def cancel_update_download():
        return app.state.update_installer.cancel()

    @app.post(f"{API}/updates/install")
    def install_update(payload: UpdateTagRequest):
        queue = app.state.jobs.queue()
        if queue.get("active_job_id") or queue.get("queued_count"):
            raise AppError("UPDATE_QUEUE_BUSY", "还有任务正在处理或排队，请等任务完成后重试。", 409)
        if app.state.preparation.active() or app.state.models.busy():
            raise AppError(
                "UPDATE_SETUP_BUSY", "模型设置或目录检查尚未完成，请稍后再退出安装。", 409
            )
        if not callable(app.state.request_exit):
            raise AppError(
                "UPDATE_INSTALL_UNAVAILABLE",
                "当前运行方式不支持自动退出安装，请使用浏览器下载安装包。",
                409,
            )
        app.state.update_installer.prepare_install(payload.tag)
        return JSONResponse(
            app.state.update_installer.snapshot(),
            background=BackgroundTask(app.state.request_exit),
        )

    @app.get(f"{API}/preferences")
    def get_preferences():
        return app.state.jobs.preferences()

    @app.post(f"{API}/preferences")
    def save_preferences(payload: Preferences, request: Request):
        status, data, replayed = app.state.jobs.save_preferences(
            payload.model_dump(), operation_scope(request)
        )
        return JSONResponse(
            data,
            status_code=status,
            headers={"Idempotency-Replayed": "true"} if replayed else {},
        )

    @app.post(f"{API}/folders/{{purpose}}/browse", status_code=202)
    def browse_folder(purpose: Literal["input", "output"], request: Request):
        key = request.state.idempotency_key
        app.state.models.submit(key, purpose)
        return {"operation": key}

    @app.get(f"{API}/presets")
    def list_presets():
        return app.state.store.presets()

    @app.post(f"{API}/presets")
    def save_preset(payload: MaterialPreset, request: Request):
        return app.state.store.presets(operation_scope(request), payload.model_dump())

    @app.post(f"{API}/presets/{{preset_id}}/remove")
    def remove_preset(preset_id: str, request: Request):
        return app.state.store.presets(operation_scope(request), remove=preset_id)

    async def accept_file(request: Request, is_asset: bool):
        if (
            request.headers.get("content-type", "").split(";", 1)[0].strip()
            != "multipart/form-data"
        ):
            raise AppError("INVALID_REQUEST", "请使用 multipart/form-data 提交一个图片文件。", 400)
        async with request.form(max_files=1, max_fields=1, max_part_size=4096) as form:
            fields = form.multi_items()
            expected = {"file", "role"} if is_asset else {"file"}
            if len(fields) != len(expected) or {key for key, _ in fields} != expected:
                raise AppError(
                    "INVALID_REQUEST", "只允许一个 file 字段，素材另需一个 role 字段。", 422
                )
            upload = form["file"]
            role = form.get("role")
            if not isinstance(upload, UploadFile):
                raise AppError("INVALID_REQUEST", "file 必须是图片文件。", 422)
            if is_asset and role not in {"background", "logo", "watermark"}:
                raise AppError("INVALID_REQUEST", "素材角色无效。", 422)
            data = await upload.read(settings.upload_bytes + 1)
            if len(data) > settings.upload_bytes:
                raise AppError("UPLOAD_TOO_LARGE", "图片超过大小限制。", 413)
            result = await run_in_threadpool(
                request.app.state.store.save_input,
                data,
                upload.filename,
                role,
                operation_scope(request),
            )
        status, metadata, replayed = result
        return JSONResponse(
            metadata,
            status_code=status,
            headers={"Idempotency-Replayed": "true"} if replayed else {},
        )

    @app.post(f"{API}/uploads")
    async def upload(request: Request):
        return await accept_file(request, False)

    @app.post(f"{API}/assets")
    async def asset(request: Request):
        return await accept_file(request, True)

    @app.post(f"{API}/assets/import")
    async def import_asset(payload: AssetImport, request: Request):
        store = request.app.state.store
        scope = operation_scope(request)
        values = payload.model_dump()
        result = await run_in_threadpool(store.lookup_import, scope, values)
        if result is None:
            data, name, identity = await run_in_threadpool(
                read_import, payload.path, settings.upload_bytes, with_identity=True
            )
            result = await run_in_threadpool(
                store.save_input, data, name, payload.role, scope, values, identity
            )
        status, metadata, replayed = result
        return JSONResponse(
            metadata,
            status_code=status,
            headers={"Idempotency-Replayed": "true"} if replayed else {},
        )

    @app.get(f"{API}/assets/{{asset_id}}")
    def get_asset(asset_id: str, request: Request):
        return request.app.state.store.get_asset(asset_id)

    @app.get(f"{API}/media/{{media_id}}")
    def get_media(media_id: str, request: Request):
        query = request.query_params
        if set(query) - {"download"} or len(query.multi_items()) != len(query):
            raise AppError("INVALID_REQUEST", "媒体查询包含重复或未知字段。", 422)
        if "download" in query and query["download"] not in {"true", "false"}:
            raise AppError("INVALID_REQUEST", "download 必须为 true 或 false。", 422)
        data, headers = registered_media(
            request.app.state.store, media_id, query.get("download") == "true"
        )
        if request.headers.get("if-none-match") == headers["ETag"]:
            return Response(status_code=304, headers=headers)
        return Response(data, media_type="image/png", headers=headers)

    async def accept_preparation(kind: str, payload: BaseModel, request: Request):
        status, metadata, replayed = await run_in_threadpool(
            request.app.state.preparation.submit,
            kind,
            payload.model_dump(),
            operation_scope(request),
            request.state.request_id,
        )
        headers = {"Location": f"{API}/{kind}s/{metadata[f'{kind}_id']}"}
        if replayed:
            headers["Idempotency-Replayed"] = "true"
        return JSONResponse(metadata, status_code=status, headers=headers)

    def page_query(request: Request, allowed: set[str]) -> dict:
        query = request.query_params
        duplicates = {key for key in query if len(query.getlist(key)) > 1}
        if set(query) - allowed - {"limit", "cursor"} or duplicates - (
            {"status"} if "status" in allowed else set()
        ):
            raise AppError("INVALID_REQUEST", "列表查询包含重复或未知字段。", 422)
        limit = query.get("limit", "50")
        if not re.fullmatch(r"[0-9]{1,3}", limit) or not 1 <= int(limit) <= 200:
            raise AppError("INVALID_REQUEST", "分页大小必须为 1 到 200。", 422)
        values = dict(query)
        if "status" in values:
            values["status"] = query.getlist("status")
        values["limit"] = int(limit)
        if "include_descendants" in values:
            if values["include_descendants"] not in {"true", "false"}:
                raise AppError("INVALID_REQUEST", "include_descendants 必须为 true 或 false。", 422)
            values["include_descendants"] = values["include_descendants"] == "true"
        if "severity" in values and values["severity"] not in {"blocking", "warning", "info"}:
            raise AppError("INVALID_REQUEST", "问题级别无效。", 422)
        return values

    @app.post(f"{API}/scans")
    async def create_scan(payload: ScanRequest, request: Request):
        return await accept_preparation("scan", payload, request)

    @app.get(f"{API}/scans/{{scan_id}}")
    def get_scan(scan_id: str, request: Request):
        return request.app.state.preparation.get(scan_id, "scan")

    @app.get(f"{API}/scans/{{scan_id}}/directories")
    def scan_directories(scan_id: str, request: Request):
        return request.app.state.preparation.list_records(
            scan_id, "scan", "directories", **page_query(request, {"parent_path"})
        )

    @app.get(f"{API}/scans/{{scan_id}}/items")
    def scan_items(scan_id: str, request: Request):
        return request.app.state.preparation.list_records(
            scan_id, "scan", "items", **page_query(request, {"directory", "include_descendants"})
        )

    @app.post(f"{API}/plans")
    async def create_plan(payload: PlanRequest, request: Request):
        return await accept_preparation("plan", payload, request)

    @app.get(f"{API}/plans/{{plan_id}}")
    def get_plan(plan_id: str, request: Request):
        return request.app.state.preparation.get(plan_id, "plan")

    @app.get(f"{API}/plans/{{plan_id}}/directories")
    def plan_directories(plan_id: str, request: Request):
        return request.app.state.preparation.list_records(
            plan_id, "plan", "directories", **page_query(request, {"parent_path"})
        )

    @app.get(f"{API}/plans/{{plan_id}}/brightness-preview")
    async def brightness_preview(plan_id: str, request: Request, brightness: int = 100):
        content = await run_in_threadpool(request.app.state.preview.render, plan_id, brightness)
        return Response(
            content=content, media_type="image/png", headers={"Cache-Control": "no-store"}
        )

    @app.get(f"{API}/plans/{{plan_id}}/issues")
    def plan_issues(plan_id: str, request: Request):
        return request.app.state.preparation.list_records(
            plan_id, "plan", "issues", **page_query(request, {"severity"})
        )

    @app.post(f"{API}/jobs")
    async def create_job(payload: JobRequest, request: Request):
        status, metadata, replayed = await run_in_threadpool(
            app.state.models.job_command,
            app.state.jobs.submit,
            payload.model_dump(),
            operation_scope(request),
            request.state.request_id,
        )
        app.state.preview.release()
        app.state.runtime.notify()
        headers = {"Location": f"{API}/jobs/{metadata['job_id']}"}
        if replayed:
            headers["Idempotency-Replayed"] = "true"
        return JSONResponse(metadata, status_code=status, headers=headers)

    @app.get(f"{API}/jobs")
    def list_jobs(request: Request):
        return app.state.jobs.list_jobs(
            **page_query(request, {"status", "type", "created_from", "created_before"})
        )

    @app.get(f"{API}/jobs/{{job_id}}")
    def get_job(job_id: str):
        return app.state.jobs.get(job_id)

    @app.get(f"{API}/jobs/{{job_id}}/items/{{item_id}}/repair")
    def repair_template(job_id: str, item_id: str, request: Request):
        return request.app.state.jobs.repair_template(job_id, item_id)

    @app.get(f"{API}/jobs/{{job_id}}/items")
    def job_items(job_id: str, request: Request):
        return app.state.jobs.list_items(
            job_id, **page_query(request, {"status", "directory", "include_descendants"})
        )

    @app.get(f"{API}/jobs/{{job_id}}/items/{{item_id}}")
    def get_item(job_id: str, item_id: str):
        return app.state.jobs.get_item(job_id, item_id)

    @app.get(f"{API}/jobs/{{job_id}}/directories")
    def job_directories(job_id: str, request: Request):
        return app.state.jobs.list_directories(job_id, **page_query(request, {"parent_path"}))

    @app.get(f"{API}/jobs/{{job_id}}/runs")
    def job_runs(job_id: str, request: Request):
        return app.state.jobs.list_runs(job_id, **page_query(request, set()))

    @app.get(f"{API}/jobs/{{job_id}}/items/{{item_id}}/attempts")
    def item_attempts(job_id: str, item_id: str, request: Request):
        return app.state.jobs.list_attempts(job_id, item_id, **page_query(request, set()))

    async def job_command(command, job_id, payload, request):
        status, metadata, replayed = await run_in_threadpool(
            app.state.models.job_command,
            command,
            job_id,
            payload.model_dump(),
            operation_scope(request),
        )
        app.state.runtime.notify()
        return JSONResponse(
            metadata,
            status_code=status,
            headers={"Idempotency-Replayed": "true"} if replayed else {},
        )

    @app.post(f"{API}/jobs/{{job_id}}/cancel")
    async def cancel_job(job_id: str, payload: CancelRequest, request: Request):
        return await job_command(app.state.jobs.cancel, job_id, payload, request)

    @app.post(f"{API}/jobs/{{job_id}}/retry")
    async def retry_job(job_id: str, payload: RetryRequest, request: Request):
        return await job_command(app.state.jobs.retry, job_id, payload, request)

    @app.get(f"{API}/queue")
    def get_queue():
        return app.state.jobs.queue()

    @app.post(f"{API}/queue/confirm-recovery")
    async def confirm_recovery(payload: RecoveryRequest, request: Request):
        status, metadata, replayed = await run_in_threadpool(
            app.state.models.job_command,
            app.state.jobs.confirm_recovery,
            payload.model_dump(),
            operation_scope(request),
        )
        app.state.runtime.notify()
        return JSONResponse(
            metadata,
            status_code=status,
            headers={"Idempotency-Replayed": "true"} if replayed else {},
        )

    @app.get(f"{API}/stats/daily")
    def daily_stats(request: Request):
        query = request.query_params
        if set(query) - {"date"} or len(query.multi_items()) != len(query):
            raise AppError("INVALID_REQUEST", "统计查询仅支持一个 date 字段。", 422)
        return app.state.jobs.stats_daily(query.get("date"))

    frontend = settings.frontend_dir or Path(__file__).resolve().parents[2] / "frontend" / "dist"

    @app.api_route("/assets/{asset_path:path}", methods=["GET", "HEAD"])
    def frontend_asset(asset_path: str):
        if not re.fullmatch(r"[A-Za-z0-9_-]+\.(?:js|css|woff2|png|svg|ico)", asset_path):
            raise AppError("NOT_FOUND", "页面资源不存在。", 404)
        try:
            path = checked_local_path(frontend / "assets" / asset_path)
        except AppError:
            raise AppError("NOT_FOUND", "页面资源不存在。", 404) from None
        if not path.is_file():
            raise AppError("NOT_FOUND", "页面资源不存在。", 404)
        return FileResponse(path)

    @app.api_route("/", methods=["GET", "HEAD"])
    @app.api_route("/workbench", methods=["GET", "HEAD"])
    @app.api_route("/dashboard", methods=["GET", "HEAD"])
    @app.api_route("/jobs", methods=["GET", "HEAD"])
    @app.api_route("/jobs/{job_id}", methods=["GET", "HEAD"])
    def frontend_page():
        try:
            path = checked_local_path(frontend / "index.html")
        except AppError:
            return PlainTextResponse(
                "前端尚未构建。请在 frontend 目录执行 npm ci 和 npm run build，再刷新本机启动链接。",
                status_code=503,
            )
        return FileResponse(path, media_type="text/html")

    return app
