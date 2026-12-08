from __future__ import annotations

import errno
import hashlib
import json
import os
import stat
import struct
import subprocess
import zlib
from datetime import UTC, datetime
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest
from PIL import Image, PngImagePlugin

from backdropcraft import outputs
from backdropcraft.errors import AppError
from backdropcraft.outputs import write_png_no_replace


@pytest.fixture
def job(tmp_path):
    image = Image.new("RGBA", (13, 7))
    image.putdata([(i % 256, i * 3 % 256, i * 7 % 256, i * 11 % 256) for i in range(91)])
    operation_id = uuid4().hex
    target = tmp_path / "中文 输出" / "深层" / "product.PNG"
    intents = []
    committed = []
    return SimpleNamespace(
        image=image,
        target=target,
        operation_id=operation_id,
        temp=target.with_name(f".backdropcraft-{operation_id}.tmp"),
        intents=intents,
        committed=committed,
        kwargs={
            "operation_id": operation_id,
            "record_intent": intents.append,
            "record_committed": committed.append,
        },
    )


def run(job, **kwargs):
    return write_png_no_replace(job.image, job.target, **(job.kwargs | kwargs))


def fail(code, job, **kwargs):
    with pytest.raises(AppError) as caught:
        run(job, **kwargs)
    error = caught.value
    assert error.code == code
    assert error.message
    assert any(item.get("operation_id") == job.operation_id for item in error.details)
    json.dumps(error.payload("request-id"))
    return error


def make_link(link, target, directory=False):
    try:
        link.symlink_to(target, target_is_directory=directory)
    except (OSError, NotImplementedError) as exc:
        pytest.skip(f"当前环境不能创建符号链接：{exc}")


def make_junction(link, target):
    if os.name != "nt":
        pytest.skip("仅 Windows 支持 junction 测试。")
    result = subprocess.run(
        ["cmd.exe", "/d", "/c", "mklink", "/J", str(link), str(target)],
        capture_output=True,
        check=False,
    )
    if result.returncode:
        pytest.skip(f"当前环境不能创建 junction：{result.returncode}")
    assert link.is_junction()


def raise_error(exc):
    def raise_it(*args, **kwargs):
        raise exc

    return raise_it


def assert_no_commit(job):
    assert not job.target.exists()
    assert not job.committed


def assert_evidence(job):
    assert job.target.is_file()
    assert job.temp.is_file()
    assert job.target.read_bytes() == job.temp.read_bytes()
    assert os.path.samefile(job.target, job.temp)


def test_pixels_metadata_source_receipt_and_order(job, monkeypatch):
    exif = Image.Exif()
    exif[0x010E] = "private source metadata"
    job.image.info.update(exif=exif.tobytes(), icc_profile=b"private profile", comment="secret")
    original_pixels = job.image.tobytes()
    original_info = dict(job.image.info)
    events = []
    real_fsync = outputs.os.fsync
    real_link = outputs.os.link

    def sync(fd):
        real_fsync(fd)
        events.append("fsync")

    def intent(record):
        assert not job.target.exists()
        assert job.temp.is_file()
        assert record["bytes"] == job.temp.stat().st_size
        assert record["sha256"] == hashlib.sha256(job.temp.read_bytes()).hexdigest()
        assert record["temp_identity"] == outputs._identity(job.temp.stat())
        assert "committed_at" not in record
        json.dumps(record)
        job.intents.append(record)
        events.append("intent")

    def link(source, target, **kwargs):
        assert source.parent == target.parent
        assert source == job.temp
        assert job.intents
        assert not target.exists()
        real_link(source, target, **kwargs)
        assert target.stat().st_nlink == 2
        assert os.path.samefile(source, target)
        events.append("link")

    def committed(record):
        assert_evidence(job)
        job.committed.append(record)
        events.append("committed")

    monkeypatch.setattr(outputs.os, "fsync", sync)
    monkeypatch.setattr(outputs.os, "link", link)
    before = datetime.now(UTC)
    result = run(job, record_intent=intent, record_committed=committed)
    after = datetime.now(UTC)
    assert events == ["fsync", "intent", "link", "committed"]
    assert result == job.committed[0] | {"cleanup_pending": False}
    assert set(result) == {
        "operation_id",
        "temp_path",
        "target_path",
        "temp_identity",
        "target_identity",
        "directory_identities",
        "sha256",
        "bytes",
        "width",
        "height",
        "mode",
        "format",
        "committed_at",
        "cleanup_pending",
    }
    assert result["operation_id"] == job.operation_id
    assert result["target_path"] == str(job.target)
    assert result["temp_path"] == str(job.temp)
    assert result["temp_identity"] == result["target_identity"]
    assert result["width"] == 13 and result["height"] == 7
    assert result["mode"] == "RGBA" and result["format"] == "PNG"
    assert result["committed_at"].endswith("Z")
    assert before <= datetime.fromisoformat(result["committed_at"]) <= after
    assert not job.temp.exists()
    with Image.open(job.target) as decoded:
        assert decoded.format == "PNG"
        assert decoded.mode == "RGBA"
        assert decoded.size == job.image.size
        assert decoded.tobytes() == original_pixels
        assert decoded.info == {}
    assert job.image.tobytes() == original_pixels
    assert job.image.info == original_info


@pytest.mark.parametrize(
    "value",
    [
        None,
        1,
        "",
        "../escape",
        "a" * 31,
        "a" * 33,
        "g" * 32,
        "a/" * 16,
        "a\\" * 16,
        "a" * 31 + "\x00",
        str(uuid4()),
    ],
)
def test_operation_id_validation_before_io(job, value):
    with pytest.raises(AppError) as caught:
        run(job, operation_id=value)
    assert caught.value.code == "VALIDATION_ERROR"
    assert not job.target.parent.exists()
    assert not job.intents


@pytest.mark.parametrize(
    "image", [None, "RGBA", Image.new("RGB", (2, 3)), Image.new("RGBA", (0, 2))]
)
def test_only_nonempty_rgba(job, image):
    job.image = image
    with pytest.raises(AppError) as caught:
        run(job)
    assert caught.value.code == "VALIDATION_ERROR"
    assert not job.target.parent.exists()


@pytest.mark.parametrize("callback", ["record_intent", "record_committed"])
def test_both_callbacks_required(job, callback):
    with pytest.raises(AppError) as caught:
        run(job, **{callback: None})
    assert caught.value.code == "VALIDATION_ERROR"
    assert not job.target.parent.exists()


@pytest.mark.parametrize("suffix", [".jpg", ".tmp", ""])
def test_png_target_required(job, suffix):
    job.target = job.target.with_suffix(suffix)
    fail("VALIDATION_ERROR", job)
    assert not job.target.parent.exists()


@pytest.mark.parametrize("kind", ["relative", "parent", "unc", "ads", "device"])
def test_unsafe_target_rejected_before_creation(job, kind):
    if kind == "relative":
        job.target = Path("relative.png")
    elif kind == "parent":
        job.target = job.target.parent / ".." / "unsafe.png"
    elif kind == "unc":
        job.target = Path("//server/share/out.png")
    elif kind == "ads":
        job.target = job.target.with_name("out.png:stream")
    else:
        if os.name != "nt":
            pytest.skip("Windows 设备名测试。")
        job.target = job.target.with_name("NUL.png")
    fail("UNSAFE_PATH", job)
    assert not job.intents


@pytest.mark.parametrize("kind", ["file", "directory", "symlink", "dangling", "junction"])
def test_existing_target_never_overwritten(job, tmp_path, kind):
    job.target.parent.mkdir(parents=True)
    outside = tmp_path / "outside"
    if kind == "file":
        job.target.write_bytes(b"existing user file")
    elif kind == "directory":
        job.target.mkdir()
    elif kind == "junction":
        outside.mkdir()
        make_junction(job.target, outside)
    else:
        if kind == "symlink":
            outside.write_bytes(b"linked user file")
        make_link(job.target, outside)
    try:
        before = job.target.lstat()
        error = fail("OUTPUT_CONFLICT", job)
        assert error.status == 409
        assert job.target.lstat() == before
        if kind == "file":
            assert job.target.read_bytes() == b"existing user file"
        if kind == "symlink":
            assert outside.read_bytes() == b"linked user file"
        assert not job.temp.exists()
        assert not job.intents
    finally:
        if kind == "junction":
            job.target.rmdir()


@pytest.mark.parametrize("kind", ["file", "symlink", "dangling", "junction"])
def test_unsafe_ancestor_no_mkdir_outside(job, tmp_path, kind):
    ancestor = job.target.parent.parent
    outside = tmp_path / "outside"
    if kind == "file":
        ancestor.write_bytes(b"ancestor file")
    elif kind == "junction":
        outside.mkdir()
        make_junction(ancestor, outside)
    else:
        if kind == "symlink":
            outside.mkdir()
        make_link(ancestor, outside, directory=True)
    try:
        fail("UNSAFE_PATH", job)
        if kind == "file":
            assert ancestor.read_bytes() == b"ancestor file"
        elif outside.exists():
            assert list(outside.iterdir()) == []
        assert not job.intents
    finally:
        if kind == "junction":
            ancestor.rmdir()


@pytest.mark.parametrize("where", ["target", "ancestor"])
def test_reparse_attributes_rejected(job, monkeypatch, where):
    job.target.parent.mkdir(parents=True)
    path = job.target if where == "target" else job.target.parent
    if where == "target":
        path.write_bytes(b"unknown reparse file")
    real_lstat = Path.lstat

    def lstat(self, *args, **kwargs):
        info = real_lstat(self, *args, **kwargs)
        if self == path:
            return SimpleNamespace(
                st_mode=info.st_mode,
                st_file_attributes=getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400),
            )
        return info

    monkeypatch.setattr(Path, "lstat", lstat)
    fail("OUTPUT_CONFLICT" if where == "target" else "UNSAFE_PATH", job)
    assert not job.intents


@pytest.mark.parametrize("kind", ["file", "directory", "symlink"])
def test_mkdir_race_checks_winner(job, monkeypatch, tmp_path, kind):
    ancestor = job.target.parent.parent
    outside = tmp_path / "outside"
    outside.mkdir()
    real_mkdir = Path.mkdir

    def mkdir(self, *args, **kwargs):
        if self == ancestor:
            if kind == "file":
                self.write_bytes(b"racing file")
            elif kind == "directory":
                real_mkdir(self)
            else:
                make_link(self, outside, directory=True)
        return real_mkdir(self, *args, **kwargs)

    monkeypatch.setattr(Path, "mkdir", mkdir)
    if kind == "directory":
        assert run(job)["cleanup_pending"] is False
    else:
        fail("UNSAFE_PATH", job)
        assert list(outside.iterdir()) == []


def test_last_moment_target_claim_is_atomic_conflict(job, monkeypatch):
    real_link = outputs.os.link

    def claim(source, target, **kwargs):
        assert job.intents and not target.exists()
        target.write_bytes(b"winner")
        real_link(source, target, **kwargs)

    monkeypatch.setattr(outputs.os, "link", claim)
    error = fail("OUTPUT_CONFLICT", job)
    assert error.status == 409
    assert job.target.read_bytes() == b"winner"
    assert not job.temp.exists()
    assert not job.committed


@pytest.mark.parametrize("kind", ["file", "directory", "symlink", "dangling"])
def test_temporary_name_conflict_is_not_deleted(job, tmp_path, kind):
    job.target.parent.mkdir(parents=True)
    outside = tmp_path / "outside"
    if kind == "file":
        job.temp.write_bytes(b"another operation")
    elif kind == "directory":
        job.temp.mkdir()
    else:
        if kind == "symlink":
            outside.write_bytes(b"outside")
        make_link(job.temp, outside)
    before = job.temp.lstat()
    fail("OUTPUT_TEMP_CONFLICT", job)
    assert job.temp.lstat() == before
    assert_no_commit(job)
    assert not job.intents


def test_exclusive_open_catches_temporary_name_race(job, monkeypatch):
    real_open = Path.open

    def open_file(self, mode="r", *args, **kwargs):
        if self == job.temp and mode == "xb":
            with real_open(self, "wb") as stream:
                stream.write(b"someone else's temporary file")
        return real_open(self, mode, *args, **kwargs)

    monkeypatch.setattr(Path, "open", open_file)
    fail("OUTPUT_TEMP_CONFLICT", job)
    assert job.temp.read_bytes() == b"someone else's temporary file"
    assert_no_commit(job)


@pytest.mark.parametrize("stage", ["mkdir", "open", "save", "write", "flush", "fsync", "close"])
@pytest.mark.parametrize(
    "number,code",
    [(errno.EACCES, "OUTPUT_UNWRITABLE"), (errno.ENOSPC, "DISK_FULL"), (errno.EDQUOT, "DISK_FULL")],
)
def test_precommit_io_failures_are_structured(job, monkeypatch, stage, number, code):
    error = OSError(number, "injected I/O failure")
    real_open = Path.open

    class Writer:
        def __init__(self, stream):
            self.stream = stream

        def __getattr__(self, name):
            return getattr(self.stream, name)

        def __enter__(self):
            return self

        def __exit__(self, *args):
            self.stream.__exit__(*args)
            if stage == "close":
                raise error

        def write(self, data):
            if stage == "write":
                raise error
            return self.stream.write(data)

        def flush(self):
            if stage == "flush":
                raise error
            return self.stream.flush()

    def open_file(self, mode="r", *args, **kwargs):
        if self == job.temp and mode == "xb":
            if stage == "open":
                raise error
            return Writer(real_open(self, mode, *args, **kwargs))
        return real_open(self, mode, *args, **kwargs)

    if stage == "mkdir":
        monkeypatch.setattr(Path, "mkdir", raise_error(error))
    elif stage == "save":
        monkeypatch.setattr(Image.Image, "save", raise_error(error))
    elif stage == "fsync":
        monkeypatch.setattr(outputs.os, "fsync", raise_error(error))
    else:
        monkeypatch.setattr(Path, "open", open_file)
    caught = fail(code, job)
    assert caught.details[0]["errno"] == number
    assert not job.temp.exists()
    assert not job.intents
    assert_no_commit(job)


def test_inaccessible_existing_parent_is_unwritable(job, monkeypatch):
    real_lstat = Path.lstat

    def lstat(self, *args, **kwargs):
        if self == job.target.parent.parent:
            raise PermissionError(errno.EACCES, "denied")
        return real_lstat(self, *args, **kwargs)

    monkeypatch.setattr(Path, "lstat", lstat)
    fail("OUTPUT_UNWRITABLE", job)
    assert not job.intents


@pytest.mark.parametrize(
    "kind", ["short", "truncated", "crc", "rgb", "dimensions", "exif", "icc", "oversized_ihdr"]
)
def test_saved_png_is_redecoded_and_verified(job, monkeypatch, kind):
    buffer = BytesIO()
    image = job.image.convert("RGB") if kind == "rgb" else job.image.copy()
    if kind == "dimensions":
        image = image.resize((1, 1))
    metadata = {}
    if kind == "exif":
        exif = Image.Exif()
        exif[0x010E] = "unexpected"
        metadata["exif"] = exif
    if kind == "icc":
        metadata["icc_profile"] = b"unexpected"
    image.save(buffer, "PNG", **metadata)
    data = buffer.getvalue()
    if kind == "short":
        data = b"broken"
    elif kind == "truncated":
        data = data[:-7]
    elif kind == "crc":
        data = data[:29] + bytes([data[29] ^ 0xFF]) + data[30:]
    elif kind == "oversized_ihdr":
        data = data[:16] + struct.pack(">II", 100_000, 100_000) + data[24:]
        data = data[:29] + struct.pack(">I", zlib.crc32(data[12:29])) + data[33:]
        with pytest.raises(Image.DecompressionBombError):
            Image.open(BytesIO(data))

    def save(self, stream, *args, **kwargs):
        stream.write(data)

    monkeypatch.setattr(Image.Image, "save", save)
    fail("OUTPUT_INVALID", job)
    assert not job.temp.exists()
    assert not job.intents
    assert_no_commit(job)


@pytest.mark.parametrize(
    "exc",
    [
        OSError("decode failed"),
        ValueError("bad PNG"),
        SyntaxError("bad chunk"),
        EOFError(),
        struct.error("bad data"),
        Image.DecompressionBombError("oversized PNG"),
    ],
)
@pytest.mark.parametrize("with_expected", [False, True])
def test_decode_exception_is_structured(job, monkeypatch, exc, with_expected):
    def inject():
        monkeypatch.setattr(outputs.Image, "open", raise_error(exc))

    def intent(record):
        job.intents.append(record)
        inject()

    if not with_expected:
        inject()
    fail("OUTPUT_CHANGED" if with_expected else "OUTPUT_INVALID", job, record_intent=intent)
    assert not job.temp.exists()
    assert len(job.intents) == int(with_expected)
    assert_no_commit(job)


@pytest.mark.parametrize("stage", ["open", "verify", "load"])
@pytest.mark.parametrize(
    "number,code", [(errno.EIO, "OUTPUT_UNWRITABLE"), (errno.ENOSPC, "DISK_FULL")]
)
def test_decode_io_errno_is_preserved(job, monkeypatch, stage, number, code):
    decoder = outputs.Image if stage == "open" else PngImagePlugin.PngImageFile
    exc = OSError(number, "decode I/O failure")
    monkeypatch.setattr(decoder, stage, raise_error(exc))
    caught = fail(code, job)
    assert caught.details[0]["errno"] == number
    assert caught.__cause__ is exc
    assert not job.temp.exists()
    assert not job.intents
    assert_no_commit(job)


@pytest.mark.parametrize("with_expected", [False, True])
def test_inspection_returns_verified_fingerprint_not_later_path_state(
    job, monkeypatch, with_expected
):
    job.target.parent.mkdir(parents=True)
    job.image.save(job.temp, "PNG")
    before = job.temp.stat()
    data = job.temp.read_bytes()
    expected = {"sha256": hashlib.sha256(data).hexdigest(), "bytes": len(data)}
    real_owned_info = outputs._owned_info
    checks = 0

    def owned_info(*args, **kwargs):
        nonlocal checks
        info = real_owned_info(*args, **kwargs)
        checks += 1
        if checks == 2:
            # 最后一次路径校验已取样后原位改写，返回值不得重新采样并信任新内容。
            with job.temp.open("r+b") as stream:
                stream.write(b"x")
            os.utime(job.temp, ns=(before.st_atime_ns, before.st_mtime_ns + 1_000_000_000))
        return info

    monkeypatch.setattr(outputs, "_owned_info", owned_info)
    result, fingerprint = outputs._inspect_png(
        job.temp,
        outputs._identity(before),
        job.image.size,
        {},
        {},
        expected=expected if with_expected else None,
    )
    current = job.temp.stat()
    assert checks == 2
    assert result == expected
    assert fingerprint == outputs._fingerprint(before)
    assert outputs._identity(current) == outputs._identity(before)
    assert current.st_size == before.st_size
    assert fingerprint != outputs._fingerprint(current)
    assert hashlib.sha256(job.temp.read_bytes()).hexdigest() != result["sha256"]


@pytest.mark.parametrize("mismatch", ["sha256", "bytes"])
def test_expected_hash_and_read_length_checked_before_decode(job, monkeypatch, mismatch):
    job.target.parent.mkdir(parents=True)
    job.image.save(job.temp, "PNG")
    data = job.temp.read_bytes()
    identity = outputs._identity(job.temp.stat())
    expected = {"sha256": hashlib.sha256(data[:-1]).hexdigest(), "bytes": len(data)}
    real_open = Path.open

    class Reader:
        def __init__(self, stream):
            self.stream = stream

        def __getattr__(self, name):
            return getattr(self.stream, name)

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return self.stream.__exit__(*args)

        def read(self, *args):
            chunk = self.stream.read(*args)
            # 保持 stat 长度不变，模拟哈希阶段少读一字节；摘要仍匹配，仅长度不符。
            if mismatch == "bytes" and args == (1024 * 1024,):
                return chunk[:-1]
            return chunk

    def open_file(self, mode="r", *args, **kwargs):
        stream = real_open(self, mode, *args, **kwargs)
        return Reader(stream) if self == job.temp and mode == "rb" else stream

    monkeypatch.setattr(Path, "open", open_file)
    monkeypatch.setattr(
        outputs.Image, "open", raise_error(AssertionError("must reject before decoding"))
    )
    with pytest.raises(AppError) as caught:
        outputs._inspect_png(job.temp, identity, job.image.size, {}, {}, expected=expected)
    assert caught.value.code == "OUTPUT_CHANGED"


def test_png_pixel_load_exception_is_structured(job, monkeypatch):
    monkeypatch.setattr(PngImagePlugin.PngImageFile, "load", raise_error(OSError("bad pixels")))
    fail("OUTPUT_INVALID", job)
    assert not job.temp.exists()
    assert_no_commit(job)


@pytest.mark.parametrize(
    "exc",
    [
        RuntimeError("database failed"),
        OSError(errno.ENOSPC, "full"),
        AppError("DB_ERROR", "failed"),
    ],
)
def test_intent_callback_failure_cleans_only_own_temp(job, exc):
    fail("OUTPUT_INTENT_UNRECORDED", job, record_intent=raise_error(exc))
    assert not job.temp.exists()
    assert_no_commit(job)


@pytest.mark.parametrize("raises", [False, True])
def test_replaced_temp_is_never_deleted(job, raises):
    backup = job.temp.with_suffix(".evidence")

    def intent(record):
        job.temp.rename(backup)
        job.temp.write_bytes(b"foreign replacement")
        if raises:
            raise RuntimeError("failed after replacement")

    error = fail(
        "OUTPUT_INTENT_UNRECORDED" if raises else "OUTPUT_CHANGED", job, record_intent=intent
    )
    assert job.temp.read_bytes() == b"foreign replacement"
    assert backup.is_file()
    assert error.details[-1]["cleanup_pending"] is True
    assert_no_commit(job)


def test_modified_temp_same_identity_rehashed_after_intent(job):
    def intent(record):
        before = job.temp.stat()
        Image.new("RGBA", job.image.size, "red").save(job.temp, "PNG")
        assert outputs._identity(before) == outputs._identity(job.temp.stat())

    fail("OUTPUT_CHANGED", job, record_intent=intent)
    assert not job.temp.exists()
    assert_no_commit(job)


def test_parent_replaced_after_intent_is_not_traversed_or_cleaned(job):
    moved = job.target.parent.with_name("moved-evidence")

    def intent(record):
        job.target.parent.rename(moved)
        job.target.parent.mkdir()
        job.temp.write_bytes(b"foreign replacement")

    error = fail("OUTPUT_CHANGED", job, record_intent=intent)
    assert job.temp.read_bytes() == b"foreign replacement"
    assert (moved / job.temp.name).is_file()
    assert error.details[-1]["cleanup_pending"] is True
    assert_no_commit(job)


@pytest.mark.parametrize("number", [errno.ENOSYS, errno.ENOTSUP, errno.EXDEV])
def test_unsupported_link_has_no_unsafe_fallback(job, monkeypatch, number):
    monkeypatch.setattr(outputs.os, "link", raise_error(OSError(number, "unsupported")))
    monkeypatch.setattr(outputs.os, "rename", raise_error(AssertionError("rename forbidden")))
    monkeypatch.setattr(outputs.os, "replace", raise_error(AssertionError("replace forbidden")))
    fail("OUTPUT_COMMIT_UNSUPPORTED", job)
    assert len(job.intents) == 1
    assert not job.temp.exists()
    assert_no_commit(job)


@pytest.mark.parametrize("number", [1, 17, 50, 120])
def test_windows_unsupported_link_errors(job, monkeypatch, number):
    error = OSError(errno.EINVAL, "Windows link unsupported")
    error.winerror = number
    monkeypatch.setattr(outputs.os, "link", raise_error(error))
    fail("OUTPUT_COMMIT_UNSUPPORTED", job)
    assert not job.temp.exists()
    assert_no_commit(job)


def test_link_not_implemented(job, monkeypatch):
    monkeypatch.setattr(outputs.os, "link", raise_error(NotImplementedError()))
    fail("OUTPUT_COMMIT_UNSUPPORTED", job)
    assert not job.temp.exists()
    assert_no_commit(job)


@pytest.mark.parametrize(
    "number,code", [(errno.EACCES, "OUTPUT_UNWRITABLE"), (errno.ENOSPC, "DISK_FULL")]
)
def test_link_io_failure_before_commit(job, monkeypatch, number, code):
    monkeypatch.setattr(outputs.os, "link", raise_error(OSError(number, "failed")))
    fail(code, job)
    assert not job.temp.exists()
    assert_no_commit(job)


@pytest.mark.parametrize(
    "exc", [OSError(errno.EIO, "after syscall"), RuntimeError("after syscall")]
)
def test_link_succeeded_then_raised_preserves_evidence(job, monkeypatch, exc):
    real_link = outputs.os.link

    def link(source, target, **kwargs):
        real_link(source, target, **kwargs)
        raise exc

    monkeypatch.setattr(outputs.os, "link", link)
    error = fail("OUTPUT_COMMIT_UNRECORDED", job)
    assert_evidence(job)
    assert error.details[-1]["commit_may_exist"] is True
    assert "committed_at" not in error.details[-1]
    assert not job.committed


@pytest.mark.parametrize("kind", ["mutated", "replaced", "missing"])
def test_target_tampered_immediately_after_link_is_never_rolled_back(job, monkeypatch, kind):
    real_link = outputs.os.link

    def link(source, target, **kwargs):
        real_link(source, target, **kwargs)
        if kind != "mutated":
            target.unlink()
        if kind != "missing":
            target.write_bytes(b"external contents")

    monkeypatch.setattr(outputs.os, "link", link)
    error = fail("OUTPUT_CHANGED", job)
    assert job.temp.is_file()
    if kind != "missing":
        assert job.target.read_bytes() == b"external contents"
    else:
        assert not job.target.exists()
    assert "committed_at" in error.details[-1]
    assert not job.committed


def test_temp_swapped_at_link_boundary_preserves_both_names(job, monkeypatch):
    real_link = outputs.os.link
    backup = job.temp.with_suffix(".evidence")

    def link(source, target, **kwargs):
        source.rename(backup)
        source.write_bytes(b"foreign temp")
        real_link(source, target, **kwargs)

    monkeypatch.setattr(outputs.os, "link", link)
    fail("OUTPUT_CHANGED", job)
    assert job.temp.read_bytes() == b"foreign temp"
    assert job.target.read_bytes() == b"foreign temp"
    assert backup.is_file()
    assert not job.committed


@pytest.mark.parametrize(
    "exc",
    [
        RuntimeError("database failed"),
        OSError(errno.ENOSPC, "full"),
        AppError("DB_ERROR", "failed"),
    ],
)
def test_committed_callback_failure_keeps_target_and_temp(job, exc):
    seen = []

    def committed(record):
        seen.append(record)
        raise exc

    error = fail("OUTPUT_COMMIT_UNRECORDED", job, record_committed=committed)
    assert_evidence(job)
    assert error.details[-1]["committed_at"] == seen[0]["committed_at"]
    assert error.details[-1]["sha256"] == hashlib.sha256(job.target.read_bytes()).hexdigest()
    assert error.details[-1]["cleanup_pending"] is True
    assert error.details[-1]["commit_may_exist"] is True


@pytest.mark.parametrize("stage", ["post_link", "post_record"])
def test_postcommit_check_io_failure_retains_evidence(job, monkeypatch, stage):
    real_inspect = outputs._inspect_png
    target_checks = 0

    def inspect(path, *args, **kwargs):
        nonlocal target_checks
        if path == job.target:
            target_checks += 1
            if target_checks == (1 if stage == "post_link" else 2):
                raise PermissionError(errno.EACCES, "cannot verify output")
        return real_inspect(path, *args, **kwargs)

    monkeypatch.setattr(outputs, "_inspect_png", inspect)
    fail("OUTPUT_COMMIT_UNRECORDED", job)
    assert_evidence(job)
    assert len(job.committed) == (0 if stage == "post_link" else 1)


def test_receipt_mutation_by_callbacks_does_not_change_protocol(job):
    def mutate(record):
        record["sha256"] = "fake"
        record["temp_identity"]["inode"] = -1
        record["target_path"] = "fake path"
        record["committed_at"] = "fake time"

    result = run(job, record_intent=mutate, record_committed=mutate)
    assert result["sha256"] == hashlib.sha256(job.target.read_bytes()).hexdigest()
    assert result["target_path"] == str(job.target)
    assert result["temp_identity"]["inode"] == job.target.stat().st_ino
    assert result["committed_at"] != "fake time"
    assert result["cleanup_pending"] is False


def test_target_modified_in_success_callback_is_not_reported_success(job):
    def committed(record):
        job.target.write_bytes(b"external change")

    fail("OUTPUT_CHANGED", job, record_committed=committed)
    assert job.target.read_bytes() == b"external change"
    assert job.temp.is_file()


def test_cleanup_failure_after_recording_returns_success_with_pending(job, monkeypatch):
    real_unlink = Path.unlink

    def unlink(self, *args, **kwargs):
        if self == job.temp:
            raise PermissionError(errno.EACCES, "cleanup denied")
        return real_unlink(self, *args, **kwargs)

    monkeypatch.setattr(Path, "unlink", unlink)
    result = run(job)
    assert result["cleanup_pending"] is True
    assert len(job.committed) == 1
    assert result["committed_at"] == job.committed[0]["committed_at"]
    assert_evidence(job)


def test_cleanup_failure_before_commit_is_reported_without_masking_error(job, monkeypatch):
    monkeypatch.setattr(outputs.os, "fsync", raise_error(OSError(errno.ENOSPC, "full")))
    monkeypatch.setattr(Path, "unlink", raise_error(PermissionError(errno.EACCES, "denied")))
    error = fail("DISK_FULL", job)
    assert error.details[-1]["cleanup_pending"] is True
    assert job.temp.is_file()
    assert_no_commit(job)


@pytest.mark.parametrize("kind", ["replaced", "missing", "symlink"])
def test_cleanup_after_success_never_removes_replaced_name(job, tmp_path, kind):
    outside = tmp_path / "outside"
    outside.write_bytes(b"outside file")

    def committed(record):
        job.temp.unlink()
        if kind == "replaced":
            job.temp.write_bytes(b"foreign name")
        elif kind == "symlink":
            make_link(job.temp, outside)

    result = run(job, record_committed=committed)
    assert result["cleanup_pending"] is (kind != "missing")
    assert result["sha256"] == hashlib.sha256(job.target.read_bytes()).hexdigest()
    if kind == "replaced":
        assert job.temp.read_bytes() == b"foreign name"
    elif kind == "symlink":
        assert job.temp.is_symlink()
        assert outside.read_bytes() == b"outside file"
    else:
        assert not job.temp.exists()


def test_fstat_failure_cannot_authorize_deleting_unidentified_temp(job, monkeypatch):
    real_fstat = outputs.os.fstat
    failed = False

    def fstat(fd):
        nonlocal failed
        if not failed:
            failed = True
            raise OSError(errno.EIO, "cannot identify")
        return real_fstat(fd)

    monkeypatch.setattr(outputs.os, "fstat", fstat)
    error = fail("OUTPUT_UNWRITABLE", job)
    assert job.temp.is_file()
    assert error.details[-1]["cleanup_pending"] is True
    assert_no_commit(job)


@pytest.mark.parametrize("stage", ["open", "read", "seek", "close"])
def test_verification_io_errors_are_structured(job, monkeypatch, stage):
    real_open = Path.open

    class Reader:
        def __init__(self, stream):
            self.stream = stream

        def __getattr__(self, name):
            return getattr(self.stream, name)

        def __enter__(self):
            return self

        def __exit__(self, *args):
            self.stream.__exit__(*args)
            if stage == "close":
                raise OSError(errno.EIO, "read close failure")

        def read(self, *args):
            if stage == "read":
                raise OSError(errno.EIO, "read failure")
            return self.stream.read(*args)

        def seek(self, *args):
            if stage == "seek":
                raise OSError(errno.EIO, "seek failure")
            return self.stream.seek(*args)

    def open_file(self, mode="r", *args, **kwargs):
        if self == job.temp and mode == "rb":
            if stage == "open":
                raise PermissionError(errno.EACCES, "read open denied")
            return Reader(real_open(self, mode, *args, **kwargs))
        return real_open(self, mode, *args, **kwargs)

    monkeypatch.setattr(Path, "open", open_file)
    fail("OUTPUT_UNWRITABLE", job)
    assert not job.temp.exists()
    assert not job.intents
    assert_no_commit(job)


def test_retry_after_unrecorded_commit_preserves_original_evidence(job):
    fail(
        "OUTPUT_COMMIT_UNRECORDED",
        job,
        record_committed=raise_error(RuntimeError("database unavailable")),
    )
    original = job.target.read_bytes()
    original_identity = outputs._identity(job.target.stat())
    error = fail("OUTPUT_CONFLICT", job)
    assert error.status == 409
    assert_evidence(job)
    assert job.target.read_bytes() == original
    assert outputs._identity(job.target.stat()) == original_identity
    assert len(job.intents) == 1


@pytest.mark.parametrize("where", ["target", "temp"])
def test_dangling_link_is_detected_by_lstat_not_exists(job, monkeypatch, where):
    job.target.parent.mkdir(parents=True)
    path = job.target if where == "target" else job.temp
    real_lstat = Path.lstat
    real_unlink = Path.unlink

    def lstat(self, *args, **kwargs):
        if self == path:
            return SimpleNamespace(st_mode=stat.S_IFLNK, st_file_attributes=0)
        return real_lstat(self, *args, **kwargs)

    def unlink(self, *args, **kwargs):
        assert self != path
        return real_unlink(self, *args, **kwargs)

    monkeypatch.setattr(Path, "lstat", lstat)
    monkeypatch.setattr(Path, "unlink", unlink)
    assert not path.exists()
    fail("OUTPUT_CONFLICT" if where == "target" else "OUTPUT_TEMP_CONFLICT", job)
    assert not job.intents
    assert not job.committed


def test_target_claimed_during_intent_never_attempts_link(job, monkeypatch):
    def intent(record):
        job.target.mkdir()
        job.intents.append(record)

    monkeypatch.setattr(outputs.os, "link", raise_error(AssertionError("must not link")))
    fail("OUTPUT_CONFLICT", job, record_intent=intent)
    assert job.target.is_dir()
    assert not job.temp.exists()
    assert not job.committed


def test_racing_hardlink_target_still_reports_conflict_and_keeps_evidence(job, monkeypatch):
    real_link = outputs.os.link

    def claim(source, target, **kwargs):
        real_link(source, target, **kwargs)
        real_link(source, target, **kwargs)

    monkeypatch.setattr(outputs.os, "link", claim)
    error = fail("OUTPUT_CONFLICT", job)
    assert error.status == 409
    assert_evidence(job)
    assert not job.committed


@pytest.mark.skipif(os.name != "nt", reason="真实 Windows 硬链接提交验证。")
def test_real_windows_link_commit(job):
    def committed(record):
        assert_evidence(job)
        assert job.target.stat().st_nlink == 2
        assert record["target_identity"]["inode"] == job.target.stat().st_ino
        job.committed.append(record)

    result = run(job, record_committed=committed)
    assert result["cleanup_pending"] is False
    assert job.target.stat().st_nlink == 1
    assert len(job.committed) == 1
