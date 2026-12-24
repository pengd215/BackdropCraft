"""One-off: build README-facing screenshots with local absolute paths masked.

Originals stay untouched under images/originals/; the public copies use the
repository naming rule (lowercase + underscore).
"""

import shutil
from pathlib import Path

from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parents[1]
IMAGES = ROOT / "images"
ORIGINALS = IMAGES / "originals"
PUBLIC_MAX_WIDTH = 1600

# source name -> (public name, [(x0, y0, x1, y1) as fractions of width/height])
PLAN = {
    "仪表盘.png": ("dashboard.png", []),
    "工作台背景logo水印.png": ("workbench_materials.png", []),
    "任务进度页.png": ("jobs_list.png", []),
    "任务进度_任务详情页.png": ("job_detail.png", []),
    "单图处理工作台.png": ("workbench_single.png", [(0.131, 0.235, 0.969, 0.257)]),
    "批量处理工作台.png": (
        "workbench_batch.png",
        [(0.140, 0.231, 0.483, 0.259), (0.562, 0.231, 0.968, 0.259)],
    ),
    "产品原图对照.png": (
        "product_before.png",
        [(0.777, 0.561, 0.993, 0.590), (0.777, 0.604, 0.993, 0.658)],
    ),
    "产品成图对照.png": (
        "product_after.png",
        [(0.777, 0.561, 0.993, 0.590), (0.777, 0.604, 0.993, 0.658)],
    ),
}


def main() -> None:
    ORIGINALS.mkdir(exist_ok=True)
    for source_name, (public_name, boxes) in PLAN.items():
        # Archive filenames may have a historical product prefix.
        matches = list(IMAGES.glob("*" + source_name)) or list(ORIGINALS.glob("*" + source_name))
        if len(matches) != 1:
            raise ValueError(f"Expected one screenshot ending with {source_name}")
        source = matches[0]
        with Image.open(source) as image:
            paint = image.convert("RGB")
            for x0, y0, x1, y1 in boxes:
                draw = ImageDraw.Draw(paint)
                draw.rectangle(
                    (
                        round(x0 * image.width),
                        round(y0 * image.height),
                        round(x1 * image.width),
                        round(y1 * image.height),
                    ),
                    fill=(255, 255, 255),
                )
            if paint.width > PUBLIC_MAX_WIDTH:
                ratio = PUBLIC_MAX_WIDTH / paint.width
                paint = paint.resize(
                    (PUBLIC_MAX_WIDTH, round(paint.height * ratio)), Image.Resampling.LANCZOS
                )
            # Keep the workspace without the historical navigation sidebar.
            left = round(paint.width * 182 / PUBLIC_MAX_WIDTH)
            paint = paint.crop((left, 0, paint.width, paint.height))
            paint.save(IMAGES / public_name, optimize=True)
            print(f"{'masked' if boxes else 'copied '} {public_name} {paint.size}")
        if source.parent == IMAGES and not (ORIGINALS / source.name).exists():
            shutil.move(str(source), str(ORIGINALS / source.name))


if __name__ == "__main__":
    main()
