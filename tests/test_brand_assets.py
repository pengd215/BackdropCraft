"""Check the mark shared by the desktop, web client and offline prototype."""

from pathlib import Path
from xml.etree import ElementTree

from PIL import Image, ImageChops

from backdropcraft.tray import default_icon_path

ROOT = Path(__file__).resolve().parents[1]
ASSETS = ROOT / "frontend/public/assets"


def test_desktop_icon_includes_small_and_large_sizes_and_matches_favicon():
    path = default_icon_path()
    assert path and path.is_file()
    with Image.open(path) as icon, Image.open(ASSETS / "app_icon.png") as favicon:
        assert {(n, n) for n in (16, 20, 24, 32, 40, 48, 64, 96, 128, 256)} <= icon.ico.sizes()
        for size in icon.ico.sizes():
            frame = icon.ico.getimage(size)
            assert frame.size == size
            assert frame.getpixel((0, 0))[3] == 0
            assert frame.getchannel("A").getextrema() == (0, 255)
        assert not ImageChops.difference(
            icon.ico.getimage((32, 32)), favicon.convert("RGBA")
        ).getbbox(alpha_only=False)


def test_prototype_and_app_use_the_same_mark():
    svg = (ASSETS / "brand.svg").read_text(encoding="utf-8")
    prototype = (ROOT / "docs/产品批处理交互原型.html").read_text(encoding="utf-8")
    assert svg.strip().replace("<svg ", '<svg class="logo" aria-hidden="true" ') in prototype
    assert ElementTree.fromstring(svg).attrib["viewBox"] == "0 0 28 28"
    assert "/assets/brand.svg" in (ROOT / "frontend/src/App.vue").read_text(encoding="utf-8")


def test_product_name_matches_across_installers_and_workspace():
    wizard = (ROOT / "tools/BackdropCraft.iss").read_text(encoding="utf-8-sig").splitlines()
    assert "AppName=BackdropCraft" in wizard
    assert "UninstallDisplayName=BackdropCraft" in wizard
    for location in ("userdesktop", "userprograms"):
        prefix = 'Name: "{' + location + r'}\BackdropCraft";'
        assert any(line.startswith(prefix) for line in wizard)
    script = (ROOT / "Install-BackdropCraft.ps1").read_text(encoding="utf-8-sig")
    assert "Join-Path $ShortcutDirectory 'BackdropCraft.lnk'" in script
    assert "<title>BackdropCraft</title>" in (ROOT / "frontend/index.html").read_text("utf-8")
    host = (ROOT / "tools/WorkbenchWindow.cs").read_text("utf-8")
    assert 'Text = "BackdropCraft";' in host
    assert "DocumentTitle.Contains" not in host
