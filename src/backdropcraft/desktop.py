"""Small native launch prompt; not a second server or a model installer."""

import sys
from pathlib import Path
from tkinter import messagebox

from backdropcraft import startup
from backdropcraft.models import MODEL_SELECTIONS, available_models, matches_spec

EXPERIMENTAL_NOTICE = (
    "此 ONNX 转换链尚未充分核验，质量与授权溯源仍有限制，详见 README 的权重表。\n"
    "权重不随程序分发，此操作只校验你已自行取得的本地文件。\n"
    "本机记录该选择后，以后双击直接启用；可用 --choose-on-startup 重新询问。\n\n"
    "是否明确确认以上限制并启用 {selection}？"
)

MODEL_LABELS = {
    "u2net": "u2net · 约 168 MiB，商品边缘更好，CPU 更慢",
    "u2netp": "u2netp · 约 4.4 MiB，最快，边缘较弱",
}


class NativeDialogs:
    """Thin wrapper so the decision logic below stays testable without real dialogs."""

    def askyesnocancel(self, title, message, **kwargs):
        return messagebox.askyesnocancel(title, message, **kwargs)

    def askyesno(self, title, message, **kwargs):
        return messagebox.askyesno(title, message, **kwargs)

    def showwarning(self, title, message):
        return messagebox.showwarning(title, message)

    def askchoice(self, title, message, options):
        import tkinter as tk

        picked: dict[str, str | None] = {"value": None}
        root = tk._default_root
        window = tk.Toplevel(root)
        window.title(title)
        window.attributes("-topmost", True)
        variable = tk.StringVar(value=options[0])
        tk.Label(window, text=message, justify="left", padx=16, pady=12).pack()
        for option in options:
            tk.Radiobutton(window, text=option, value=option, variable=variable).pack(
                anchor="w", padx=16
            )
        buttons = tk.Frame(window, pady=12)
        buttons.pack()

        def accept():
            picked["value"] = variable.get()
            window.destroy()

        tk.Button(buttons, text="启用", command=accept, default="active").pack(side="left", padx=8)
        tk.Button(buttons, text="取消", command=window.destroy).pack(side="left", padx=8)
        window.protocol("WM_DELETE_WINDOW", window.destroy)
        window.wait_window()
        return picked["value"]


def model_search_dirs(args) -> list[Path]:
    candidates = [Path(args.model_dir)] if args.model_dir else []
    candidates.append(Path(args.data_dir) / "models")
    if not getattr(sys, "frozen", False):
        candidates.append(Path(__file__).resolve().parents[2] / "models")
    unique: list[Path] = []
    for directory in candidates:
        if directory not in unique:
            unique.append(directory)
    return unique


def discover_models(args) -> list[tuple[str, Path]]:
    return [
        (selection, directory)
        for directory in model_search_dirs(args)
        for selection in available_models(directory)
    ]


def apply_choice(args, selection: str | None, model_dir: Path | None) -> None:
    args.model = selection
    args.model_dir = model_dir
    args.acknowledge_experimental = selection is not None


def choose_model(args, dialogs, choose_directory) -> bool:
    """Resolve the local model for this launch, asking at most once per machine."""
    autostart = bool(getattr(args, "autostart", False))
    args.open_browser = not autostart
    if args.model:
        return True  # The CLI has already required explicit experimental acknowledgement.
    remembered = None if args.choose_on_startup else startup.resolve(args.data_dir)
    if remembered is not None:
        apply_choice(args, remembered["model_selection"], remembered["model_dir"])
        return True
    if autostart:
        # Windows login start must never block on a dialog; history-only view is safe.
        apply_choice(args, None, None)
        return True
    answer = dialogs.askyesnocancel(
        "BackdropCraft · 本机预览包",
        "本包不含模型，不自动下载。\n\n"
        "“是”：选择本机已存在且校验通过的实验模型。\n"
        "“否”：不启用模型，打开工作台查看历史。\n"
        "“取消”：退出。\n\n"
        "非签名预览包；项目代码采用 Apache-2.0 许可，模型权重与第三方代码适用各自许可。\n"
        "关闭浏览器不会停止服务：右键托盘图标可退出，--no-tray 时在控制台按 Ctrl+C。",
        default="no",
    )
    if answer is None:
        return False
    if not answer:
        startup.save(args.data_dir, None)
        apply_choice(args, None, None)
        return True
    found = discover_models(args)
    browse = ("本机其他目录…", None, None)
    declined = ("不启用模型（仅查看历史）", None, None)
    options = [
        (f"{MODEL_LABELS[selection]}（{directory}）", selection, directory)
        for selection, directory in found
    ]
    options += [browse, declined]
    label = dialogs.askchoice(
        "选择本机实验模型",
        "以下条目已在本机通过 SHA-256 校验；未列出的文件不会被加载。",
        [option[0] for option in options],
    )
    if label is None:
        # Abandoning the picker must not silently write a "no model" preference either.
        apply_choice(args, None, None)
        return True
    if label == declined[0]:
        startup.save(args.data_dir, None)
        apply_choice(args, None, None)
        return True
    selection, directory = next(
        ((item[1], item[2]) for item in options if item[0] == label), (None, None)
    )
    if selection is None or label == browse[0]:
        picked = choose_directory(
            title="选择包含 u2net.onnx 或 u2netp.onnx 的本机目录", mustexist=True
        )
        if not picked:
            apply_choice(args, None, None)
            return True
        directory = Path(picked)
        selection = next((name for name in MODEL_SELECTIONS if matches_spec(directory, name)), None)
        if selection is None:
            dialogs.showwarning(
                "模型未启用",
                "所选目录中没有摘要校验通过的 u2net.onnx / u2netp.onnx。\n"
                "未下载或替换任何模型；将以无模型模式打开历史。",
            )
            apply_choice(args, None, None)
            return True
    if not dialogs.askyesno(
        "实验模型确认（质量与来源限制）",
        EXPERIMENTAL_NOTICE.format(selection=selection),
        default="no",
    ):
        apply_choice(args, None, None)
        return True
    startup.save(args.data_dir, selection, directory)
    apply_choice(args, selection, directory)
    return True


def show_startup_error() -> None:
    """Keep double-click failures visible before Windows closes the console."""
    try:
        import tkinter as tk

        root = tk.Tk()
    except Exception:  # noqa: BLE001 -- optional GUI boundary, including missing Tcl runtime
        print("原生错误提示不可用，请从终端启动以保留错误信息。", flush=True)
        return
    root.withdraw()
    try:
        messagebox.showerror(
            "BackdropCraft 启动失败",
            "请查看控制台错误。若同一数据目录已有服务，请使用原启动链接。\n"
            "也请检查数据目录权限和程序资源是否完整。用户数据未被删除。",
        )
    finally:
        root.destroy()


def configure_startup(args) -> bool:
    if getattr(args, "autostart", False):
        return choose_model(args, NativeDialogs(), None)
    try:
        import tkinter as tk

        root = tk.Tk()
    except Exception:  # noqa: BLE001 -- optional GUI boundary, including missing Tcl runtime
        print("无法显示原生启动页；按命令行选择打开浏览器，未指定模型则仅查看历史。", flush=True)
        args.open_browser = True
        return True
    root.withdraw()
    try:
        from tkinter import filedialog

        return choose_model(args, NativeDialogs(), filedialog.askdirectory)
    finally:
        root.destroy()
