"""Product numbering, ownership checks and confined output paths."""

from __future__ import annotations

import hashlib
import json
import os
import stat
from pathlib import Path, PurePosixPath

from .errors import AppError
from .materials import validate_relative_path
from .paths import _is_link, checked_local_path

RESULTS = "产品成图"
MARKER = ".backdropcraft-products-v1"
SIGNATURE = b"BackdropCraft local product outputs v1\n"


def managed(directory: Path) -> bool:
    try:
        marker = directory / MARKER
        info = marker.lstat()
        return (
            not _is_link(info)
            and stat.S_ISREG(info.st_mode)
            and info.st_size == len(SIGNATURE)
            and marker.read_bytes() == SIGNATURE
        )
    except OSError:
        return False


def prepare_folder(directory):
    # Never adopt a pre-existing user directory, even if it is empty.
    checked_local_path(directory.parent)
    try:
        directory.mkdir()
    except FileExistsError:
        checked_local_path(directory)
        if not managed(directory):
            raise AppError("PRODUCT_DIRECTORY_UNAVAILABLE", "不能写入来源未知的成图目录。")
    else:
        checked_local_path(directory)
        with (directory / MARKER).open("xb") as out:
            out.write(SIGNATURE)
    checked_local_path(directory)


def changed():
    return AppError("PRODUCT_MAPPING_CHANGED", "产品或编号已变化，请重新扫描并确认。", 409)


def require_root(source, destination):
    if checked_local_path(source) != checked_local_path(destination):
        raise AppError("UNSAFE_PATH", "产品模式只允许在原产品下建立专用成图目录。")


def output_name(item):
    relative = validate_relative_path(item["relative_path"])
    parts = PurePosixPath(relative).parts
    if not parts or RESULTS in parts:
        raise changed()
    product = parts[0] if len(parts) > 1 else "."
    if item["product_path"] != product:
        raise changed()
    name = parts[-1]
    if item["product_number"] is not None:
        name = f"{item['product_number']:03d}-{item['image_number']:02d}.png"
        return (PurePosixPath(product) / RESULTS / name).as_posix()
    if not name.lower().endswith(".png"):
        name += ".png"
    # Unnumbered outputs preserve any deeper folders to avoid basename collisions.
    return (PurePosixPath(product) / RESULTS / PurePosixPath(*parts[1:-1]) / name).as_posix()


def folder_for(root, item):
    if output_name(item) != item["output_relative_path"]:
        raise changed()
    return Path(root) / item["product_path"] / RESULTS


def allocate(conn, root, items, settings, *, commit=False):
    # Only submission writes the mapping, inside the queue's writer transaction.
    key = "product_numbers:" + os.path.normcase(str(root))
    saved = conn.execute("SELECT value FROM application_metadata WHERE key=?", (key,)).fetchone()
    mapping = json.loads(saved["value"]) if saved else {}
    numbered = settings.get("auto_number", True)
    next_number = max(
        settings.get("start_number", 1), 1 + max((v["id"] for v in mapping.values()), default=0)
    )
    for item in items:
        relative = item["relative_path"]
        product = relative.split("/", 1)[0] if "/" in relative else "."
        number = image = None
        if numbered:
            product_key = os.path.normcase(product)
            if product_key not in mapping:
                mapping[product_key] = {"id": next_number, "images": {}}
                next_number += 1
            entry = mapping[product_key]
            number = entry["id"]
            images = entry["images"]
            image = images.setdefault(os.path.normcase(relative), len(images) + 1)
        fields = {"product_number": number, "image_number": image, "product_path": product}
        fields["output_relative_path"] = output_name({**item, **fields})
        if commit and any(item.get(k) != v for k, v in fields.items()):
            raise changed()
        item.update(fields)
    if commit and numbered:
        conn.execute(
            "INSERT OR REPLACE INTO application_metadata VALUES (?,?)", (key, json.dumps(mapping))
        )


def file_matches(path, receipt):
    try:
        info = path.lstat()
        if (
            _is_link(info)
            or not stat.S_ISREG(info.st_mode)
            or info.st_size != receipt["bytes"]
            or {"device": info.st_dev, "inode": info.st_ino} != receipt["target_identity"]
        ):
            return False
        with path.open("rb") as stream:
            if not os.path.samestat(info, os.fstat(stream.fileno())):
                return False
            digest = hashlib.file_digest(stream, "sha256").hexdigest()
        return digest == receipt["sha256"] and os.path.samestat(info, path.lstat())
    except OSError:
        return False


def classify(conn, root, item):
    # A directory marker alone can never authorize replacing a file.
    directory = folder_for(root, item)
    try:
        checked_local_path(directory, must_exist=False)
        if directory.exists() and not managed(directory):
            return "protected", None
        target = checked_local_path(root / item["output_relative_path"], must_exist=False)
        if not target.exists():
            return "new", None
        row = conn.execute(
            """
            SELECT i.id,i.receipt,i.frozen,json_extract(j.metadata,'$.status') as status,
                   json_extract(j.metadata,'$.input_root') as root
            FROM output_reservations r JOIN job_items i ON i.id=r.item_id
            JOIN jobs j ON j.id=r.job_id WHERE r.path_key=?
        """,
            (os.path.normcase(os.path.realpath(target)),),
        ).fetchone()
        if (
            row
            and row["receipt"]
            and row["status"] not in {"queued", "running", "preparing_model", "cancelling"}
            and row["root"]
            and Path(row["root"]) == root
        ):
            old = json.loads(row["frozen"])
            receipt = json.loads(row["receipt"])
            if (
                old.get("product_path") == item["product_path"]
                and old["relative_path"] == item["relative_path"]
                and old["output_relative_path"] == item["output_relative_path"]
                and Path(receipt["target_path"]) == target
                and file_matches(target, receipt)
            ):
                return "verified", {
                    "item_id": row["id"],
                    **{k: receipt[k] for k in ("sha256", "bytes", "target_identity")},
                }
        return "protected", None
    except (OSError, AppError):
        return "protected", None


def scan_products(conn, root, manifest, settings):
    allocate(conn, root, manifest.items, settings)
    for item in manifest.items:
        item["existing"] = classify(conn, root, item)[0]


def product_summary(items):
    groups = {}
    for item in items:
        path = item["product_path"]
        group = groups.setdefault(
            path,
            {
                "path": path,
                "number": item["product_number"],
                "total": 0,
                "settled": 0,
                "failed": 0,
                "skipped": 0,
                "active": False,
            },
        )
        group["total"] += 1
        group["settled"] += int(item["status"] in {"succeeded", "failed", "skipped"})
        group["failed"] += int(item["status"] == "failed")
        group["skipped"] += int(item["status"] == "skipped")
        group["active"] |= item["status"] == "processing"
    return list(groups.values())


def validate_product_manifest(conn, scan_row, items, *, commit=False):
    scan = json.loads(scan_row["result"])
    config = json.loads(scan_row["metadata"])
    if not config.get("product_mode"):
        raise changed()
    originals = {i["scan_item_id"]: i for i in scan["items"]}
    for frozen in items:
        original = originals.get(frozen["scan_item_id"])
        if not original or any(
            original[k] != frozen.get(k)
            for k in (
                "relative_path",
                "product_path",
                "product_number",
                "image_number",
                "output_relative_path",
            )
        ):
            raise changed()
        folder_for(config["input_root"], frozen)
    if commit:
        allocate(conn, config["input_root"], scan["items"], config, commit=True)


def submission_targets(conn, root, items, action):
    skip = set()
    replacements = {}
    if any(i["existing"] == "verified" for i in items) and action not in ("skip", "replace"):
        raise AppError("OUTPUT_CONFLICT", "请选择覆盖或跳过已验证成图。", 409)
    for i in items:
        if i["existing"] == "protected" or (i["existing"] == "verified" and action == "skip"):
            skip.add(i["sequence"])
            continue
        state, previous = classify(conn, root, i)
        if state != i["existing"] or previous != i["previous"]:
            raise AppError("OUTPUT_CONFLICT", "目标已变化，请重新检查。", 409)
        if previous:
            replacements[previous["item_id"]] = os.path.normcase(
                os.path.realpath(root / i["output_relative_path"])
            )
    return skip, replacements


def release_replacements(conn, replacements):
    for item_id, key in replacements.items():
        # A failed or cancelled replacement may already have released its tentative claim.
        conn.execute(
            "DELETE FROM output_reservations WHERE item_id=? AND path_key=?", (item_id, key)
        )


def restore_previous(conn, job_id):
    # Cancelled or failed before publishing: the original receipt remains authoritative.
    for row in conn.execute(
        """SELECT frozen FROM job_items WHERE job_id=? AND receipt IS NULL
         AND intent IS NULL AND json_extract(frozen,'$.previous') IS NOT NULL""",
        (job_id,),
    ):
        old = json.loads(row["frozen"])["previous"]
        prev = conn.execute(
            "SELECT job_id,receipt FROM job_items WHERE id=?", (old["item_id"],)
        ).fetchone()
        if prev and prev["receipt"]:
            key = os.path.normcase(json.loads(prev["receipt"])["target_path"])
            conn.execute(
                "INSERT OR IGNORE INTO output_reservations VALUES (?,?,?)",
                (key, prev["job_id"], old["item_id"]),
            )
