import argparse
import ast
import asyncio
import hashlib
import io
import json
import os
import socket
from pathlib import Path
from unittest.mock import AsyncMock, Mock

import pytest

from backdropcraft import __main__ as launcher
from backdropcraft import desktop, startup


def test_launcher_binds_only_loopback_and_disables_proxy_headers(tmp_path, monkeypatch, capsys):
    captured = {}

    class Server:
        def __init__(self, config):
            captured["config"] = config

        def run(self, sockets):
            captured["address"] = sockets[0].getsockname()

    monkeypatch.setattr(launcher.uvicorn, "Server", Server)
    monkeypatch.setattr(
        launcher.sys, "argv", ["backdropcraft", "--data-dir", str(tmp_path), "--port", "0"]
    )
    launcher.main()
    config = captured["config"]
    assert config.host == "127.0.0.1"
    assert config.workers == 1
    assert config.proxy_headers is False
    assert config.access_log is False
    assert captured["address"][0] == "127.0.0.1"
    assert captured["address"][1] > 0
    output = capsys.readouterr().out
    assert "#bootstrap=" in output
    assert "未启用模型" in output
    assert "不能提交处理任务" in output


@pytest.mark.parametrize("port", ["-1", "65536"])
def test_invalid_port_is_rejected_before_server_starts(port, monkeypatch):
    monkeypatch.setattr(launcher.sys, "argv", ["backdropcraft", "--port", port])
    with pytest.raises(SystemExit) as result:
        launcher.main()
    assert result.value.code == 2


def test_occupied_port_has_actionable_error(monkeypatch, capsys):
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as occupied:
        occupied.bind(("127.0.0.1", 0))
        occupied.listen(1)
        monkeypatch.setattr(
            launcher.sys, "argv", ["backdropcraft", "--port", str(occupied.getsockname()[1])]
        )
        with pytest.raises(SystemExit) as result:
            launcher.main()
    assert result.value.code == 1
    assert "换一个端口" in capsys.readouterr().err


@pytest.mark.parametrize("options", [["--model", "u2netp"], ["--model", "u2netp", "--desktop"]])
def test_cli_ack_required_before_gui_or_server(options, monkeypatch, capsys):
    gui = Mock()
    monkeypatch.setattr(desktop, "configure_startup", gui)
    with pytest.raises(SystemExit) as error:
        launcher.main(options)
    assert error.value.code == 2
    assert "--acknowledge-experimental" in capsys.readouterr().err
    gui.assert_not_called()


def test_no_model_implicit_selection_and_user_data_preserved(tmp_path, monkeypatch):
    data = tmp_path / "保留的用户数据"
    data.mkdir()
    sentinel = data / "history.keep"
    sentinel.write_bytes(b"history must survive application upgrades")
    captured = {}

    class Server:
        def __init__(self, config):
            captured["config"] = config

        def run(self, sockets):
            pass

    original = launcher.create_app

    def app(settings):
        captured["settings"] = settings
        return original(settings)

    monkeypatch.setattr(launcher, "create_app", app)
    monkeypatch.setattr(launcher.uvicorn, "Server", Server)
    monkeypatch.chdir(tmp_path)
    launcher.main(["--data-dir", str(data), "--acknowledge-experimental"])
    settings = captured["settings"]
    assert settings.model_selection is None
    assert settings.model_dir == data / "models"
    assert settings.frontend_dir == launcher.default_frontend_dir()
    assert sentinel.read_bytes() == b"history must survive application upgrades"
    assert list(data.iterdir()) == [sentinel]


def test_frozen_unicode_resources_ignore_cwd(tmp_path, monkeypatch):
    resources = tmp_path / "新版程序的只读资源"
    monkeypatch.setattr(launcher.sys, "frozen", True, raising=False)
    monkeypatch.setattr(launcher.sys, "_MEIPASS", str(resources), raising=False)
    monkeypatch.chdir(tmp_path)
    assert launcher.default_frontend_dir() == resources / "frontend" / "dist"
    assert launcher.default_data_dir() != resources


def test_platform_user_directories(monkeypatch, tmp_path):
    # Set only the values read by this function, without replacing pathlib's OS behavior.
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "用户数据"))
    if launcher.os.name == "nt":
        assert launcher.default_data_dir() == tmp_path / "用户数据" / "BackdropCraft"
        monkeypatch.setenv("LOCALAPPDATA", "")
        assert launcher.default_data_dir() == Path.home() / "AppData/Local/BackdropCraft"
    monkeypatch.setattr(launcher, "os", argparse.Namespace(name="posix"))
    monkeypatch.setattr(launcher.sys, "platform", "darwin")
    assert launcher.default_data_dir() == Path.home() / "Library/Application Support/BackdropCraft"


def test_freeze_support_is_before_any_application_import():
    tree = ast.parse(Path(launcher.__file__).read_text(encoding="utf-8"))
    first, guard = tree.body[:2]
    assert isinstance(first, ast.Import) and first.names[0].name == "multiprocessing"
    assert isinstance(guard, ast.If)
    assert ast.unparse(guard.test) == "__name__ == '__main__'"
    assert ast.unparse(guard.body[0]) == "multiprocessing.freeze_support()"
    assert ast.unparse(tree.body[-1].body[0]) == "entrypoint()"


def test_ready_callback_runs_once_only_after_lifespan(monkeypatch):
    ready = Mock()
    server = launcher.ReadyServer(launcher.uvicorn.Config("unused"), ready)
    startup = AsyncMock()
    monkeypatch.setattr(launcher.uvicorn.Server, "startup", startup)

    async def exercise():
        await server.startup()
        ready.assert_not_called()
        server.started = True
        await server.startup()
        await server.startup()

    asyncio.run(exercise())
    ready.assert_called_once_with()


def test_browser_probe_does_not_exchange_token_or_use_proxy(monkeypatch):
    response = io.StringIO(json.dumps({"status": "ok"}))
    response.status = 200
    opener = Mock()
    opener.open.return_value = response
    factory = Mock(return_value=opener)
    browser = Mock(return_value=True)
    monkeypatch.setattr(launcher.urllib.request, "build_opener", factory)
    monkeypatch.setattr(launcher.webbrowser, "open", browser)
    url = "http://127.0.0.1:1234/#bootstrap=secret"
    assert launcher.open_ready_browser("http://127.0.0.1:1234", url)
    assert factory.call_args.args[0].proxies == {}
    opener.open.assert_called_once_with("http://127.0.0.1:1234/api/v1/health", timeout=5)
    browser.assert_called_once_with(url, new=2)


def test_failed_health_does_not_open_browser(monkeypatch, capsys):
    opener = Mock()
    opener.open.side_effect = OSError("do not print secret token")
    monkeypatch.setattr(launcher.urllib.request, "build_opener", Mock(return_value=opener))
    browser = Mock()
    monkeypatch.setattr(launcher.webbrowser, "open", browser)
    assert not launcher.open_ready_browser("http://127.0.0.1:1", "secret")
    browser.assert_not_called()
    assert "secret" not in capsys.readouterr().out


def startup_args(tmp_path):
    return argparse.Namespace(
        data_dir=tmp_path / "用户数据",
        model=None,
        model_dir=None,
        acknowledge_experimental=False,
        open_browser=False,
        choose_on_startup=False,
        autostart=False,
    )


@pytest.fixture
def weights(tmp_path, monkeypatch):
    """Point both registry entries at tiny synthetic artifacts and install them locally."""
    from backdropcraft import models

    roots = tmp_path / "用户数据" / "models"
    roots.mkdir(parents=True)
    artifacts = {name: f"{name}-only-onnx-bytes".encode() for name in models.MODEL_SELECTIONS}
    for selection, spec in models.MODEL_SPECS.items():
        monkeypatch.setitem(spec, "bytes", len(artifacts[selection]))
        monkeypatch.setitem(spec, "sha256", hashlib.sha256(artifacts[selection]).hexdigest())
        (roots / spec["filename"]).write_bytes(artifacts[selection])
    return artifacts


@pytest.mark.parametrize("name", ["u2net", "u2netp", None])
def test_remembered_choice_skips_setup(tmp_path, weights, name):
    args = startup_args(tmp_path)
    startup.save(args.data_dir, name, args.data_dir / "models")
    assert desktop.configure_startup(args)
    assert args.model == name and args.acknowledge_experimental == bool(name)
    assert args.open_browser and not args.show_model_setup
    if name:
        assert args.model_dir == args.data_dir / "models"


@pytest.mark.parametrize("tamper", ["content", "missing"])
def test_stale_memory_asks_again_and_never_loads_unverified_bytes(tmp_path, weights, tamper):
    args = startup_args(tmp_path)
    directory = args.data_dir / "models"
    startup.save(args.data_dir, "u2net", directory)
    target = directory / "u2net.onnx"
    if tamper == "content":
        target.write_bytes(b"swapped by another program")
    else:
        target.unlink()
    assert desktop.configure_startup(args)
    assert args.show_model_setup and args.open_browser
    assert not args.acknowledge_experimental and args.model is None


def test_first_run_prompts_in_workbench_without_remembering(tmp_path, weights):
    args = startup_args(tmp_path)
    assert desktop.configure_startup(args)
    assert args.show_model_setup and args.open_browser
    assert args.model is None and not args.acknowledge_experimental
    assert startup.resolve(args.data_dir) is None


def test_explicit_reselection_does_not_erase_choice(tmp_path, weights):
    args = startup_args(tmp_path)
    startup.save(args.data_dir, "u2netp", args.data_dir / "models")
    args.choose_on_startup = True
    assert desktop.configure_startup(args)
    assert args.show_model_setup and args.model is None
    assert startup.resolve(args.data_dir)["model_selection"] == "u2netp"


def test_frozen_no_arguments_uses_desktop_and_cancel_stops(monkeypatch, tmp_path):
    monkeypatch.setattr(launcher, "default_data_dir", lambda: tmp_path / "isolated")
    monkeypatch.setattr(launcher.sys, "frozen", True, raising=False)
    gui = Mock(return_value=False)
    monkeypatch.setattr(desktop, "configure_startup", gui)
    create = Mock()
    monkeypatch.setattr(launcher, "create_app", create)
    launcher.main([])
    gui.assert_called_once()
    create.assert_not_called()


@pytest.mark.parametrize("arguments,dialog", [([], True), (["--port", "1"], False)])
def test_frozen_double_click_error_remains_visible(arguments, dialog, monkeypatch):
    monkeypatch.setattr(launcher.sys, "frozen", True, raising=False)
    monkeypatch.setattr(launcher.sys, "argv", ["BackdropCraft", *arguments])
    monkeypatch.setattr(launcher, "main", Mock(side_effect=SystemExit(1)))
    show = Mock()
    monkeypatch.setattr(desktop, "show_startup_error", show)
    with pytest.raises(SystemExit) as error:
        launcher.entrypoint()
    assert error.value.code == 1
    assert show.called is dialog


def test_failed_lifespan_has_nonzero_exit_and_does_not_bypass_lock(tmp_path, monkeypatch):
    server = Mock(started=False)
    monkeypatch.setattr(launcher.uvicorn, "Server", Mock(return_value=server))
    with pytest.raises(SystemExit) as error:
        launcher.main(["--data-dir", str(tmp_path)])
    assert error.value.code == 1


def test_frozen_update_exit_launches_verified_installer_after_server(tmp_path, monkeypatch):
    installer = tmp_path / "updates" / "BackdropCraft-Setup-2.0.0-x64.exe"
    installer.parent.mkdir()
    installer.write_bytes(b"verified installer")
    original = launcher.create_app
    captured = {}

    class FakeInstaller:
        def take_pending(self):
            return installer

    def create(settings):
        app = original(settings)
        app.state.update_installer = FakeInstaller()
        captured["app"] = app
        return app

    monkeypatch.setattr(launcher, "create_app", create)
    monkeypatch.setattr(launcher.sys, "frozen", True, raising=False)
    monkeypatch.setattr(launcher, "default_data_dir", lambda: tmp_path / "isolated")
    frontend = tmp_path / "frontend"
    frontend.mkdir()
    (frontend / "index.html").write_text("ok", encoding="utf-8")
    from backdropcraft import update_install

    launched = []
    monkeypatch.setattr(
        update_install,
        "launch_installer",
        lambda path, pid: launched.append((path, pid)),
    )
    servers = []

    class FakeServer:
        def __init__(self, config):
            self.started = False
            self.should_exit = False
            servers.append(self)

        def run(self, sockets):
            self.started = True
            captured["request_exit"] = captured["app"].state.request_exit

    monkeypatch.setattr(launcher.uvicorn, "Server", FakeServer)
    launcher.main(
        [
            "--data-dir",
            str(tmp_path / "data"),
            "--no-tray",
            "--frontend-dir",
            str(frontend),
        ]
    )
    assert launched == [(installer, os.getpid())]
    assert callable(captured["request_exit"])
    captured["request_exit"]()
    assert servers[0].should_exit is True
