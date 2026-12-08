# This must precede application/GUI imports: frozen spawn children re-enter this file.
import multiprocessing

if __name__ == "__main__":
    multiprocessing.freeze_support()

import argparse
import asyncio
import json
import os
import socket
import sys
import urllib.request
import webbrowser
from pathlib import Path

import uvicorn

from backdropcraft import startup
from backdropcraft.app import create_app
from backdropcraft.config import Settings
from backdropcraft.errors import AppError
from backdropcraft.models import MODEL_SELECTIONS


def default_data_dir() -> Path:
    if os.name == "nt":
        return (
            Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
            / "BackdropCraft"
        )
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "BackdropCraft"
    return Path.home() / ".local" / "share" / "backdropcraft"


def default_frontend_dir() -> Path:
    """Read-only bundled resources never depend on the caller's working directory."""
    if getattr(sys, "frozen", False):
        return Path(sys._MEIPASS) / "frontend" / "dist"
    return Path(__file__).resolve().parents[2] / "frontend" / "dist"


def open_ready_browser(origin: str, url: str) -> bool:
    """Probe only our bound loopback address, bypassing system/network proxies."""
    try:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(f"{origin}/api/v1/health", timeout=5) as response:
            healthy = response.status == 200 and json.load(response).get("status") == "ok"
        if healthy and webbrowser.open(url, new=2):
            return True
    except (OSError, ValueError, webbrowser.Error):
        # Do not expose exception text: it can include the one-use URL.
        print("浏览器或健康探测不可用。", flush=True)
    print("未能自动打开浏览器，请手动打开上方一次性启动链接。", flush=True)
    return False


class ReadyServer(uvicorn.Server):
    def __init__(self, config, ready):
        super().__init__(config)
        self.ready = ready
        self._notified = False

    async def startup(self, sockets=None):
        await super().startup(sockets=sockets)
        # Uvicorn only marks started after the application's lifespan (including its
        # InstanceLock) succeeded. Do not exchange the one-use token in the probe.
        if self.started and not self._notified:
            self._notified = True
            await asyncio.to_thread(self.ready)


def main(argv: list[str] | None = None) -> None:
    arguments = list(sys.argv[1:] if argv is None else argv)
    parser = argparse.ArgumentParser(description="BackdropCraft 本机实验预览包（非签名安装器）")
    parser.add_argument("--port", type=int, default=0, help="回环端口，0 表示自动分配")
    parser.add_argument(
        "--data-dir", type=Path, default=default_data_dir(), help="本机运行数据目录（升级保留）"
    )
    parser.add_argument(
        "--model",
        choices=list(MODEL_SELECTIONS),
        help="显式启用本机已校验的实验模型，不会自动下载",
    )
    parser.add_argument(
        "--model-dir", type=Path, help="用户自行选定的本地模型目录；默认位于运行数据目录/models"
    )
    parser.add_argument(
        "--acknowledge-experimental", action="store_true", help="确认实验模型授权溯源与质量限制"
    )
    parser.add_argument("--frontend-dir", type=Path, help="已构建的前端 dist 目录")
    parser.add_argument("--open-browser", action="store_true", help="健康就绪后打开一次性启动链接")
    parser.add_argument("--desktop", action="store_true", help="显示本地模型选择/实验确认启动页")
    parser.add_argument(
        "--choose-on-startup", action="store_true", help="忽略已记住的本机模型选择，重新询问"
    )
    parser.add_argument("--forget-startup-choice", action="store_true", help="清除记住的启动选择")
    args = parser.parse_args(arguments)
    args.data_dir = Path(args.data_dir).absolute()
    args.choose_on_startup = bool(args.choose_on_startup)
    if args.forget_startup_choice:
        removed = startup.clear(args.data_dir.absolute())
        print("已清除记住的启动选择。" if removed else "本机没有记住的启动选择。", flush=True)
        args.choose_on_startup = True
    if args.model and not args.acknowledge_experimental:
        parser.error("启用实验模型需要 --acknowledge-experimental，且不得视为商用授权。")
    if not 0 <= args.port <= 65535:
        parser.error("端口必须在 0–65535 之间。")
    if args.desktop or (getattr(sys, "frozen", False) and not arguments):
        from backdropcraft.desktop import configure_startup

        if not configure_startup(args):
            return
    frontend = (args.frontend_dir or default_frontend_dir()).absolute()
    if getattr(sys, "frozen", False) and not (frontend / "index.html").is_file():
        parser.exit(1, "前端资源缺失，请恢复完整的 onedir 目录，不能只复制 exe。\n")
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        try:
            sock.bind(("127.0.0.1", args.port))
        except OSError:
            parser.exit(1, "无法绑定本机端口，请换一个端口或检查已有服务。\n")
        settings = Settings(
            data_dir=args.data_dir.absolute(),
            port=sock.getsockname()[1],
            model_selection=args.model,
            model_dir=(args.model_dir or args.data_dir / "models").absolute(),
            acknowledge_experimental=args.acknowledge_experimental,
            frontend_dir=frontend,
        )
        try:
            app = create_app(settings)
            token = app.state.sessions.issue_bootstrap()
            url = f"{settings.origin}/#bootstrap={token}"
            print("BackdropCraft 本机实验预览包（非签名安装器）", flush=True)
            print(f"本机 API：{settings.origin}/api/v1", flush=True)
            print(f"一次性启动凭据（5 分钟有效，仅在本机使用）：{url}", flush=True)
            print("请在浏览器打开一次性启动链接；请勿分享启动凭据。", flush=True)
            print(
                "关闭本机服务请在此窗口按 Ctrl+C；升级仅替换程序目录，不删除用户数据。", flush=True
            )
            if args.model:
                print(
                    f"已启用实验性 CPU 抠图模型 {args.model}，模型目录：{settings.model_dir}。"
                    "不会自动下载权重。操作能力以工作台状态为准。",
                    flush=True,
                )
            else:
                print("未启用模型：可查看工作台与历史，不能提交处理任务。", flush=True)
            config = uvicorn.Config(
                app,
                host="127.0.0.1",
                port=settings.port,
                workers=1,
                access_log=False,
                proxy_headers=False,
                loop="asyncio",
                http="h11",
                ws="none",
                lifespan="on",
            )
            server = (
                ReadyServer(config, lambda: open_ready_browser(settings.origin, url))
                if args.open_browser
                else uvicorn.Server(config)
            )
            server.run(sockets=[sock])
            if not getattr(server, "started", True):
                parser.exit(1, "服务未能启动：请检查上方错误、数据目录权限或已运行的实例。\n")
        except AppError as error:
            parser.exit(1, f"{error.code}：{error.message}\n")
        except OSError as error:
            parser.exit(1, f"本机启动失败：{error}\n")


def entrypoint() -> None:
    try:
        main()
    except SystemExit as error:
        if (
            error.code
            and getattr(sys, "frozen", False)
            and (len(sys.argv) == 1 or "--desktop" in sys.argv[1:])
        ):
            from backdropcraft.desktop import show_startup_error

            show_startup_error()
        raise


if __name__ == "__main__":
    entrypoint()
