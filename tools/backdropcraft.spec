# Build only via tools/build_bundle.py: it validates platform and owns an empty output.
import os
from pathlib import Path

from PyInstaller.utils.hooks import collect_dynamic_libs, copy_metadata

inputs = Path(os.environ["BACKDROPCRAFT_BUILD_INPUT"]).resolve()
datas = [
    (str(inputs / "frontend" / "dist"), "frontend/dist"),
    (str(inputs / "LICENSE"), "."),
    (str(inputs / "PREVIEW-NOTICE.txt"), "."),
    (str(inputs / "BUILD-MANIFEST.json"), "."),
    (str(inputs / "THIRD-PARTY-LICENSES"), "THIRD-PARTY-LICENSES"),
    (str(inputs / "src" / "backdropcraft" / "assets"), "backdropcraft/assets"),
]
# rembg verifies its installed version at runtime. Include transitive metadata for
# libraries which use importlib.metadata, without copying any model directory.
datas += copy_metadata("rembg", recursive=True)
binaries = collect_dynamic_libs("onnxruntime")
a = Analysis(
    [str(inputs / "src" / "backdropcraft" / "__main__.py")],
    pathex=[str(inputs / "src")],
    binaries=binaries,
    datas=datas,
    hiddenimports=[
        "backdropcraft.desktop", "backdropcraft.tray", "backdropcraft.autostart",
        "backdropcraft.instance", "backdropcraft.logs",
        "tkinter", "tkinter.filedialog", "tkinter.messagebox",
        "uvicorn.loops.asyncio", "uvicorn.protocols.http.h11_impl", "uvicorn.lifespan.on",
        "onnxruntime", "rembg.sessions.base",
    ],
    hookspath=[],
    runtime_hooks=[],
    excludes=["pytest", "IPython", "matplotlib", "torch", "tensorflow", "onnx"],
    noarchive=False,
)
# Some dependency hooks collect example models. Those are not runtime dependencies
# and must never become an implicit weight redistribution.
weight_suffixes = (".onnx", ".onnx.data", ".pth", ".pt", ".ckpt", ".safetensors")
a.datas = [item for item in a.datas if not item[0].lower().endswith(weight_suffixes)]
pyz = PYZ(a.pure)
exe = EXE(
    pyz, a.scripts, [], exclude_binaries=True, name="BackdropCraft",
    debug=False, bootloader_ignore_signals=False, strip=False, upx=False,
    console=True, hide_console="hide-early", disable_windowed_traceback=False, target_arch=None,
    icon=str(inputs / "src" / "backdropcraft" / "assets" / "backdropcraft.ico"),
    codesign_identity=None, entitlements_file=None,
)
coll = COLLECT(exe, a.binaries, a.datas, strip=False, upx=False, name="BackdropCraft")
