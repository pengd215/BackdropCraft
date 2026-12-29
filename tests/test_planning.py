from __future__ import annotations

import hashlib
import json
import os
import stat
from copy import deepcopy
from dataclasses import replace
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace

import pytest
from PIL import Image

from backdropcraft import planning
from backdropcraft.config import Settings
from backdropcraft.errors import AppError
from backdropcraft.images import LAYOUT_PROFILE
from backdropcraft.scanning import scan_directory


def image_bytes(size=(9, 5), color=(31, 72, 91, 255), *, orientation=None):
    with Image.new("RGBA", size, color) as image:
        stream = BytesIO()
        options = {}
        if orientation is not None:
            exif = Image.Exif()
            exif[274] = orientation
            options["exif"] = exif
        image.save(stream, format="PNG", **options)
        return stream.getvalue()


def put(root, name, content=None):
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(image_bytes() if content is None else content)
    return path


@pytest.fixture
def env(tmp_path):
    root = tmp_path / "原始 商品"
    root.mkdir()
    state = SimpleNamespace(
        root=root,
        out=tmp_path / "成品" / "new",
        settings=Settings(tmp_path / "private-data"),
        resources={},
        contents={},
        reads=[],
        runtime={
            "model_ready": True,
            "worker_ready": True,
            "model_id": "test-only-model",
            "model_digest": "c" * 64,
            "pipeline_version": "test-only-v1",
            "blocking_reasons": [],
        },
    )
    state.payload = {
        "source": {"kind": "folder", "scan_id": "scn_fixture"},
        "output_root": str(state.out),
        "material_mode": "uniform",
        "globals": {
            "background": {"kind": "solid", "color": "#FFFFFF"},
            "logo": None,
            "watermark": None,
        },
        "overrides": [],
        "ratio": "original",
        "output_format": "png",
        "skip_policy": "never",
        "expected_capabilities_revision": 1,
    }

    def read(resource_id):
        state.reads.append(resource_id)
        return state.contents[resource_id]

    state.read = read
    return state


def resource(env, resource_id, *, role=None, content=None, name="image.png", identity=None):
    content = image_bytes() if content is None else content
    metadata = {
        "asset_id" if role else "upload_id": resource_id,
        "original_name": name,
        "format": "png",
        "bytes": len(content),
        "width": 9,
        "height": 5,
        "content_sha256": hashlib.sha256(content).hexdigest(),
        "thumbnail_media_id": "med_fixture",
        "expires_at": "2099-01-01T00:00:00Z",
    }
    if role:
        metadata.update(role=role, has_alpha=False, created_at="2026-12-01T00:00:00Z")
    if identity:
        metadata["source_identity"] = {"device": identity.st_dev, "inode": identity.st_ino}
    env.resources[resource_id] = metadata
    env.contents[resource_id] = content
    return metadata


def build(env, manifest=None, **kwargs):
    folder = env.payload["source"]["kind"] == "folder"
    return planning.build_plan(
        env.payload,
        settings=env.settings,
        scan=(manifest if manifest is not None else scan_directory(env.root)) if folder else None,
        input_root=str(env.root) if folder else None,
        resources=env.resources,
        read_resource=env.read,
        runtime=env.runtime,
        **kwargs,
    )


def issues(result, code=None, severity=None):
    return [
        issue
        for issue in result["issues"]
        if (code is None or issue["code"] == code)
        and (severity is None or issue["severity"] == severity)
    ]


def test_independent_inheritance_exact_paths_and_detached_snapshots(env):
    for name in ("root.png", "女装/a.png", "女装/活动/b.png", "女装相似/c.png"):
        put(env.root, name)
    (env.root / "empty").mkdir()
    transparent = image_bytes(color=(9, 8, 7, 128))
    resource(env, "ast_logo", role="logo", content=transparent)
    resource(env, "ast_watermark", role="watermark", content=transparent)
    env.payload["material_mode"] = "per_directory"
    env.payload["globals"].update(
        logo={"asset_id": "ast_logo"}, watermark={"asset_id": "ast_watermark"}
    )
    env.payload["overrides"] = [
        {
            "relative_path": "女装",
            "background": {"mode": "set", "value": {"kind": "solid", "color": "#112233"}},
            "logo": {"mode": "none"},
        },
        {"relative_path": "女装/活动", "watermark": {"mode": "none"}},
    ]
    manifest = scan_directory(env.root)
    original = deepcopy((env.payload, env.resources, manifest))
    result = build(env, manifest)
    assert not issues(result)
    dirs = {entry["relative_path"]: entry for entry in result["directories"]}
    assert dirs["女装/活动"]["effective"] == {
        "background": {"kind": "solid", "color": "#112233"},
        "logo": None,
        "watermark": None,
    }
    assert dirs["女装/活动"]["inherited_from"] == {
        "background": "女装",
        "logo": "女装",
        "watermark": "女装/活动",
    }
    assert dirs["女装相似"]["effective"] == env.payload["globals"]
    assert dirs["."]["subtree_item_count"] == 4
    assert dirs["女装"]["subtree_item_count"] == 2
    assert dirs["empty"]["subtree_item_count"] == 0
    assert result["summary"]["directory_count"] == 5
    assert (env.payload, env.resources, manifest) == original
    root_item = next(item for item in result["items"] if item["relative_path"] == "root.png")
    root_item["effective"]["background"]["color"] = "#000000"
    assert dirs["."]["effective"] == env.payload["globals"]
    assert dirs["女装相似"]["effective"] == env.payload["globals"]
    assert not env.out.parent.exists()
    assert not env.settings.data_dir.exists()


def test_excludes_all_referenced_asset_hashes_but_never_upload_metadata(env):
    asset = image_bytes(color=(12, 23, 34, 128))
    product = image_bytes(color=(91, 82, 73, 255))
    put(env.root, "素材/background.png", asset)
    put(env.root, "copy.jpg", asset)
    put(env.root, "商品/product.png", product)
    resource(env, "ast_bg", role="background", content=asset)
    resource(env, "upl_product", content=product, identity=(env.root / "商品/product.png").stat())
    env.payload["globals"]["background"] = {"kind": "image", "asset_id": "ast_bg"}
    result = build(env)
    assert env.reads == ["ast_bg"]
    assert [item["relative_path"] for item in result["items"]] == ["商品/product.png"]
    assert len(issues(result, "ASSET_EXCLUDED", "info")) == 2
    assert result["summary"] == {
        "candidate_count": 3,
        "excluded_asset_count": 2,
        "total_items": 1,
        "will_process": 1,
        "will_skip": 0,
        "preflight_failed_items": 0,
        "directory_count": 3,
    }
    dirs = {entry["relative_path"]: entry for entry in result["directories"]}
    assert dirs["素材"]["direct_item_count"] == dirs["素材"]["subtree_item_count"] == 0
    assert dirs["."]["subtree_item_count"] == 1
    assert result["items"][0]["sequence"] == 1
    assert not issues(result, severity="blocking")


def test_import_identity_exclusion_works_when_original_bytes_changed(env, monkeypatch):
    asset_path = put(env.root, "logo.png", image_bytes(color=(1, 2, 3, 128)))
    saved = asset_path.read_bytes()
    metadata = resource(env, "ast_logo", role="logo", content=saved, identity=asset_path.stat())
    asset_path.write_bytes(b"no longer an image")
    put(env.root, "product.png")
    env.payload["globals"]["logo"] = {"asset_id": "ast_logo"}
    original = planning.read_import

    def read(path, limit):
        assert Path(path) != asset_path  # Identity exclusion needs no content read/decode.
        return original(path, limit)

    monkeypatch.setattr(planning, "read_import", read)
    result = build(env)
    assert result["summary"]["excluded_asset_count"] == 1
    assert [item["relative_path"] for item in result["items"]] == ["product.png"]
    assert result["snapshot"]["assets"] == [
        {
            "asset_id": "ast_logo",
            "role": "logo",
            "content_sha256": metadata["content_sha256"],
        }
    ]
    assert not issues(result, severity="blocking")


def test_hard_link_asset_identity_is_excluded(env):
    source = put(env.root, "logo.png")
    try:
        os.link(source, env.root / "same-inode.png")
    except OSError:
        pytest.skip("当前文件系统不支持硬链接。")
    resource(
        env,
        "ast_logo",
        role="logo",
        content=image_bytes(color=(1, 2, 3, 128)),
        identity=source.stat(),
    )
    env.payload["globals"]["logo"] = {"asset_id": "ast_logo"}
    result = build(env)
    assert result["summary"]["excluded_asset_count"] == 2
    assert result["items"] == []
    assert issues(result, "NO_PROCESSABLE_IMAGES", "blocking")
    assert not issues(result, "OPAQUE_OVERLAY")


@pytest.mark.parametrize("failure", ["broken", "bytes", "input_pixels", "output_pixels"])
def test_bad_candidates_are_retained_with_real_preflight_errors(env, failure):
    data = b"corrupt content" if failure == "broken" else image_bytes(size=(7, 13))
    put(env.root, "bad.jpg", data)
    expected = "INVALID_IMAGE"
    if failure == "bytes":
        env.settings = replace(env.settings, upload_bytes=8)
        expected = "UPLOAD_TOO_LARGE"
    elif failure == "input_pixels":
        env.settings = replace(env.settings, input_pixels=20)
        expected = "PIXEL_LIMIT_EXCEEDED"
    elif failure == "output_pixels":
        env.payload["ratio"] = "4:3"
        env.settings = replace(env.settings, output_pixels=100)
        expected = "PIXEL_LIMIT_EXCEEDED"
    result = build(env)
    item = result["items"][0]
    assert item["preflight_error"]["code"] == expected
    assert set(item["preflight_error"]) == {"code", "message", "request_id", "retryable", "details"}
    assert result["summary"]["preflight_failed_items"] == 1
    assert result["summary"]["total_items"] == result["summary"]["will_process"] == 1
    assert not issues(result, severity="blocking")
    assert issues(result, expected, "warning")
    assert item["content_sha256"] == (
        None if failure == "bytes" else hashlib.sha256(data).hexdigest()
    )
    if failure == "output_pixels":
        assert (item["width"], item["height"]) == (7, 13)
    assert item["output_width"] is None
    assert item["output_height"] is None


@pytest.mark.parametrize(
    "ratio, expected", [("original", (9, 5)), ("1:1", (9, 9)), ("4:3", (12, 9))]
)
def test_exif_corrected_dimensions_canvas_and_images_are_released(
    env, monkeypatch, ratio, expected
):
    data = image_bytes(size=(5, 9), orientation=6)
    put(env.root, "rotated.jpg", data)
    env.payload["ratio"] = ratio
    decoded_images = []
    decode = planning.decode_image

    def tracked(*args):
        decoded = decode(*args)
        decoded_images.append(decoded.image)
        return decoded

    monkeypatch.setattr(planning, "decode_image", tracked)
    manifest = scan_directory(env.root)
    result = build(env, manifest)
    item = result["items"][0]
    assert item["scan_item_id"] == manifest.items[0]["scan_item_id"]
    assert (item["width"], item["height"]) == (9, 5)
    assert (item["output_width"], item["output_height"]) == expected
    assert item["content_sha256"] == hashlib.sha256(data).hexdigest()
    assert item["output_relative_path"] == "rotated.jpg.png"
    assert item["preflight_error"] is None
    for image in decoded_images:
        with pytest.raises(ValueError):
            image.getpixel((0, 0))
    json.dumps(result)  # No bytes, RGBA or filesystem objects retained.


def test_single_uses_clean_upload_name_content_not_metadata_dimensions(env):
    data = image_bytes(size=(5, 9), orientation=6)
    resource(env, "upl_product", content=data, name=r"C:\private\..\商品:*.jpg")
    env.payload["source"] = {"kind": "single", "upload_id": "upl_product"}
    result = build(env)
    assert env.reads == ["upl_product"]
    item = result["items"][0]
    assert item["relative_path"] == "商品.jpg"
    assert item["output_relative_path"] == "商品.jpg.png"
    assert item["content_sha256"] == hashlib.sha256(data).hexdigest()
    assert item["scan_item_id"] is None
    assert (item["width"], item["height"]) == (9, 5)
    assert len(result["directories"]) == 1
    assert result["directories"][0]["relative_path"] == "."
    assert result["directories"][0]["subtree_item_count"] == 1
    assert result["snapshot"]["manifest_digest"] is None
    assert not issues(result)
    assert not env.out.exists()


def test_output_names_replace_one_trailing_png_suffix_instead_of_stacking(env):
    for name in ("flat.png", "UPPER.PNG", "shot.jpg"):
        put(env.root, name)
    result = build(env)
    assert not issues(result)
    assert {item["relative_path"]: item["output_relative_path"] for item in result["items"]} == {
        "flat.png": "flat.png",
        "UPPER.PNG": "UPPER.png",
        "shot.jpg": "shot.jpg.png",
    }
    assert not env.out.exists()


def test_plan_reports_reservations_held_by_earlier_jobs(env):
    for name in ("keep.png", "release.png"):
        put(env.root, name)
    seen = []

    def reservation_state(targets):
        seen.append(targets)
        return ["occupied" if target.name == "keep.png" else "stale" for target in targets]

    result = build(env, reservation_state=reservation_state)
    assert len(seen) == 1 and {target.name for target in seen[0]} == {"keep.png", "release.png"}
    assert all(target.parent == Path(env.out) for target in seen[0])
    assert {issue["relative_path"] for issue in issues(result, "OUTPUT_CONFLICT")} == {"keep.png"}
    warning = issues(result, "OUTPUT_RESERVATION_STALE")
    assert [(issue["severity"], issue["relative_path"]) for issue in warning] == [
        ("warning", "release.png")
    ]
    assert warning[0]["message"]
    assert not issues(build(env), "OUTPUT_RESERVATION_STALE")
    assert not env.out.exists()


def test_explicit_single_upload_is_not_excluded_when_identical_to_asset(env):
    data = image_bytes()
    resource(env, "upl_product", content=data)
    resource(env, "ast_logo", role="logo", content=data)
    env.payload["source"] = {"kind": "single", "upload_id": "upl_product"}
    env.payload["globals"]["logo"] = {"asset_id": "ast_logo"}
    result = build(env)
    assert result["summary"]["excluded_asset_count"] == 0
    assert result["summary"]["total_items"] == 1
    assert not issues(result, "ASSET_EXCLUDED")
    assert issues(result, "OPAQUE_OVERLAY", "warning")


def test_stopping_between_candidates_does_not_publish_partial_plan(env):
    put(env.root, "1.png")
    put(env.root, "2.png")
    calls = 0

    def stopping():
        nonlocal calls
        calls += 1
        if calls == 2:
            raise AppError("PLAN_INTERRUPTED", "Stopped", 409)

    with pytest.raises(AppError, match="Stopped"):
        planning.build_plan(
            env.payload,
            settings=env.settings,
            scan=scan_directory(env.root),
            input_root=str(env.root),
            resources=env.resources,
            read_resource=env.read,
            runtime=env.runtime,
            check_active=stopping,
        )
    assert calls == 2
    assert not env.out.exists()


@pytest.mark.parametrize("exists", ["file", "directory", "absent"])
def test_existing_outputs_never_overwritten_and_no_probe_or_mkdir(env, monkeypatch, exists):
    put(env.root, "sub/product.jpg")
    target = env.out / "sub/product.jpg.png"
    if exists == "file":
        put(env.out, "sub/product.jpg.png", b"keep exactly")
    elif exists == "directory":
        target.mkdir(parents=True)
    manifest = scan_directory(env.root)
    original_open = Path.open

    def no_writes(path, mode="r", *args, **kwargs):
        assert not any(flag in mode for flag in "wax+")
        return original_open(path, mode, *args, **kwargs)

    def forbidden(*args, **kwargs):
        pytest.fail("Plan preflight must never mkdir, reserve, write or compose")

    monkeypatch.setattr(Path, "open", no_writes)
    monkeypatch.setattr(Path, "mkdir", forbidden)
    monkeypatch.setattr(Path, "write_bytes", forbidden)
    monkeypatch.setattr(Image.Image, "save", forbidden)
    result = build(env, manifest)
    assert bool(issues(result, "OUTPUT_CONFLICT", "blocking")) == (exists != "absent")
    if exists == "file":
        assert target.read_bytes() == b"keep exactly"
    elif exists == "directory":
        assert target.is_dir()
    else:
        assert not env.out.parent.exists()


@pytest.mark.parametrize("relationship", ["same", "child", "parent"])
def test_output_root_overlap_is_blocking_but_input_still_checked(env, relationship):
    put(env.root, "bad.png", b"broken")
    env.payload["output_root"] = str(
        {
            "same": env.root,
            "child": env.root / "future",
            "parent": env.root.parent,
        }[relationship]
    )
    result = build(env)
    assert issues(result, "UNSAFE_PATH", "blocking")
    assert issues(result, "INVALID_IMAGE", "warning")
    assert not (env.root / "future").exists()


def test_existing_file_as_output_ancestor_is_unsafe(env):
    put(env.root, "sub/product.png")
    put(env.out, "sub", b"do not replace this file")
    result = build(env)
    assert issues(result, "UNSAFE_PATH", "blocking")
    assert (env.out / "sub").read_bytes() == b"do not replace this file"


@pytest.mark.parametrize("where", ["nearest_parent", "existing_child"])
def test_permission_check_uses_nearest_existing_directory_without_writing(env, monkeypatch, where):
    put(env.root, "sub/product.png")
    denied = env.out.parent.parent
    if where == "existing_child":
        denied = env.out / "sub"
        denied.mkdir(parents=True)
    calls = []
    access = os.access

    def check(path, mode):
        calls.append((Path(path), mode))
        return False if Path(path) == denied and mode & os.W_OK else access(path, mode)

    monkeypatch.setattr(planning.os, "access", check)
    result = build(env)
    assert issues(result, "OUTPUT_UNWRITABLE", "blocking")
    assert (denied, os.W_OK | os.X_OK) in calls
    assert not (env.out / "sub/product.png").exists()


def test_unwritable_safe_output_root_still_checks_existing_targets(env, monkeypatch):
    put(env.root, "product.png")
    put(env.out, "product.png", b"existing")
    access = os.access

    def denied(path, mode):
        return False if Path(path) == env.out and mode & os.W_OK else access(path, mode)

    monkeypatch.setattr(planning.os, "access", denied)
    result = build(env)
    assert issues(result, "OUTPUT_UNWRITABLE", "blocking")
    assert issues(result, "OUTPUT_CONFLICT", "blocking")


@pytest.mark.parametrize("where", ["root", "ancestor", "target"])
def test_output_links_and_reparse_points_are_rejected_even_when_dangling(env, monkeypatch, where):
    put(env.root, "sub/product.png")
    target = env.out / "sub/product.png"
    if where == "root":
        link = env.out
        env.out.parent.mkdir()
    elif where == "ancestor":
        link = env.out / "sub"
        env.out.mkdir(parents=True)
    else:
        link = target
        target.parent.mkdir(parents=True)
    lstat = Path.lstat

    def linked(path, *args, **kwargs):
        if path == link:
            return SimpleNamespace(st_mode=stat.S_IFDIR, st_file_attributes=0x400)
        return lstat(path, *args, **kwargs)

    monkeypatch.setattr(Path, "lstat", linked)
    result = build(env)
    assert issues(result, "UNSAFE_PATH", "blocking")


def test_internal_file_directory_output_collision(env):
    put(env.root, "product.jpg")
    put(env.root, "product.jpg.png/nested.png")
    result = build(env)
    assert {issue["relative_path"] for issue in issues(result, "OUTPUT_CONFLICT")} == {
        "product.jpg",
        "product.jpg.png/nested.png",
    }
    assert not env.out.exists()


def test_internal_case_collisions_follow_current_platform(env, monkeypatch):
    put(env.root, "Photo.png")
    put(env.root, "photo.png")
    manifest = scan_directory(env.root)
    insensitive = os.path.normcase("Photo.png") == os.path.normcase("photo.png")
    if insensitive:
        # A persisted/synthetic manifest must not silently alias two planned targets.
        second = deepcopy(manifest.items[0])
        second.update(relative_path="photo.png", scan_item_id="different-id", sequence=2)
        manifest.items[0]["relative_path"] = "Photo.png"
        manifest.items.append(second)
    monkeypatch.setattr(planning, "scan_directory", lambda root: manifest)
    result = build(env, manifest)
    assert bool(issues(result, "OUTPUT_CONFLICT", "blocking")) == insensitive
    assert len(result["items"]) == 2


@pytest.mark.parametrize("change", ["add", "delete", "modify", "directory"])
def test_stale_scan_is_blocking_and_never_adds_new_candidates(env, change):
    path = put(env.root, "original.png")
    manifest = scan_directory(env.root)
    if change == "add":
        put(env.root, "new.png")
    elif change == "delete":
        path.unlink()
    elif change == "modify":
        path.write_bytes(b"changed")
    else:
        (env.root / "new-empty").mkdir()
    result = build(env, manifest)
    assert issues(result, "SCAN_STALE", "blocking")
    assert [item["relative_path"] for item in result["items"]] == ["original.png"]
    assert result["snapshot"]["manifest_digest"] == manifest.manifest_digest
    assert result["summary"]["candidate_count"] == 1


def test_digest_detects_nanoseconds_hidden_by_display_timestamp(env):
    path = put(env.root, "product.png")
    info = path.stat()
    start = info.st_mtime_ns // 1000 * 1000
    os.utime(path, ns=(info.st_atime_ns, start))
    manifest = scan_directory(env.root)
    os.utime(path, ns=(info.st_atime_ns, start + 100))
    current = scan_directory(env.root)
    if current.manifest_digest == manifest.manifest_digest:
        pytest.skip("当前文件系统不能保留亚微秒时间戳。")
    assert current.items[0]["modified_at"] == manifest.items[0]["modified_at"]
    result = build(env, manifest)
    assert issues(result, "SCAN_STALE", "blocking")


@pytest.mark.parametrize("change", ["during_read", "after_earlier_read", "reported_by_reader"])
def test_source_changes_during_preflight_cannot_be_silently_accepted(env, monkeypatch, change):
    first = put(env.root, "1.png")
    put(env.root, "2.png")
    manifest = scan_directory(env.root)
    read = planning.read_import

    def changing(path, limit):
        data = read(path, limit)
        if change == "during_read" and Path(path).name == "1.png":
            first.write_bytes(b"changed during bounded read")
        elif change == "after_earlier_read" and Path(path).name == "2.png":
            info = first.stat()
            os.utime(first, ns=(info.st_atime_ns, info.st_mtime_ns + 1_000_000))
        elif change == "reported_by_reader":
            raise AppError("SOURCE_CHANGED", "do not expose private storage path")
        return data

    monkeypatch.setattr(planning, "read_import", changing)
    result = build(env, manifest)
    assert issues(result, "SCAN_STALE", "blocking")
    assert len(result["items"]) == 2
    if change != "after_earlier_read":
        assert result["items"][0]["preflight_error"]["code"] == "SCAN_STALE"
        assert result["items"][0]["content_sha256"] is None
    assert "private storage" not in json.dumps(result)


def test_replacement_during_read_with_same_size_and_mtime_still_blocks(env, monkeypatch):
    first = put(env.root, "product.png")
    manifest = scan_directory(env.root)
    read = planning.read_import

    def replacing(path, limit):
        result = read(path, limit)
        original = first.stat()
        replacement = put(env.root.parent, "replacement", result[0])
        os.utime(replacement, ns=(original.st_atime_ns, original.st_mtime_ns))
        replacement.replace(first)
        assert first.stat().st_ino != original.st_ino
        return result

    monkeypatch.setattr(planning, "read_import", replacing)
    result = build(env, manifest)
    assert scan_directory(env.root).manifest_digest == manifest.manifest_digest
    assert issues(result, "SCAN_STALE", "blocking")
    assert result["items"][0]["preflight_error"]["code"] == "SCAN_STALE"
    assert result["items"][0]["content_sha256"] is None


def test_missing_scan_root_is_stale_without_creating_it(env):
    manifest = scan_directory(env.root)
    env.root.rmdir()
    result = build(env, manifest)
    assert issues(result, "SCAN_STALE", "blocking")
    assert not env.root.exists()


def test_transient_candidate_link_report_cannot_be_only_a_warning(env, monkeypatch):
    put(env.root, "product.png")

    def linked(*args):
        raise AppError("UNSAFE_PATH", "source became a link")

    monkeypatch.setattr(planning, "read_import", linked)
    result = build(env)
    assert issues(result, "SCAN_STALE", "blocking")
    assert issues(result, "UNSAFE_PATH", "blocking")
    assert result["items"][0]["preflight_error"]["code"] == "SCAN_STALE"


def test_unreadable_individual_candidate_is_warning_and_error_text_is_sanitized(env, monkeypatch):
    put(env.root, "unreadable.png")

    def unreadable(*args):
        raise AppError(
            "INPUT_UNREADABLE",
            str(env.settings.data_dir),
            details=[
                {
                    "field": str(env.settings.data_dir),
                    "reason": "private",
                }
            ],
        )

    monkeypatch.setattr(planning, "read_import", unreadable)
    result = build(env)
    assert issues(result, "INPUT_UNREADABLE", "warning")
    assert not issues(result, severity="blocking")
    assert result["items"][0]["preflight_error"]["details"] == []
    assert "private-data" not in json.dumps(result)


def test_overall_scan_failure_blocks_instead_of_claiming_complete(env, monkeypatch):
    put(env.root, "product.png")
    manifest = scan_directory(env.root)

    def incomplete(*args):
        raise AppError("SCAN_INCOMPLETE", str(env.settings.data_dir))

    monkeypatch.setattr(planning, "scan_directory", incomplete)
    result = build(env, manifest)
    assert issues(result, "SCAN_INCOMPLETE", "blocking")
    assert result["items"][0]["preflight_error"] is not None
    assert "private-data" not in json.dumps(result)


@pytest.mark.parametrize("kind", ["changed_hash", "callback_error", "unreadable", "undecodable"])
def test_asset_local_copy_is_checked_and_corruption_blocks(env, kind):
    put(env.root, "product.png")
    original = image_bytes(color=(1, 2, 3, 128))
    resource(env, "ast_logo", role="logo", content=original if kind != "undecodable" else b"bad")
    env.payload["globals"]["logo"] = {"asset_id": "ast_logo"}
    expected = "RESOURCE_UNAVAILABLE"
    if kind == "changed_hash":
        env.contents["ast_logo"] = b"tampered registered copy"
    elif kind in {"callback_error", "unreadable"}:

        def fail(resource_id):
            if kind == "callback_error":
                raise AppError("RESOURCE_UNAVAILABLE", str(env.settings.data_dir))
            raise PermissionError(str(env.settings.data_dir))

        env.read = fail
    else:
        expected = "INVALID_IMAGE"
    result = build(env)
    assert issues(result, expected, "blocking")
    assert result["items"][0]["preflight_error"] is None
    assert "private-data" not in json.dumps(result)
    assert (
        result["snapshot"]["assets"][0]["content_sha256"]
        == env.resources["ast_logo"]["content_sha256"]
    )


@pytest.mark.parametrize("invalid", ["missing", "role", "upload"])
def test_asset_existence_and_role_are_rechecked(env, invalid):
    put(env.root, "product.png")
    env.payload["globals"]["logo"] = {"asset_id": "ast_logo"}
    if invalid == "role":
        resource(env, "ast_logo", role="background", content=image_bytes(color=(1, 2, 3, 128)))
    elif invalid == "upload":
        resource(env, "ast_logo")  # Upload bytes must not enter the material exclusion hashes.
    result = build(env)
    expected = "ASSET_ROLE_MISMATCH" if invalid == "role" else "RESOURCE_NOT_FOUND"
    assert issues(result, expected, "blocking")
    assert result["summary"]["total_items"] == 1
    assert result["summary"]["excluded_asset_count"] == 0


@pytest.mark.parametrize("usage", ["used", "overridden", "empty_directory"])
def test_opaque_warning_only_for_overlays_used_by_remaining_items(env, usage):
    put(env.root, "sub/product.png")
    (env.root / "empty").mkdir()
    resource(env, "ast_logo", role="logo", content=image_bytes(color=(99, 88, 77, 255)))
    env.payload["material_mode"] = "per_directory"
    if usage == "empty_directory":
        env.payload["overrides"] = [
            {
                "relative_path": "empty",
                "logo": {"mode": "set", "value": {"asset_id": "ast_logo"}},
            }
        ]
    else:
        env.payload["globals"]["logo"] = {"asset_id": "ast_logo"}
        if usage == "overridden":
            env.payload["overrides"] = [{"relative_path": "sub", "logo": {"mode": "none"}}]
    result = build(env)
    assert bool(issues(result, "OPAQUE_OVERLAY", "warning")) == (usage == "used")
    assert env.reads == ["ast_logo"]  # Even masked references are fixed/validated.


def test_fully_masked_but_referenced_asset_is_still_excluded(env):
    logo = image_bytes(color=(17, 18, 19, 255))
    put(env.root, "sub/product.png")
    put(env.root, "sub/logo.png", logo)
    resource(env, "ast_logo", role="logo", content=logo)
    env.payload["globals"]["logo"] = {"asset_id": "ast_logo"}
    env.payload["material_mode"] = "per_directory"
    env.payload["overrides"] = [{"relative_path": "sub", "logo": {"mode": "none"}}]
    result = build(env)
    assert result["summary"]["excluded_asset_count"] == 1
    assert [item["relative_path"] for item in result["items"]] == ["sub/product.png"]
    assert not issues(result, "OPAQUE_OVERLAY")


def test_background_never_gets_opaque_overlay_warning(env):
    put(env.root, "product.png")
    resource(env, "ast_bg", role="background", content=image_bytes(color=(99, 88, 77, 255)))
    env.payload["globals"]["background"] = {"kind": "image", "asset_id": "ast_bg"}
    assert not issues(build(env), "OPAQUE_OVERLAY")


def test_unready_runtime_does_not_short_circuit_other_checks_or_fake_readiness(env):
    put(env.root, "broken.png", b"invalid")
    put(env.out, "broken.png", b"existing")
    env.runtime.update(
        model_ready=False,
        worker_ready=False,
        model_id=None,
        model_digest=None,
        blocking_reasons=["MODEL_NOT_READY", "WORKER_NOT_READY"],
    )
    result = build(env)
    assert len(issues(result, "MODEL_NOT_READY", "blocking")) == 1
    assert len(issues(result, "WORKER_NOT_READY", "blocking")) == 1
    assert issues(result, "OUTPUT_CONFLICT", "blocking")
    assert issues(result, "INVALID_IMAGE", "warning")
    assert result["snapshot"]["model_id"] is result["snapshot"]["model_digest"] is None
    assert "status" not in result and "job_id" not in result


def test_empty_manifest_and_all_excluded_counts(env):
    empty = build(env)
    assert issues(empty, "NO_PROCESSABLE_IMAGES", "blocking")
    assert empty["summary"]["total_items"] == empty["summary"]["candidate_count"] == 0
    data = image_bytes()
    put(env.root, "material.png", data)
    resource(env, "ast_bg", role="background", content=data)
    env.payload["globals"]["background"] = {"kind": "image", "asset_id": "ast_bg"}
    excluded = build(env)
    assert issues(excluded, "NO_PROCESSABLE_IMAGES", "blocking")
    assert (
        excluded["summary"]["excluded_asset_count"] == excluded["summary"]["candidate_count"] == 1
    )
    assert excluded["summary"]["will_process"] == excluded["summary"]["will_skip"] == 0
    assert excluded["directories"][0]["subtree_item_count"] == 0


def test_summary_snapshots_stable_detached_and_json_safe(env):
    put(env.root, "product.png")
    resource(env, "ast_logo", role="logo", content=image_bytes(color=(1, 2, 3, 128)))
    env.payload["globals"]["logo"] = {"asset_id": "ast_logo"}
    first, second = build(env), build(env)
    assert first["summary"] == second["summary"]
    assert first["snapshot"] == second["snapshot"]
    assert first["snapshot"]["layout_profile"] == LAYOUT_PROFILE
    assert first["snapshot"]["layout_profile_id"] == LAYOUT_PROFILE["id"]
    assert first["snapshot"]["composition_policy"] == "expand_canvas"
    assert first["snapshot"]["model_digest"] == "c" * 64
    snapshot = deepcopy(first["snapshot"])
    env.resources["ast_logo"]["content_sha256"] = "d" * 64
    env.runtime["model_digest"] = "e" * 64
    env.payload["ratio"] = "4:3"
    assert first["snapshot"] == snapshot
    first["snapshot"]["layout_profile"]["logo"]["opacity"] = 0
    assert LAYOUT_PROFILE["logo"]["opacity"] == 1.0
    assert second["snapshot"]["layout_profile"]["logo"]["opacity"] == 1.0
    assert "private-data" not in json.dumps(first)
    assert all(
        set(issue)
        == {
            "issue_id",
            "severity",
            "scope",
            "code",
            "message",
            "relative_path",
            "field",
        }
        for issue in first["issues"]
    )


def test_invalid_override_becomes_business_issue_without_fake_effective_rules(env):
    put(env.root, "product.png")
    env.payload["material_mode"] = "per_directory"
    env.payload["overrides"] = [{"relative_path": "not-in-scan", "logo": {"mode": "none"}}]
    result = build(env)
    assert issues(result, "VALIDATION_ERROR", "blocking")
    assert result["directories"] == []
    assert result["items"][0]["effective"] is None


def test_single_missing_or_changed_registered_upload_is_blocking(env):
    env.payload["source"] = {"kind": "single", "upload_id": "upl_missing"}
    missing = build(env)
    assert issues(missing, "RESOURCE_NOT_FOUND", "blocking")
    assert missing["items"][0]["preflight_error"]["code"] == "RESOURCE_NOT_FOUND"
    resource(env, "upl_missing")
    env.contents["upl_missing"] = b"changed"
    changed = build(env)
    assert issues(changed, "RESOURCE_UNAVAILABLE", "blocking")
    assert changed["items"][0]["content_sha256"] is None


def test_capability_revision_and_unsupported_skip_are_not_silently_accepted(env):
    put(env.root, "product.png")
    env.payload.update(expected_capabilities_revision=2, skip_policy="verified_match")
    result = build(env)
    assert issues(result, "CAPABILITIES_CHANGED", "blocking")
    assert issues(result, "FEATURE_DISABLED", "blocking")
    assert result["summary"]["will_skip"] == 0


def test_unexpected_failures_propagate_for_service_failed_state(env):
    put(env.root, "product.png")
    resource(env, "ast_logo", role="logo")
    env.payload["globals"]["logo"] = {"asset_id": "ast_logo"}

    def broken_reader(resource_id):
        raise RuntimeError("service bug")

    env.read = broken_reader
    with pytest.raises(RuntimeError, match="service bug"):
        build(env)
