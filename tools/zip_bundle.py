"""Zip a finished onedir bundle into the Release asset name used by the README.

Run with the project venv: python tools/zip_bundle.py --bundle bundles/v1.0.0
Only reads the build output; nothing inside it is rewritten or deleted.
"""

import argparse
import sys
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from build_bundle import WEIGHT_SUFFIXES, project_version

ROOT = Path(__file__).resolve().parents[1]


def main() -> None:
    parser = argparse.ArgumentParser(description="Package a built bundle for a Release asset.")
    parser.add_argument(
        "--bundle", required=True, type=Path, help="build_bundle.py output directory"
    )
    args = parser.parse_args()

    app = (ROOT / args.bundle / "dist" / "BackdropCraft").resolve()
    if not (app / "BUILD-MANIFEST.json").is_file():
        raise SystemExit(f"{app} is not a finished build; run tools/build_bundle.py first.")
    target = app.parent.parent / f"BackdropCraft-{project_version()}-windows-x64.zip"
    files = 0
    with target.open("wb") as stream, zipfile.ZipFile(stream, "w", zipfile.ZIP_DEFLATED) as archive:
        for path in sorted(app.rglob("*")):
            if not path.is_file():
                continue
            if path.name.lower().endswith(WEIGHT_SUFFIXES):
                raise SystemExit(f"Refusing to ship a model weight: {path}")
            archive.write(path, Path("BackdropCraft") / path.relative_to(app))
            files += 1
    print(f"{target.name}: {files} files, {target.stat().st_size:,} bytes")


if __name__ == "__main__":
    main()
