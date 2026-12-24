"""Zip a finished onedir bundle into the Release asset name used by the README.

Run with the project venv: python tools/zip_bundle.py --bundle bundles/v1.0.0
Only reads the build output; nothing inside it is rewritten or deleted.
"""

import argparse
import hashlib
import json
import sys
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from build_bundle import WEIGHT_SUFFIXES, inventory, project_version

ROOT = Path(__file__).resolve().parents[1]


def desktop_assets(app: Path, target: Path, digest: str) -> None:
    """Create a self-contained installer kit and a separate project source archive."""
    version = project_version()
    installer = ROOT / "Install-BackdropCraft.ps1"
    kit = target.with_name(f"BackdropCraft-Desktop-Setup-{version}.zip")
    source = target.with_name(f"BackdropCraft-{version}-source.zip")
    if kit.exists() or source.exists():
        raise FileExistsError("Use a new output directory for desktop assets.")
    command = (
        "@echo off\nsetlocal\n"
        'if not exist "%~dp0BackdropCraft-windows-x64.zip" (\n'
        "  echo Extract all files before running setup.\n  pause\n  exit /b 1\n)\n"
        'powershell.exe -NoProfile -File "%~dp0Install-BackdropCraft.ps1" '
        f'-ArchivePath "%~dp0BackdropCraft-windows-x64.zip" -Sha256 {digest}\n'
        "if errorlevel 1 pause\n"
    )
    help_text = (
        f"BackdropCraft {version} Windows 10/11 x64\r\n"
        "请将外层 ZIP 全部解压，双击「Install-BackdropCraft.cmd」。保留里面的 ZIP 原样即可。\r\n"
        "请在桌面双击「BackdropCraft」。首次使用需自行确认模型下载。\r\n"
        "若提示缺少 WebView2，请按微软官方说明安装 Evergreen 运行时后再试。\r\n"
        "https://developer.microsoft.com/microsoft-edge/webview2/\r\n"
        "若系统禁止运行脚本，可手动解压内层 ZIP，打开 BackdropCraft 文件夹中的 BackdropCraft.exe。\r\n"
        "程序未经签名。项目自有代码采用 GPL-3.0-only，不提供担保，详见 LICENSE。\r\n"
        f"项目对应源码在同一下载页面的 {source.name}。模型和第三方组件另有许可。\r\n"
    )
    # Limit the source archive to build inputs and project files. Never archive
    # arbitrary workspace files, local runtimes, photos, model weights or keys.
    files = [
        "LICENSE",
        "tools/U2NET-LICENSE.txt",
        "README.md",
        "CHANGELOG.md",
        "AGENTS.md",
        "开发规范.md",
        "pyproject.toml",
        "requirements-dev.lock",
        "requirements-inference.lock",
        "start_local.bat",
        installer.name,
        ".github/workflows/ci.yml",
        "frontend/package.json",
        "frontend/package-lock.json",
        "frontend/index.html",
        "frontend/vite.config.ts",
        "frontend/tsconfig.json",
        "docs/产品批处理交互原型.html",
        "docs/API接口设计-v1.md",
        "docs/需求设计方案-v1.md",
    ]
    patterns = (
        "src/backdropcraft/**/*.py",
        "src/backdropcraft/assets/*.ico",
        "frontend/src/**/*.ts",
        "frontend/src/**/*.vue",
        "frontend/src/**/*.css",
        "frontend/public/assets/*.png",
        "frontend/public/assets/*.svg",
        "frontend/tests/*.ts",
        "tests/**/*.py",
        "tools/*.py",
        "tools/*.ps1",
        "tools/*.cs",
        "tools/*.iss",
        "tools/*.spec",
        "tools/*.cjs",
    )
    files.extend(p.relative_to(ROOT).as_posix() for pattern in patterns for p in ROOT.glob(pattern))
    with zipfile.ZipFile(source, "x", zipfile.ZIP_DEFLATED) as archive:
        for name in sorted(set(files)):
            path = ROOT / name
            if path.is_symlink() or not path.resolve().is_relative_to(ROOT):
                raise ValueError(f"Unexpected source link: {path}")
            archive.write(path, "BackdropCraft/" + name)
        archive.write(app / "BUILD-MANIFEST.json", "BackdropCraft/BUILD-MANIFEST.json")
    with zipfile.ZipFile(kit, "x", zipfile.ZIP_STORED) as archive:
        archive.write(target, target.name)
        archive.write(target.with_suffix(".zip.sha256"), target.name + ".sha256")
        archive.write(installer, installer.name)
        archive.write(ROOT / "LICENSE", "LICENSE")
        archive.writestr("Install-BackdropCraft.cmd", command.replace("\n", "\r\n").encode("ascii"))
        archive.writestr("使用说明.txt", help_text.encode("utf-8-sig"))
    for path in (kit, source):
        print(f"{path.name}: {path.stat().st_size:,} bytes")


def main() -> None:
    parser = argparse.ArgumentParser(description="Package a built bundle for a Release asset.")
    parser.add_argument(
        "--bundle", required=True, type=Path, help="build_bundle.py output directory"
    )
    parser.add_argument(
        "--desktop",
        action="store_true",
        help="Create the stable Windows asset and SHA256 for agent installation",
    )
    args = parser.parse_args()

    app = (ROOT / args.bundle / "dist" / "BackdropCraft").resolve()
    if not (app / "BUILD-MANIFEST.json").is_file():
        raise SystemExit(f"{app} is not a finished build; run tools/build_bundle.py first.")
    target = app.parent.parent / f"BackdropCraft-{project_version()}-windows-x64.zip"
    if args.desktop:
        manifest = json.loads((app / "BUILD-MANIFEST.json").read_text(encoding="utf-8"))
        if (
            manifest["target"] != "windows-x64"
            or not manifest.get("desktop_host")
            or not (app / "_internal/desktop/BackdropCraft.Window.exe").is_file()
        ):
            raise SystemExit("A Windows bundle with the desktop host is required")
        if (
            manifest["app_version"] != project_version()
            or manifest.get("project_license") != "GPL-3.0-only"
            or (app / "LICENSE").read_bytes() != (ROOT / "LICENSE").read_bytes()
            or manifest["frontend"] != inventory(ROOT / "frontend/dist")
            or manifest["source"]
            != {
                name: attrs
                for name, attrs in inventory(ROOT / "src").items()
                if name.startswith("backdropcraft/")
                and "__pycache__" not in name
                and not name.endswith(".pyc")
            }
        ):
            raise SystemExit(
                "Rebuild the desktop bundle from the current version, source and license."
            )
        target = target.with_name("BackdropCraft-windows-x64.zip")
    files = 0
    with target.open("xb") as stream, zipfile.ZipFile(stream, "w", zipfile.ZIP_DEFLATED) as archive:
        for path in sorted(app.rglob("*")):
            if not path.is_file():
                continue
            if path.name.lower().endswith(WEIGHT_SUFFIXES):
                raise SystemExit(f"Refusing to ship a model weight: {path}")
            archive.write(path, Path("BackdropCraft") / path.relative_to(app))
            files += 1
    if args.desktop:
        digest_path = target.with_suffix(".zip.sha256")
        with target.open("rb") as stream, digest_path.open("x", encoding="ascii") as out:
            digest = hashlib.file_digest(stream, "sha256").hexdigest()
            out.write(digest + "\n")
        desktop_assets(app, target, digest)
    print(f"{target.name}: {files} files, {target.stat().st_size:,} bytes")


if __name__ == "__main__":
    main()
