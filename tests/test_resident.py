from __future__ import annotations

import io
import os
import sys
import threading
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import uuid4

import pytest

from backdropcraft import __main__ as launcher
from backdropcraft import autostart, desktop, instance, logs, startup, tray


def launcher_args(tmp_path, **overrides):
    values = {
        "data_dir": tmp_path / "用户数据",
        "model": None,
        "model_dir": None,
        "acknowledge_experimental": False,
        "open_browser": False,
        "choose_on_startup": False,
        "autostart": False,
        "tray": False,
        "no_tray": False,
        "desktop": False,
    }
    values.update(overrides)
    return SimpleNamespace(**values)


# --- logging tee ---------------------------------------------------------------


def test_tee_writes_original_and_log_and_survives_broken_stream():
    original, log = io.StringIO(), io.StringIO()
    tee = logs.Tee(original, log, threading.Lock())
    assert tee.write("hello\n") == 6
    tee.flush()
    assert original.getvalue() == "hello\n"
    assert log.getvalue() == "hello\n"
    assert tee.isatty() is False and tee.writable() is True
    assert tee.encoding == "utf-8"

    class Broken:
        def write(self, _data):
            raise OSError("closed")

        def flush(self):
            raise OSError("closed")

    broken = logs.Tee(Broken(), log, threading.Lock())
    broken.write("still logged\n")
    broken.flush()
    assert "still logged" in log.getvalue()


def test_install_rotates_old_log_and_tees_both_streams(tmp_path, monkeypatch):
    captured_out, captured_err = io.StringIO(), io.StringIO()
    monkeypatch.setattr(logs.sys, "stdout", captured_out)
    monkeypatch.setattr(logs.sys, "stderr", captured_err)
    log_dir = tmp_path / logs.LOG_FOLDER
    log_dir.mkdir()
    (log_dir / logs.LOG_NAME).write_text("x" * 64, encoding="utf-8")
    path = logs.install(tmp_path, max_bytes=8)
    assert path == log_dir / logs.LOG_NAME
    assert (log_dir / f"{logs.LOG_NAME}.1").read_text(encoding="utf-8") == "x" * 64
    print("stdout line", flush=True)
    sys.stderr.write("stderr line\n")
    content = path.read_text(encoding="utf-8")
    assert "stdout line" in captured_out.getvalue() and "stdout line" in content
    assert "stderr line" in content


# --- auto-start ----------------------------------------------------------------


def test_autostart_command_quotes_path():
    assert autostart.command_for(r"C:\Apps\Backdrop Craft\BackdropCraft.exe") == (
        r'"C:\Apps\Backdrop Craft\BackdropCraft.exe" --autostart'
    )


@pytest.mark.skipif(os.name != "nt", reason="HKCU registry is Windows only")
def test_autostart_toggle_roundtrip_under_test_key(tmp_path):
    import winreg

    subkey = rf"Software\BackdropCraft\tests\{uuid4().hex}"
    target = tmp_path / "Backdrop Craft" / "BackdropCraft.exe"
    control = autostart.AutoStart(key_path=subkey, value_name="BackdropCraftTest", target=target)
    try:
        assert control.enabled() is False
        assert control.toggle() is True
        assert control.enabled() is True
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, subkey) as key:
            value, _ = winreg.QueryValueEx(key, "BackdropCraftTest")
        assert value == f'"{target}" --autostart'
        assert control.toggle() is False
        assert control.enabled() is False
    finally:
        try:
            winreg.DeleteKey(winreg.HKEY_CURRENT_USER, subkey)
        except OSError:
            pass


# --- same-machine control channel ----------------------------------------------


@pytest.mark.skipif(os.name != "nt", reason="Named pipes are Windows only")
def test_control_channel_answers_ping_and_open_then_stops(tmp_path):
    opened = []
    server = instance.ControlServer(tmp_path, lambda: opened.append(True))
    other = tmp_path / "另一个数据目录"
    assert server.start()
    try:
        assert instance.send_request(tmp_path, "ping") is True
        assert opened == []
        assert instance.send_request(tmp_path, "open") is True
        assert opened == [True]
        assert instance.send_request(tmp_path, "bogus") is False
        assert instance.send_request(other, "ping") is False
    finally:
        server.stop()
    assert instance.send_request(tmp_path, "ping") is False


@pytest.mark.skipif(os.name != "nt", reason="Named pipes are Windows only")
def test_control_channel_reports_failed_open(tmp_path):
    def broken():
        raise RuntimeError("cannot open browser")

    server = instance.ControlServer(tmp_path, broken)
    assert server.start()
    try:
        assert instance.send_request(tmp_path, "open") is False
    finally:
        server.stop()


# --- tray menu model -----------------------------------------------------------


def test_tray_menu_entries_reflect_status_and_autostart():
    enabled = tray.menu_entries(
        status_text="模型：u2net · 运行中", autostart_available=True, autostart_enabled=True
    )
    labels = [label for label, _, _ in enabled]
    assert labels[0] == "打开工作台" and labels[-1] == "退出 BackdropCraft"
    assert "模型：u2net · 运行中" in labels
    status = next(entry for entry in enabled if entry[0] == "模型：u2net · 运行中")
    assert status[2] & tray.FLAG_GRAYED
    auto = next(entry for entry in enabled if entry[0] == "开机自启")
    assert auto[2] & tray.FLAG_CHECKED

    unchecked = tray.menu_entries(
        status_text="运行中", autostart_available=True, autostart_enabled=False
    )
    auto = next(entry for entry in unchecked if entry[0] == "开机自启")
    assert not auto[2] & tray.FLAG_CHECKED

    unavailable = tray.menu_entries(
        status_text="运行中", autostart_available=False, autostart_enabled=False
    )
    auto = next(entry for entry in unavailable if entry[0] and entry[0].startswith("开机自启"))
    assert "仅打包版可用" in auto[0]
    assert auto[2] & tray.FLAG_GRAYED and not auto[2] & tray.FLAG_CHECKED


# --- resident launch wiring -----------------------------------------------------


def test_tray_flag_resolution(tmp_path):
    base = launcher_args(tmp_path)
    assert not launcher.tray_requested(base, frozen=False, arguments=[])
    assert launcher.tray_requested(base, frozen=True, arguments=[])
    assert launcher.tray_requested(
        launcher_args(tmp_path, desktop=True), frozen=False, arguments=["--desktop"]
    )
    assert not launcher.tray_requested(
        launcher_args(tmp_path, no_tray=True), frozen=True, arguments=[]
    )
    assert launcher.tray_requested(
        launcher_args(tmp_path, tray=True), frozen=False, arguments=["--tray"]
    )
    assert launcher.tray_requested(
        launcher_args(tmp_path, autostart=True), frozen=False, arguments=["--autostart"]
    )


def test_workbench_opener_issues_a_fresh_token_each_time(monkeypatch, capsys):
    class Sessions:
        calls = 0

        def issue_bootstrap(self):
            self.calls += 1
            return f"token{self.calls}"

    app = SimpleNamespace(state=SimpleNamespace(sessions=Sessions()))
    settings = SimpleNamespace(origin="http://127.0.0.1:1234")
    opened = []
    monkeypatch.setattr(
        launcher,
        "open_ready_browser",
        lambda origin, url: opened.append((origin, url)) or True,
    )
    opener = launcher.make_workbench_opener(app, settings)
    opener()
    opener()
    assert opened == [
        ("http://127.0.0.1:1234", "http://127.0.0.1:1234/#bootstrap=token1"),
        ("http://127.0.0.1:1234", "http://127.0.0.1:1234/#bootstrap=token2"),
    ]
    assert "已重新签发" in capsys.readouterr().out


def test_start_resident_wires_tray_and_control(tmp_path, monkeypatch):
    events = {}

    class FakeControl:
        def __init__(self, data_dir, on_open):
            events["control"] = (data_dir, on_open)

        def start(self):
            events["control_started"] = True
            return True

        def stop(self):
            events["control_stopped"] = True

    class FakeTray:
        def __init__(self, **kwargs):
            events["tray"] = kwargs

        def start(self):
            events["tray_started"] = True
            return True

        def stop(self):
            events["tray_stopped"] = True

    monkeypatch.setattr(instance, "ControlServer", FakeControl)
    monkeypatch.setattr(tray, "TrayIcon", FakeTray)
    monkeypatch.setattr(autostart, "available", lambda: True)
    monkeypatch.setattr(autostart, "AutoStart", lambda: "autostart-control")
    server = SimpleNamespace(should_exit=False)
    settings = SimpleNamespace(data_dir=tmp_path, model_selection="u2netp")
    state: dict = {}
    opener = Mock()
    launcher.start_resident(server, settings, opener, state)
    assert events["control"] == (tmp_path, opener)
    kwargs = events["tray"]
    assert kwargs["on_open"] is opener
    assert kwargs["autostart"] == "autostart-control"
    assert kwargs["status_text"]() == "模型：u2netp · 运行中"
    kwargs["on_quit"]()
    assert server.should_exit is True
    assert set(state) == {"tray", "control"}
    launcher.stop_resident(state)
    assert events.get("tray_stopped") and events.get("control_stopped") and state == {}


def test_stop_resident_survives_failing_component():
    calls = []

    class Component:
        def __init__(self, name, fail):
            self.name, self.fail = name, fail

        def stop(self):
            calls.append(self.name)
            if self.fail:
                raise OSError("teardown failed")

    state = {"tray": Component("tray", True), "control": Component("control", False)}
    launcher.stop_resident(state)
    assert calls == ["tray", "control"] and state == {}


# --- autostart entry --------------------------------------------------------------


def test_autostart_uses_remembered_model_without_dialog_or_browser(tmp_path, weights):
    args = launcher_args(tmp_path, autostart=True)
    startup.save(args.data_dir, "u2netp", args.data_dir / "models")
    assert desktop.configure_startup(args)
    assert args.model == "u2netp" and args.acknowledge_experimental
    assert args.open_browser is False
    assert not args.show_model_setup


def test_autostart_without_memory_opens_history_only_without_dialog(tmp_path, weights):
    args = launcher_args(tmp_path, autostart=True)
    assert desktop.configure_startup(args)
    assert args.model is None and args.open_browser is False
    assert not args.show_model_setup


@pytest.fixture
def weights(tmp_path, monkeypatch):
    """Tiny synthetic artifacts so startup.resolve() can verify the remembered model."""
    import hashlib

    from backdropcraft import models

    roots = tmp_path / "用户数据" / "models"
    roots.mkdir(parents=True)
    artifacts = {name: f"{name}-only-onnx-bytes".encode() for name in models.MODEL_SELECTIONS}
    for selection, spec in models.MODEL_SPECS.items():
        monkeypatch.setitem(spec, "bytes", len(artifacts[selection]))
        monkeypatch.setitem(spec, "sha256", hashlib.sha256(artifacts[selection]).hexdigest())
        (roots / spec["filename"]).write_bytes(artifacts[selection])
    return artifacts


# --- launcher second-instance behaviour ------------------------------------------


@pytest.mark.skipif(os.name != "nt", reason="Tray launch path is Windows only")
def test_second_launch_asks_running_instance_to_open(tmp_path, monkeypatch, capsys):
    seen = []
    monkeypatch.setattr(
        instance,
        "send_request",
        lambda data_dir, command, **kwargs: seen.append(command) or True,
    )
    create = Mock()
    monkeypatch.setattr(launcher, "create_app", create)
    launcher.main(["--data-dir", str(tmp_path), "--tray"])
    assert seen == ["open"]
    create.assert_not_called()
    assert "已在运行" in capsys.readouterr().out

    seen.clear()
    launcher.main(["--data-dir", str(tmp_path), "--autostart"])
    assert seen == ["ping"]
    create.assert_not_called()


def test_window_stop_asks_host_to_exit_and_waits(tmp_path):
    from backdropcraft.window import WorkbenchWindow

    class Child:
        def __init__(self):
            self.stdin = io.BytesIO()
            self.stdout = io.BytesIO()
            self.alive = True
            self.waits = []
            self.terminated = False

        def poll(self):
            return None if self.alive else 0

        def wait(self, timeout=None):
            self.waits.append(timeout)
            self.alive = False
            return 0

        def terminate(self):
            self.terminated = True

    window = WorkbenchWindow("host.exe", tmp_path, lambda: None, lambda link: None)
    child = Child()
    window.child = child
    window.stop()
    assert b'"action": "stop"' in child.stdin.getvalue()
    assert child.waits == [6]
    assert not child.terminated
