from pathlib import Path

import pytest
import test_worker_api as worker_fixtures
from test_worker_api import enqueue, execute

from backdropcraft import desktop

api = worker_fixtures.api


def test_desktop_outputs_are_numbered_and_keep_original(api, tmp_path, monkeypatch):
    app, client = api
    folder = tmp_path / "成品"
    folder.mkdir()
    source = folder / "商品.png"
    source.write_bytes(b"my original")
    monkeypatch.setattr(desktop, "desktop_directory", lambda: str(folder))
    for name in ["商品-成图.png", "商品-成图 (2).png"]:
        enqueue(app, client, tmp_path)
        assert execute(app)["counts"]["succeeded"] == 1
        assert (folder / name).is_file()
        assert source.read_bytes() == b"my original"


def test_unavailable_desktop_keeps_custom_output_rule(api, tmp_path, monkeypatch):
    monkeypatch.setattr(desktop, "desktop_directory", lambda: None)
    app, client = api
    enqueue(app, client, tmp_path)
    assert execute(app)["counts"]["succeeded"] == 1
    assert (tmp_path / "成品/商品.png").is_file()


@pytest.mark.parametrize("value", [True, 0, -1, 10001, 1.2])
def test_invalid_name_index_refused(value):
    with pytest.raises(ValueError):
        desktop.desktop_name("product.png", value)


def test_directory_detection():
    folder = desktop.desktop_directory()
    if folder is not None:
        assert Path(folder).is_dir()
        assert Path(folder).is_absolute()
