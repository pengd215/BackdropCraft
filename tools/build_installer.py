"""Build a per-user Windows wizard from a verified BackdropCraft desktop bundle."""

import argparse
import json
import re
import subprocess
import sys
import urllib.request
from pathlib import Path

from PIL import Image, ImageDraw

sys.path.insert(0, str(Path(__file__).resolve().parent))
from build_bundle import ROOT, WEIGHT_SUFFIXES, inventory, project_version, sha256

COMPILER = "innosetup-6.7.4.exe"
TRANSLATION = "ChineseSimplified.isl"
BOOTSTRAP = "MicrosoftEdgeWebview2Setup.exe"
INPUTS = {
    COMPILER: (
        f"https://github.com/jrsoftware/issrc/releases/download/is-6_7_4/{COMPILER}",
        "a549929319f9120716677c685535ca4671e4b937b5fdc87e2585f32d8eb30e8c",
    ),
    TRANSLATION: (
        "https://raw.githubusercontent.com/jrsoftware/issrc/is-6_7_4/Files/Languages/Unofficial/"
        + TRANSLATION,
        "7d544b9bb1d142cfa11f2e5d3cc8abe2e55f8e066c5124e3772675aa236e1278",
    ),
    BOOTSTRAP: ("https://go.microsoft.com/fwlink/p/?LinkId=2124703", None),
}


def verify_bundle(bundle: Path) -> Path:
    app = bundle / "dist" / "BackdropCraft"
    manifest = json.loads((app / "BUILD-MANIFEST.json").read_text("utf-8"))
    if (
        not (bundle / "BUILD-COMPLETE").is_file()
        or manifest["target"] != "windows-x64"
        or not manifest["desktop_host"]
        or manifest["app_version"] != project_version()
        or manifest["weights_included"] is not False
        or manifest["project_license"] != "GPL-3.0-only"
        or (app / "LICENSE").read_bytes() != (ROOT / "LICENSE").read_bytes()
    ):
        raise ValueError("Expected a finished Windows desktop build of the current version")
    files = inventory(app)
    if files != json.loads((bundle / "ARTIFACT-INVENTORY.json").read_text("utf-8")):
        raise ValueError("Bundle contents changed after build")
    if any(name.lower().endswith(WEIGHT_SUFFIXES) for name in files):
        raise ValueError("Model weights must not be distributed with the installer")
    for name in (
        "BackdropCraft.exe",
        "_internal/desktop/BackdropCraft.Window.exe",
        "_internal/desktop/WebView2Loader.dll",
        "_internal/frontend/dist/index.html",
    ):
        if name not in files:
            raise ValueError(f"Missing desktop file {name}")
    return app


def prepare_inputs(cache: Path) -> Path:
    cache.mkdir(parents=True, exist_ok=True)
    for name, (url, digest) in INPUTS.items():
        path = cache / name
        if not path.exists():
            print(f"Downloading {name}", flush=True)
            with urllib.request.urlopen(url, timeout=120) as response:
                data = response.read()
            with path.open("xb") as stream:
                stream.write(data)
        if digest and sha256(path).lower() != digest:
            raise ValueError(f"Unexpected SHA256 for {path}")

    subprocess.run(
        [
            "powershell.exe",
            "-NoProfile",
            "-NonInteractive",
            "-Command",
            (
                "$env:PSModulePath = (Join-Path $PSHOME 'Modules') + ';' + $env:PSModulePath; "
                "$ErrorActionPreference='Stop'; "
                f"$sig=Get-AuthenticodeSignature -LiteralPath '.\\{BOOTSTRAP}'; "
                "if($sig.Status -ne 'Valid' -or $sig.SignerCertificate.Subject "
                "-notmatch '(^|, )CN=Microsoft Corporation(,|$)'){throw 'Invalid WebView2 signature'}"
            ),
        ],
        cwd=cache,
        check=True,
    )
    # Isolate the compiler from the developer's Start menu, file associations and registry.
    compiler = cache / "inno6" / "ISCC.exe"
    if not compiler.exists():
        subprocess.run(
            [
                str(cache / COMPILER),
                "/PORTABLE=1",
                "/CURRENTUSER",
                "/VERYSILENT",
                "/NORESTART",
                "/SUPPRESSMSGBOXES",
                "/NOICONS",
                "/SP-",
                f"/DIR={compiler.parent}",
            ],
            cwd=cache,
            check=True,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
    if not compiler.is_file():
        raise FileNotFoundError(compiler)
    return compiler


def wizard_images(cache: Path) -> None:
    with Image.open(ROOT / "src/backdropcraft/assets/backdropcraft.ico") as icon:
        logo = icon.convert("RGBA")
    for name, size, width in (("side", (328, 628), 162), ("top", (110, 110), 84)):
        image = Image.new("RGB", size, "white")
        x = (size[0] - width) // 2
        y = 162 if name == "side" else x
        if name == "side":
            draw = ImageDraw.Draw(image)
            for row in range(size[1]):
                t = row / size[1]
                color = (int(243 - 27 * t), int(247 - 21 * t), 255)
                draw.line((0, row, size[0], row), fill=color)
            draw.rounded_rectangle((x - 24, y - 24, x + width + 24, y + width + 24), 48, "white")
        mark = logo.resize((width, width), Image.Resampling.LANCZOS)
        image.paste(mark, (x, y), mark)
        image.save(cache / f"{name}.bmp")


def prepare_model_payload(source: Path, cache: Path) -> list[str]:
    """Only explicit full installers may redistribute these two verified assets."""
    from backdropcraft.models import MODEL_SPECS

    info = []
    for spec in MODEL_SPECS.values():
        if not spec.get("installer_payload", True):
            continue
        path = source / spec["filename"]
        if (
            not path.is_file()
            or path.is_symlink()
            or path.stat().st_size != spec["bytes"]
            or sha256(path) != spec["sha256"]
        ):
            raise ValueError(f"Missing or unverified model: {path}")
        info.append({key: spec[key] for key in ("filename", "source_url", "bytes", "sha256")})
    notice = {
        "project": "U-2-Net by Xuebin Qin et al.",
        "reference": "U2-Net: Going Deeper with Nested U-Structure for Salient Object Detection, Pattern Recognition, 2020",
        "original_weights": MODEL_SPECS["u2net"]["upstream_license"],
        "license_evidence": MODEL_SPECS["u2net"]["license_evidence"],
        "license_url": MODEL_SPECS["u2net"]["license_url"],
        "distribution": "ONNX files from danielgatis/rembg release v0.0.0, unmodified by BackdropCraft",
        "limitations": "Full ONNX conversion history and training data rights are not verified. For evaluation.",
        "models": info,
    }
    (cache / "MODEL-NOTICE.json").write_text(json.dumps(notice, indent=2), encoding="utf-8")
    return [f"/DModelSource={source}"]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bundle", type=Path, required=True)
    parser.add_argument("--cache", type=Path, default=ROOT / ".cache/setup")
    parser.add_argument("--output", type=Path)
    parser.add_argument(
        "--with-models",
        type=Path,
        help="Directory containing both pinned ONNX files for an offline model test installer",
    )
    args = parser.parse_args()
    bundle = args.bundle.resolve()
    cache = args.cache.resolve()
    out = (args.output or bundle).resolve()
    version = project_version()
    if not re.fullmatch(r"\d+\.\d+\.\d+(?:\.dev\d+)?", version):
        raise ValueError("Unsupported version")
    numeric = version.split(".dev")[0] + ".0"
    stem = f"BackdropCraft-Setup-{version}-x64"
    if args.with_models:
        stem += "-Full"
    target = out / (stem + ".exe")
    checksum = target.with_suffix(".exe.sha256")
    if target.exists() or checksum.exists():
        raise FileExistsError("Choose a new output directory for the installer")
    app = verify_bundle(bundle)
    if out.is_relative_to(app) or cache.is_relative_to(app):
        raise ValueError("Build outside the input tree")
    compiler = prepare_inputs(cache)
    wizard_images(cache)
    model_args = (
        prepare_model_payload(args.with_models.resolve(), cache) if args.with_models else []
    )
    out.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        [
            str(compiler),
            "/Q",
            f"/O{out}",
            f"/F{stem}",
            f"/DAppSource={app}",
            f"/DInputs={cache}",
            f"/DProductVersion={version}",
            f"/DFileVersion={numeric}",
            *model_args,
            str(ROOT / "tools/BackdropCraft.iss"),
        ],
        check=True,
    )
    digest = sha256(target)
    checksum.write_text(digest + "\n", encoding="ascii")
    print(f"{target}  {target.stat().st_size:,} bytes\nSHA256 {digest}")


if __name__ == "__main__":
    main()
