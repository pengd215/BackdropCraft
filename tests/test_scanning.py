from __future__ import annotations

import os
import stat
import subprocess
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from uuid import UUID

import pytest

from backdropcraft import paths, scanning
from backdropcraft.errors import AppError
from backdropcraft.paths import checked_local_path, validate_roots
from backdropcraft.scanning import scan_directory


def write_file(root: Path, name: str, content: bytes = b"broken image") -> Path:
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    return path


def assert_error(code, function, *args, **kwargs):
    with pytest.raises(AppError) as caught:
        function(*args, **kwargs)
    assert caught.value.code == code
    assert caught.value.status == 422
    assert caught.value.message
    return caught.value


def make_symlink(link: Path, target: Path, *, directory: bool = False):
    try:
        link.symlink_to(target, target_is_directory=directory)
    except (OSError, NotImplementedError) as error:
        pytest.skip(f"当前环境不能创建符号链接：{error}")


@pytest.fixture(params=["symlink", "junction"])
def directory_link(tmp_path, request):
    root = tmp_path / "root"
    target = tmp_path / "outside"
    root.mkdir()
    (target / "nested").mkdir(parents=True)
    write_file(root, "own.jpg")
    write_file(target, "escape.png")
    link = root / "jump"
    if request.param == "symlink":
        make_symlink(link, target, directory=True)
    else:
        if os.name != "nt":
            pytest.skip("Windows junction 测试仅在 Windows 上运行。")
        try:
            result = subprocess.run(
                ["cmd.exe", "/d", "/c", "mklink", "/J", str(link), str(target)],
                capture_output=True,
                check=False,
            )
        except OSError as error:
            pytest.skip(f"当前环境不能创建 junction：{error}")
        if result.returncode:
            pytest.skip(f"当前环境不能创建 junction，退出码 {result.returncode}。")
        assert link.is_junction()
    try:
        yield root, target, link
    finally:
        if request.param == "junction":
            link.rmdir()  # Remove the junction itself, never its target.
        else:
            link.unlink()


def test_natural_order_root_first_counts_and_corrupt_candidates(tmp_path):
    root = tmp_path / "中文 商品 原图"
    root.mkdir()
    # Deliberately create in an order different from the manifest order.
    for name in (
        "10.jpg",
        "2.PNG",
        "1.jpeg",
        "10 目录/1.jpg",
        "2 目录/10.webp",
        "2 目录/2.bmp",
        "2 目录/1.png",
        "2 目录/1 子目录/8.jpeg",
        "1 目录/9.jpg",
    ):
        write_file(root, name)
    (root / "空 目录").mkdir()
    write_file(root, "说明.txt")
    write_file(root, "2 目录/商品.heic")

    manifest = scan_directory(root)
    expected = [
        "1.jpeg",
        "2.PNG",
        "10.jpg",
        "1 目录/9.jpg",
        "2 目录/1.png",
        "2 目录/2.bmp",
        "2 目录/10.webp",
        "2 目录/1 子目录/8.jpeg",
        "10 目录/1.jpg",
    ]
    assert [item["relative_path"] for item in manifest.items] == expected
    assert [item["sequence"] for item in manifest.items] == list(range(1, 10))
    assert len({item["scan_item_id"] for item in manifest.items}) == 9
    for item in manifest.items:
        assert UUID(item["scan_item_id"]).version == 4
        assert item["bytes"] == len(b"broken image")
        assert item["modified_at"].endswith("Z")
        assert datetime.fromisoformat(item["modified_at"]).tzinfo == UTC
    assert manifest.directories == [
        {
            "relative_path": ".",
            "parent_path": None,
            "depth": 0,
            "direct_image_count": 3,
            "subtree_image_count": 9,
        },
        {
            "relative_path": "1 目录",
            "parent_path": ".",
            "depth": 1,
            "direct_image_count": 1,
            "subtree_image_count": 1,
        },
        {
            "relative_path": "2 目录",
            "parent_path": ".",
            "depth": 1,
            "direct_image_count": 3,
            "subtree_image_count": 4,
        },
        {
            "relative_path": "2 目录/1 子目录",
            "parent_path": "2 目录",
            "depth": 2,
            "direct_image_count": 1,
            "subtree_image_count": 1,
        },
        {
            "relative_path": "10 目录",
            "parent_path": ".",
            "depth": 1,
            "direct_image_count": 1,
            "subtree_image_count": 1,
        },
        {
            "relative_path": "空 目录",
            "parent_path": ".",
            "depth": 1,
            "direct_image_count": 0,
            "subtree_image_count": 0,
        },
    ]
    assert manifest.ignored_non_images == 2
    assert manifest.skipped_links == 0


def test_natural_ties_have_stable_path_secondary_key(tmp_path):
    for name in ("2.jpg", "001.jpg", "01.jpg", "1.jpg", "10.jpg"):
        write_file(tmp_path, name)
    for name in ("1 folder", "01 folder"):
        write_file(tmp_path, f"{name}/1.jpg")
    manifest = scan_directory(tmp_path)
    assert [item["relative_path"] for item in manifest.items] == [
        "001.jpg",
        "01.jpg",
        "1.jpg",
        "2.jpg",
        "10.jpg",
        "01 folder/1.jpg",
        "1 folder/1.jpg",
    ]
    assert scanning._natural_key("Image2.JPG") == scanning._natural_key("image02.jpg")


def test_empty_root_and_empty_subdirectories(tmp_path):
    empty = scan_directory(tmp_path, max_candidates=0)
    assert empty.items == []
    assert empty.directories == [
        {
            "relative_path": ".",
            "parent_path": None,
            "depth": 0,
            "direct_image_count": 0,
            "subtree_image_count": 0,
        }
    ]
    (tmp_path / "empty" / "nested").mkdir(parents=True)
    nested = scan_directory(tmp_path)
    assert [entry["relative_path"] for entry in nested.directories] == [
        ".",
        "empty",
        "empty/nested",
    ]
    assert all(entry["subtree_image_count"] == 0 for entry in nested.directories)
    assert nested.manifest_digest != empty.manifest_digest


def test_scan_never_reads_candidate_contents(tmp_path, monkeypatch):
    write_file(tmp_path, "corrupt.webp", b"")

    def forbidden(*args, **kwargs):
        pytest.fail("Metadata scanning must not read or decode image contents")

    monkeypatch.setattr(Path, "open", forbidden)
    manifest = scan_directory(tmp_path)
    assert manifest.items[0]["bytes"] == 0


def test_digest_is_stable_without_random_ids_and_changes_with_metadata(tmp_path):
    path = write_file(tmp_path, "1.jpg")
    first = scan_directory(tmp_path)
    second = scan_directory(tmp_path)
    assert first.manifest_digest == second.manifest_digest
    assert first.items[0]["scan_item_id"] != second.items[0]["scan_item_id"]
    assert len(first.manifest_digest) == 64
    int(first.manifest_digest, 16)

    info = path.stat()
    os.utime(path, ns=(info.st_atime_ns, info.st_mtime_ns + 2_000_000_000))
    changed_time = scan_directory(tmp_path)
    assert changed_time.manifest_digest != first.manifest_digest
    assert changed_time.items[0]["modified_at"] != first.items[0]["modified_at"]
    path.write_bytes(b"different size")
    os.utime(path, ns=(info.st_atime_ns, info.st_mtime_ns + 2_000_000_000))
    changed_size = scan_directory(tmp_path)
    assert changed_size.manifest_digest != changed_time.manifest_digest
    path.rename(tmp_path / "renamed.jpg")
    assert scan_directory(tmp_path).manifest_digest != changed_size.manifest_digest


def test_digest_does_not_include_absolute_root(tmp_path):
    for root in (tmp_path / "one", tmp_path / "two"):
        file = write_file(root, "子目录/1.jpg")
        os.utime(file, ns=(1_700_000_000_000_000_000, 1_700_000_000_000_000_000))
    assert (
        scan_directory(tmp_path / "one").manifest_digest
        == scan_directory(tmp_path / "two").manifest_digest
    )


@pytest.mark.parametrize(
    "value",
    [
        "",
        ".",
        "relative/file.jpg",
        "../secret.jpg",
        r"C:relative.jpg",
        r"\rooted_without_drive",
        r"\\server\share\image.jpg",
        "//server/share/image.jpg",
        r"\\?\C:\image.jpg",
        r"\\.\C:\image.jpg",
        r"\??\C:\image.jpg",
        "//?/UNC/server/share",
        r"C:\image.jpg:secret",
        r"C:\folder:name\image.jpg",
        "/local/name:stream",
        "a\x00b",
        None,
        123,
    ],
)
@pytest.mark.parametrize("must_exist", [True, False])
def test_rejects_unsafe_path_spellings(value, must_exist):
    assert_error("UNSAFE_PATH", checked_local_path, value, must_exist=must_exist)


@pytest.mark.parametrize("suffix", ["/../secret.jpg", "/child/../../secret.jpg", r"\..\secret.jpg"])
def test_rejects_traversal_before_normalizing(tmp_path, suffix):
    assert_error("UNSAFE_PATH", checked_local_path, str(tmp_path) + suffix, must_exist=False)
    assert_error("UNSAFE_PATH", scan_directory, str(tmp_path) + suffix)


@pytest.mark.skipif(os.name != "nt", reason="Windows 设备名和路径别名规则。")
@pytest.mark.parametrize(
    "name", ["CON", "NUL.jpg", "COM1", "LPT9.txt", "folder.", "folder ", ".. "]
)
def test_rejects_windows_device_names_and_aliases(tmp_path, name):
    assert_error("UNSAFE_PATH", checked_local_path, str(tmp_path / name), must_exist=False)


def test_checked_path_normalizes_but_does_not_create(tmp_path):
    source = tmp_path / "中文 空格"
    source.mkdir()
    assert checked_local_path(str(source) + "/./") == source
    assert checked_local_path(write_file(source, "input.jpg")) == source / "input.jpg"
    missing = source / "not yet" / "output"
    assert_error("PATH_NOT_FOUND", checked_local_path, missing)
    assert checked_local_path(missing, must_exist=False) == missing
    assert not (source / "not yet").exists()
    file = write_file(source, "file")
    assert_error("UNSAFE_PATH", checked_local_path, file / "child", must_exist=False)


def test_ancestor_lstat_is_top_down_without_resolve(tmp_path, monkeypatch):
    calls = []
    original = Path.lstat

    def traced(path, *args, **kwargs):
        calls.append(path)
        return original(path, *args, **kwargs)

    def no_resolve(*args, **kwargs):
        pytest.fail("Path.resolve would conceal a redirect")

    monkeypatch.setattr(Path, "lstat", traced)
    monkeypatch.setattr(Path, "resolve", no_resolve)
    assert checked_local_path(tmp_path) == tmp_path
    assert calls == [*reversed(tmp_path.parents), tmp_path]


def test_directory_links_are_skipped_without_counting_as_non_images(directory_link):
    root, target, link = directory_link
    manifest = scan_directory(root)
    assert [item["relative_path"] for item in manifest.items] == ["own.jpg"]
    assert [directory["relative_path"] for directory in manifest.directories] == ["."]
    assert manifest.ignored_non_images == 0
    assert manifest.skipped_links == 1
    assert (target / "escape.png").exists()
    assert link.exists()


def test_root_and_ancestor_links_are_rejected(directory_link):
    root, target, link = directory_link
    for path in (link, link / "nested", link / "escape.png"):
        assert_error("UNSAFE_PATH", checked_local_path, path)
    assert_error("UNSAFE_PATH", checked_local_path, link / "missing", must_exist=False)
    assert_error("UNSAFE_PATH", scan_directory, link)
    assert_error("UNSAFE_PATH", scan_directory, link / "nested")
    assert_error("UNSAFE_PATH", validate_roots, root, link / "missing")
    assert (target / "escape.png").exists()


def test_file_and_broken_links_are_skipped(tmp_path):
    root = tmp_path / "root"
    root.mkdir()
    target = write_file(tmp_path, "outside.jpg")
    for name, destination in (
        ("linked.jpg", target),
        ("linked.txt", target),
        ("broken.png", tmp_path / "missing"),
    ):
        make_symlink(root / name, destination)
    manifest = scan_directory(root)
    assert manifest.items == []
    assert manifest.skipped_links == 3
    assert manifest.ignored_non_images == 0
    assert_error("UNSAFE_PATH", checked_local_path, root / "broken.png", must_exist=False)


@pytest.mark.parametrize("mode", [stat.S_IFDIR, stat.S_IFREG])
def test_all_reparse_points_are_blocked_and_skipped(tmp_path, monkeypatch, mode):
    path = write_file(tmp_path, "reparse.jpg")
    original = Path.lstat

    def fake_lstat(value, *args, **kwargs):
        if value == path:
            return SimpleNamespace(st_mode=mode, st_file_attributes=0x400)
        return original(value, *args, **kwargs)

    monkeypatch.setattr(Path, "lstat", fake_lstat)
    assert_error("UNSAFE_PATH", checked_local_path, path)
    manifest = scan_directory(tmp_path)
    assert manifest.items == []
    assert manifest.skipped_links == 1
    assert manifest.ignored_non_images == 0


def test_validate_roots_rejects_overlap_and_accepts_adjacent_names(tmp_path):
    source = tmp_path / "a"
    source.mkdir()
    (source / "child").mkdir()
    for destination in (source, source / "child", source / "missing", tmp_path):
        assert_error("UNSAFE_PATH", validate_roots, source, destination)
    assert_error("UNSAFE_PATH", validate_roots, source / "child", source)
    destination = tmp_path / "abc" / "new"
    assert validate_roots(source, destination) == (source, destination)
    assert not destination.parent.exists()
    existing = tmp_path / "existing"
    existing.mkdir()
    assert validate_roots(source, existing) == (source, existing)
    file = write_file(tmp_path, "file.jpg")
    assert_error("UNSAFE_PATH", validate_roots, file, existing)
    assert_error("UNSAFE_PATH", validate_roots, source, file)
    assert_error("PATH_NOT_FOUND", validate_roots, tmp_path / "missing", existing)


def test_root_overlap_obeys_platform_case_rules(tmp_path):
    source = tmp_path / "Photos"
    source.mkdir()
    destination = tmp_path / "photos"
    if os.path.normcase("Photos") == os.path.normcase("photos"):
        assert_error("UNSAFE_PATH", validate_roots, source, destination)
        assert_error("UNSAFE_PATH", validate_roots, source, destination / "new")
    else:
        assert validate_roots(source, destination) == (source, destination)


@pytest.mark.skipif(os.name != "nt", reason="Windows short-path aliases")
def test_root_overlap_rejects_windows_short_path_alias(tmp_path):
    import ctypes

    source = tmp_path / "Long product directory"
    source.mkdir()
    short_path = ctypes.WinDLL("kernel32", use_last_error=True).GetShortPathNameW
    short_path.argtypes = [ctypes.c_wchar_p, ctypes.c_wchar_p, ctypes.c_uint]
    short_path.restype = ctypes.c_uint
    buffer = ctypes.create_unicode_buffer(32768)
    assert short_path(str(source), buffer, len(buffer))
    alias = Path(buffer.value)
    assert_error("UNSAFE_PATH", validate_roots, source, alias)
    assert_error("UNSAFE_PATH", validate_roots, source, alias / "new")
    assert_error("UNSAFE_PATH", validate_roots, alias, source / "new")


def test_scan_root_must_be_an_existing_directory(tmp_path):
    assert_error("PATH_NOT_FOUND", scan_directory, tmp_path / "missing")
    assert_error("UNSAFE_PATH", scan_directory, write_file(tmp_path, "file.jpg"))


def test_candidate_limit_is_inclusive_and_global(tmp_path):
    write_file(tmp_path, "1.jpg")
    write_file(tmp_path, "sub/2.jpg")
    assert len(scan_directory(tmp_path, max_candidates=2).items) == 2
    assert_error("SCAN_LIMIT_EXCEEDED", scan_directory, tmp_path, max_candidates=1)
    assert_error("SCAN_LIMIT_EXCEEDED", scan_directory, tmp_path, max_candidates=0)


@pytest.mark.parametrize("limit", [-1, 2001, True, 1.5, "2", None])
def test_invalid_or_excessive_candidate_limit(tmp_path, limit):
    assert_error("SCAN_LIMIT_EXCEEDED", scan_directory, tmp_path, max_candidates=limit)


def test_default_candidate_limit_is_2000(tmp_path, monkeypatch):
    real_stat = write_file(tmp_path, "template.jpg").lstat()
    directory_stat = tmp_path.lstat()

    class Entries:
        def __enter__(self):
            return (SimpleNamespace(name=f"{index}.jpg") for index in range(2001))

        def __exit__(self, *args):
            return False

    monkeypatch.setattr(
        Path, "lstat", lambda path: real_stat if path.suffix == ".jpg" else directory_stat
    )
    monkeypatch.setattr(scanning.os, "scandir", lambda path: Entries())
    assert_error("SCAN_LIMIT_EXCEEDED", scan_directory, tmp_path)


def test_directory_and_total_entry_limits(tmp_path, monkeypatch):
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    monkeypatch.setattr(scanning, "MAX_DIRECTORIES", 3)
    assert len(scan_directory(tmp_path).directories) == 3
    monkeypatch.setattr(scanning, "MAX_DIRECTORIES", 2)
    assert_error("SCAN_LIMIT_EXCEEDED", scan_directory, tmp_path)
    monkeypatch.setattr(scanning, "MAX_DIRECTORIES", 3)
    write_file(tmp_path, "ignored.txt")
    monkeypatch.setattr(scanning, "MAX_ENTRIES", 3)
    assert scan_directory(tmp_path).ignored_non_images == 1
    monkeypatch.setattr(scanning, "MAX_ENTRIES", 2)
    assert_error("SCAN_LIMIT_EXCEEDED", scan_directory, tmp_path)


@pytest.mark.parametrize("where", ["root", "child"])
def test_unreadable_directory_is_incomplete(tmp_path, monkeypatch, where):
    child = tmp_path / "child"
    child.mkdir()
    blocked = tmp_path if where == "root" else child
    original = os.scandir

    def fail(path):
        if Path(path) == blocked:
            raise PermissionError("internal-sensitive-location")
        return original(path)

    monkeypatch.setattr(scanning.os, "scandir", fail)
    error = assert_error("SCAN_INCOMPLETE", scan_directory, tmp_path)
    assert "internal-sensitive-location" not in error.message
    assert error.__suppress_context__


def test_enumeration_failure_does_not_return_partial_manifest(tmp_path, monkeypatch):
    write_file(tmp_path, "1.jpg")

    class FailedEntries:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def __iter__(self):
            yield SimpleNamespace(name="1.jpg")
            raise OSError("enumeration failed")

    monkeypatch.setattr(scanning.os, "scandir", lambda path: FailedEntries())
    assert_error("SCAN_INCOMPLETE", scan_directory, tmp_path)


@pytest.mark.parametrize("failure", [PermissionError, FileNotFoundError, OSError])
@pytest.mark.parametrize("on_call", [1, 2])
def test_file_lstat_errors_on_discovery_or_recheck_fail_scan(
    tmp_path, monkeypatch, failure, on_call
):
    file = write_file(tmp_path, "1.jpg")
    original = Path.lstat
    calls = 0

    def fail(path, *args, **kwargs):
        nonlocal calls
        if path == file:
            calls += 1
            if calls == on_call:
                raise failure("internal filesystem failure")
        return original(path, *args, **kwargs)

    monkeypatch.setattr(Path, "lstat", fail)
    error = assert_error("SCAN_INCOMPLETE", scan_directory, tmp_path)
    assert calls == on_call
    assert "internal filesystem failure" not in error.message


def test_file_replaced_with_link_is_skipped_on_recheck(tmp_path, monkeypatch):
    file = write_file(tmp_path, "1.jpg")
    original = Path.lstat
    calls = 0

    def changed(path, *args, **kwargs):
        nonlocal calls
        if path == file:
            calls += 1
            if calls == 2:
                return SimpleNamespace(st_mode=stat.S_IFLNK, st_file_attributes=0)
        return original(path, *args, **kwargs)

    monkeypatch.setattr(Path, "lstat", changed)
    manifest = scan_directory(tmp_path)
    assert calls == 2
    assert manifest.items == []
    assert manifest.skipped_links == 1
    assert manifest.directories[0]["subtree_image_count"] == 0


def test_path_lstat_permission_errors_are_sanitized(tmp_path, monkeypatch):
    original = Path.lstat

    def fail(path, *args, **kwargs):
        if path == tmp_path:
            raise PermissionError("secret location")
        return original(path, *args, **kwargs)

    monkeypatch.setattr(Path, "lstat", fail)
    error = assert_error("UNSAFE_PATH", checked_local_path, tmp_path)
    assert "secret location" not in error.message
    assert error.__suppress_context__
    assert_error("SCAN_INCOMPLETE", scan_directory, tmp_path)


def test_validate_roots_unreadable_input(tmp_path, monkeypatch):
    source = tmp_path / "source"
    source.mkdir()
    monkeypatch.setattr(paths.os, "access", lambda *args: False)
    assert_error("UNSAFE_PATH", validate_roots, source, tmp_path / "out")


def test_iterative_traversal_handles_more_than_recursion_limit(tmp_path, monkeypatch):
    # A virtual filesystem avoids OS path-length limits while testing deep traversal.
    depth = 1050
    file_info = write_file(tmp_path, "template.jpg").lstat()
    directory_info = tmp_path.lstat()

    class Entries:
        def __init__(self, name):
            self.name = name

        def __enter__(self):
            return iter([SimpleNamespace(name=self.name)])

        def __exit__(self, *args):
            return False

    def entries(path):
        level = len(path.relative_to(tmp_path).parts)
        return Entries("1.png" if level == depth else "d")

    monkeypatch.setattr(scanning, "_check_ancestors", lambda *args, **kwargs: directory_info)
    monkeypatch.setattr(
        Path, "lstat", lambda path: file_info if path.suffix == ".png" else directory_info
    )
    monkeypatch.setattr(scanning.os, "scandir", entries)
    manifest = scan_directory(tmp_path)
    assert len(manifest.directories) == depth + 1
    assert manifest.directories[-1]["depth"] == depth
    assert manifest.directories[0]["subtree_image_count"] == 1
    assert len(manifest.items) == 1
