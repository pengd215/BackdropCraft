"""Resolve desktop launch preferences before opening the local workbench."""

import ctypes
import os
from pathlib import Path

from backdropcraft import startup
from backdropcraft.errors import AppError
from backdropcraft.paths import checked_local_path


def desktop_directory() -> str | None:
    """Respect redirected Desktop locations. Never guess or create a missing desktop."""
    if os.name != "nt":
        return None
    buf = ctypes.create_unicode_buffer(260)
    # CSIDL_DESKTOPDIRECTORY, current user, current path, no CSIDL_FLAG_CREATE.
    try:
        if ctypes.windll.shell32.SHGetFolderPathW(None, 0x10, None, 0, buf) != 0:
            return None
        folder = checked_local_path(buf.value)
        if folder.is_dir() and os.access(folder, os.W_OK):
            return str(folder)
    except (OSError, AppError):
        pass
    return None


def desktop_name(original: str, index: int) -> str:
    if type(index) is not int or not 1 <= index <= 10000:
        raise ValueError("Invalid output index")
    return f"{Path(original).stem}-成图{'' if index == 1 else f' ({index})'}.png"


def number_desktop_output(item: dict, destination: Path) -> None:
    directory = desktop_directory()
    if not directory or destination != Path(directory):
        return
    for index in range(1, 10001):
        name = desktop_name(item["relative_path"], index)
        if not os.path.lexists(destination / name):
            item.update(desktop_index=index, output_relative_path=name)
            return


def configure_startup(args) -> bool:
    args.open_browser = not args.autostart
    args.show_model_setup = False
    if args.model:
        return True
    remembered = None if args.choose_on_startup else startup.resolve(args.data_dir)
    if remembered is None:
        # The browser owns first-run setup. Login startup must stay silent.
        args.show_model_setup = not args.autostart
    else:
        args.model = remembered["model_selection"]
        if args.model:
            args.model_dir = remembered["model_dir"]
            args.acknowledge_experimental = True
    return True


def browse_models() -> str:
    return choose_directory("选择包含已校验抠图模型的文件夹")


def choose_directory(title: str) -> str:
    import tkinter as tk
    from tkinter import filedialog

    root = tk.Tk()
    root.withdraw()
    try:
        root.attributes("-topmost", True)
        return filedialog.askdirectory(parent=root, title=title, mustexist=True)
    finally:
        root.destroy()


def show_startup_error() -> None:
    """Display startup failures even when the application has no console."""
    try:
        import tkinter as tk
        from tkinter import messagebox

        root = tk.Tk()
    except Exception:  # noqa: BLE001 -- optional GUI boundary, including missing Tcl runtime
        print("原生错误提示不可用，请从终端启动以保留错误信息。", flush=True)
        return
    root.withdraw()
    try:
        messagebox.showerror(
            "BackdropCraft 启动失败",
            "若已有服务运行，请通过托盘图标打开工作台。\n"
            "也请检查数据目录权限和程序资源是否完整。用户数据未被删除。",
        )
    finally:
        root.destroy()


def show_install_error(path: Path) -> None:
    """Tell the user where the verified installer is when auto-launch fails."""
    try:
        import tkinter as tk
        from tkinter import messagebox

        root = tk.Tk()
    except Exception:  # noqa: BLE001 -- optional GUI boundary
        print(f"无法自动启动安装程序，请手动打开：{path}", flush=True)
        return
    root.withdraw()
    try:
        messagebox.showerror(
            "BackdropCraft 更新",
            f"无法自动启动安装程序，旧版本已退出。\n请手动打开以下已校验的安装包完成安装：\n{path}",
        )
    finally:
        root.destroy()
