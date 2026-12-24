"""Native onedir preview builder. Never installs dependencies or downloads models.

Run with the project venv: python tools/build_bundle.py --output bundles/preview-001
The output must be new/empty. Repeat with a different output directory; nothing is deleted.
"""

import argparse
import hashlib
import json
import os
import platform
import re
import shutil
import struct
import subprocess
import sys
import tomllib
from importlib import metadata
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WEIGHT_SUFFIXES = (".onnx", ".onnx.data", ".pth", ".pt", ".ckpt", ".safetensors")
NOTICE = """BackdropCraft v{version} - 本机实验预览包 / Native experimental preview
非签名安装器。仅在构建清单指定的本机平台构建，不代表跨平台或干净机验收。
项目自有代码和文档采用 GNU GPL 第 3 版（GPL-3.0-only），允许商用，不提供担保。详见 LICENSE。
分发时请保留许可声明并按 GPL 提供对应源代码。获取项目源码请查看与本安装包同一下载位置的
BackdropCraft-{version}-source.zip。项目发布页 https://github.com/pengd215/BackdropCraft/releases
第三方代码与模型权重适用各自许可。
未打包实验权重；ONNX 权重按 U-2-Net Apache-2.0 记录，转换链溯源与训练数据边界见 README 权重表。
普通启动绝不自动下载模型；可无模型查看历史。
双击 BackdropCraft 打开工作台的模型设置；首次选择并确认实验模型后记住在本机数据目录，
以后双击直接启用；--choose-on-startup 重新询问，--forget-startup-choice 清除记忆。
命令行：BackdropCraft --open-browser
实验启用：BackdropCraft --model u2net|u2netp --model-dir <本机目录> --acknowledge-experimental
默认模型目录为 <用户数据目录>/models，可在工作台确认下载或选择已有的 u2net.onnx / u2netp.onnx。
必须保留完整 onedir 目录，不能单独复制可执行文件。
关闭浏览器不会停止服务；双击默认常驻系统托盘，右键托盘图标可打开工作台、切换开机自启或退出；
--no-tray 按控制台模式运行并在控制台按 Ctrl+C 停止；不要分享一次性启动链接。
用户数据默认存于 Windows LOCALAPPDATA/BackdropCraft 或 macOS
~/Library/Application Support/BackdropCraft，程序升级只替换程序目录，不删除数据。
运行时离线不等于依赖安装已离线。构建脚本仅使用已安装依赖和现有 frontend/dist。
第三方许可目录收集构建环境可用的元数据/文本（可能包含开发依赖），不是完整法律审查。
Mac 签名/公证、Windows 运行库及干净机验收尚待完成；不支持 Windows 7/32 位。
"""


def project_version() -> str:
    """Read the release version from pyproject so the artifact names its own build."""
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    return project["version"]


def native_target(system=None, machine=None, bits=None, windows_major=None) -> str:
    system = system or sys.platform
    machine = (machine or platform.machine()).lower()
    bits = bits or struct.calcsize("P") * 8
    if bits != 64:
        raise ValueError("Only 64-bit native builds are supported; no 32-bit preview.")
    if system == "win32":
        if machine not in {"amd64", "x86_64"}:
            raise ValueError("Windows preview requires a native x64 Python environment.")
        if windows_major is None:
            windows_major = sys.getwindowsversion().major
        if windows_major < 10:
            raise ValueError("Windows 7/8 are unsupported; Windows 10+ is required.")
        return "windows-x64"
    if system == "darwin" and machine in {"x86_64", "arm64", "aarch64"}:
        return "macos-x64" if machine == "x86_64" else "macos-arm64"
    raise ValueError("Only native Windows x64 / macOS x64 or arm64 previews are supported.")


def validate_target(requested: str | None) -> str:
    native = native_target()
    if requested and requested != native:
        raise ValueError(
            f"Cross-building is forbidden: this interpreter builds {native}, not {requested}."
        )
    return native


def validate_output(output: Path, root: Path = ROOT) -> Path:
    # Refuse links/junctions even when they resolve to an empty directory.
    output = output.absolute()
    for path in (output, *output.parents):
        if path.is_symlink() or path.is_junction():
            raise ValueError("Output and its parents must not be symlinks or junctions.")
    output = output.resolve()
    root = root.resolve()
    if output == Path.home().resolve() or output == root or output in root.parents:
        raise ValueError("Output must not be the repository, home or a parent directory.")
    for name in ("src", "frontend", "models", "runtime", "data", "tests", ".venv"):
        protected = root / name
        if output == protected or protected in output.parents:
            raise ValueError(f"Output must not be inside {name}.")
    if output.exists() and (not output.is_dir() or any(output.iterdir())):
        raise ValueError("Output must be new or empty. Existing files are never deleted.")
    return output


def sha256(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def inventory(root: Path) -> dict:
    return {
        file.relative_to(root).as_posix(): {"bytes": file.stat().st_size, "sha256": sha256(file)}
        for file in sorted(root.rglob("*"))
        if file.is_file()
    }


def require_environment() -> dict:
    from packaging.requirements import Requirement

    config = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    extras = config["project"]["optional-dependencies"]
    for raw in config["project"]["dependencies"] + extras["packaging"] + extras["inference"]:
        requirement = Requirement(raw)
        if requirement.marker and not requirement.marker.evaluate():
            continue
        try:
            installed = metadata.version(requirement.name)
        except metadata.PackageNotFoundError as error:
            raise ValueError(
                f"Missing {raw}; install dependencies explicitly before building."
            ) from error
        if installed not in requirement.specifier:
            raise ValueError(f"Installed {requirement.name}=={installed} does not satisfy {raw}.")
    if any(
        d.metadata["Name"].lower() in {"onnxruntime-gpu", "onnxruntime-directml"}
        for d in metadata.distributions()
    ):
        raise ValueError("Use a CPU-only environment, not a GPU/DirectML runtime.")
    import tkinter  # noqa: F401 -- ensure the native launch prompt can be bundled

    import onnxruntime

    if "CPUExecutionProvider" not in onnxruntime.get_available_providers():
        raise ValueError("Installed ONNX runtime does not provide CPU execution.")
    packages = {d.metadata["Name"]: d.version for d in metadata.distributions()}
    # A leftover src/*.egg-info from an older editable install shows up next to the
    # real dist-info and can win the dict overwrite; the bundled source version is
    # the one in pyproject.toml.
    packages["backdropcraft"] = project_version()
    return packages


def is_notice(name: str) -> bool:
    return bool(
        re.match(r"^(license|licence|copying|copyright|notice)([._-]|$)", name, re.IGNORECASE)
    )


def collect_licenses(destination: Path, frontend: Path) -> dict:
    destination.mkdir()
    result = {"python": [], "frontend": [], "python_runtime": []}
    runtime_target = destination / "python-runtime"
    runtime_target.mkdir()
    # CPython is embedded too, but is not an importlib.metadata distribution.
    for source in (Path(sys.base_prefix) / "LICENSE.txt", Path(sys.base_prefix) / "LICENSE"):
        if source.is_file():
            shutil.copyfile(source, runtime_target / source.name)
            result["python_runtime"].append({"version": sys.version, "license_file": source.name})
    if not result["python_runtime"]:
        import sysconfig

        license_text = Path(sysconfig.get_path("stdlib")) / "LICENSE.txt"
        if license_text.is_file():
            shutil.copyfile(license_text, runtime_target / "LICENSE.txt")
            result["python_runtime"].append({"version": sys.version, "license_file": "LICENSE.txt"})
    collected = set()
    for dist in sorted(metadata.distributions(), key=lambda d: d.metadata["Name"].lower()):
        name = dist.metadata["Name"]
        if name.lower() == "backdropcraft":
            # The editable installation can predate a license/version change.
            # LICENSE and the build manifest describe the project itself.
            continue
        safe_name = re.sub(r"[^A-Za-z0-9_.-]", "_", name)
        target = destination / "python" / f"{safe_name}-{dist.version}"
        # A stale local egg-info and the real dist-info describe the same version;
        # collecting either one is enough.
        if target.name in collected:
            continue
        collected.add(target.name)
        target.mkdir(parents=True)
        # Preserve raw metadata: email.Message.__str__ can reject multiline package
        # descriptions on Python 3.14 (for example altgraph's Description header).
        raw_metadata = dist.read_text("METADATA") or dist.read_text("PKG-INFO")
        if raw_metadata is None:
            raw_metadata = json.dumps(dict(dist.metadata), ensure_ascii=False, indent=2)
        (target / "METADATA.txt").write_text(raw_metadata, encoding="utf-8")
        files = []
        for item in dist.files or []:
            if not is_notice(Path(item).name):
                continue
            source = Path(dist.locate_file(item))
            if source.is_file() and not source.is_symlink():
                filename = f"{len(files):03d}-{source.name}"
                shutil.copyfile(source, target / filename)
                files.append(filename)
        result["python"].append({"name": name, "version": dist.version, "license_files": files})
    lock = frontend / "package-lock.json"
    if lock.is_file():
        packages = json.loads(lock.read_text(encoding="utf-8")).get("packages", {})
        for relative, entry in sorted(packages.items()):
            if not relative.startswith("node_modules/"):
                continue
            source = (frontend / relative).resolve()
            if frontend.resolve() not in source.parents:
                raise ValueError("Unsafe frontend package-lock path.")
            manifest = source / "package.json"
            safe_name = re.sub(r"[^A-Za-z0-9_.-]", "_", relative)
            target = destination / "frontend" / safe_name
            target.mkdir(parents=True)
            if manifest.is_file():
                shutil.copyfile(manifest, target / "package.json")
            files = []
            for item in sorted(source.iterdir()) if source.is_dir() else []:
                if item.is_file() and not item.is_symlink() and is_notice(item.name):
                    shutil.copyfile(item, target / item.name)
                    files.append(item.name)
            result["frontend"].append(
                {
                    "package": relative,
                    "version": entry.get("version"),
                    "license": entry.get("license"),
                    "license_files": files,
                }
            )
    (destination / "inventory.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return result


def prepare_inputs(output: Path, root: Path = ROOT) -> tuple[Path, dict]:
    frontend = root / "frontend" / "dist"
    if not (frontend / "index.html").is_file():
        raise ValueError(
            "frontend/dist/index.html is missing; explicitly build the frontend first."
        )
    for path in frontend.rglob("*"):
        if path.is_symlink() or path.is_junction() or path.name.lower().endswith(WEIGHT_SUFFIXES):
            raise ValueError("Frontend resources must not contain links or model weights.")
    before = inventory(frontend)
    source_before = inventory(root / "src" / "backdropcraft")
    output.mkdir(parents=True, exist_ok=True)
    # Exclusive ownership marker also prevents accidentally reusing an interrupted build.
    with (output / "BUILD-IN-PROGRESS").open("x", encoding="utf-8") as stream:
        stream.write("Native preview build; never reuse or automatically delete this directory.\n")
    inputs = output / "inputs"
    inputs.mkdir()
    shutil.copytree(frontend, inputs / "frontend" / "dist")
    shutil.copytree(
        root / "src" / "backdropcraft",
        inputs / "src" / "backdropcraft",
        ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
    )
    shutil.copyfile(root / "LICENSE", inputs / "LICENSE")
    (inputs / "PREVIEW-NOTICE.txt").write_text(
        NOTICE.format(version=project_version()), encoding="utf-8"
    )
    if inventory(frontend) != before or inventory(inputs / "frontend" / "dist") != before:
        raise ValueError("Frontend changed during snapshot. Retry in a new output directory.")
    source_after = inventory(root / "src" / "backdropcraft")
    for path, info in inventory(inputs / "src" / "backdropcraft").items():
        if source_before.get(path) != info or source_after.get(path) != info:
            raise ValueError("Python source changed during snapshot. Retry in a new directory.")
    return inputs, before


def build(output: Path, target: str, packages: dict, sdk: Path | None = None) -> Path:
    inputs, frontend_files = prepare_inputs(output)
    if sdk:
        if target != "windows-x64":
            raise ValueError("WebView2 requires a native Windows x64 build")
        subprocess.run(
            [
                "powershell.exe",
                "-NoProfile",
                "-File",
                str(ROOT / "tools" / "build_window.ps1"),
                "-Sdk",
                str(sdk.absolute()),
                "-Output",
                str(inputs / "desktop"),
            ],
            check=True,
        )
    licenses = collect_licenses(inputs / "THIRD-PARTY-LICENSES", ROOT / "frontend")
    spec = ROOT / "tools" / "backdropcraft.spec"
    manifest = {
        "kind": "unsigned-native-experimental-preview",
        "app_version": project_version(),
        "project_license": "GPL-3.0-only",
        "desktop_host": inventory(inputs / "desktop") if sdk else None,
        "target": target,
        "python": sys.version,
        "platform": platform.platform(),
        "packages": packages,
        "frontend": frontend_files,
        "source": inventory(inputs / "src"),
        "spec_sha256": sha256(spec),
        "weights_included": False,
        "license_records": {key: len(value) for key, value in licenses.items()},
        "acceptance": "Native build only; signing, notarization, clean-machine validation pending",
    }
    (inputs / "BUILD-MANIFEST.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    environment = dict(
        os.environ,
        BACKDROPCRAFT_BUILD_INPUT=str(inputs),
        PYINSTALLER_CONFIG_DIR=str(output / "cache"),
        PYTHONHASHSEED="0",
    )
    subprocess.run(
        [
            sys.executable,
            "-m",
            "PyInstaller",
            "--distpath",
            str(output / "dist"),
            "--workpath",
            str(output / "work"),
            str(spec),
        ],
        cwd=ROOT,
        env=environment,
        stdin=subprocess.DEVNULL,  # Never confirm PyInstaller overwriting an unexpected directory.
        check=True,
    )
    bundle = output / "dist" / "BackdropCraft"
    if sdk:
        shutil.copytree(inputs / "desktop", bundle / "_internal" / "desktop")
    forbidden = [p for p in bundle.rglob("*") if p.name.lower().endswith(WEIGHT_SUFFIXES)]
    if forbidden:
        raise ValueError(f"Unexpected weight in artifact; do not distribute: {forbidden[0]}")
    for filename in ("LICENSE", "PREVIEW-NOTICE.txt", "BUILD-MANIFEST.json"):
        shutil.copyfile(inputs / filename, bundle / filename)
    files = inventory(bundle)
    (output / "ARTIFACT-INVENTORY.json").write_text(
        json.dumps(files, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    (output / "BUILD-IN-PROGRESS").rename(output / "BUILD-COMPLETE")
    print(f"Native experimental preview: {bundle}")
    print(f"Files: {len(files)}; bytes: {sum(item['bytes'] for item in files.values())}")
    return bundle


def main(argv=None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True, type=Path, help="New or empty build directory")
    parser.add_argument("--target", choices=["windows-x64", "macos-x64", "macos-arm64"])
    parser.add_argument(
        "--webview2-sdk", type=Path, help="Pinned NuGet archive for Windows desktop builds"
    )
    parser.add_argument("--check", action="store_true", help="Validate only; create nothing")
    args = parser.parse_args(argv)
    try:
        target = validate_target(args.target)
        output = validate_output(args.output)
        packages = require_environment()
        if not (ROOT / "frontend" / "dist" / "index.html").is_file():
            raise ValueError(
                "Build frontend/dist first; this script never invokes npm or downloads."
            )
        if args.check:
            print(f"Ready for {target}: {output}")
        else:
            build(output, target, packages, args.webview2_sdk)
    except (ValueError, OSError, subprocess.CalledProcessError) as error:
        parser.exit(1, f"Build refused/failed: {error}\n")


if __name__ == "__main__":
    main()
