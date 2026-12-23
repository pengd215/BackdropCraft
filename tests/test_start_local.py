from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "start_local.bat"

pytestmark = pytest.mark.skipif(os.name != "nt", reason="start_local.bat 只在 Windows 上运行。")


def run_bat(*args):
    completed = subprocess.run(
        [os.environ.get("COMSPEC", "cmd"), "/c", str(SCRIPT), *args],
        check=False,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        stdin=subprocess.DEVNULL,
        timeout=60,
    )
    return completed.returncode, completed.stdout + completed.stderr


def test_usage_lists_the_explicit_model_install_option():
    code, output = run_bat("--help")
    assert code == 0
    assert "--install-model u2netp" in output
    assert "does not download weights" in output


def test_unknown_or_extra_model_arguments_are_rejected_before_any_setup():
    code, output = run_bat("--install-model", "bogus")
    assert code == 1 and 'Unknown model name "bogus"' in output
    code, output = run_bat("--install-model", "u2netp", "--check")
    assert code == 1 and "takes exactly one model name" in output
    code, output = run_bat("--install-model")
    assert code == 0 and "Usage:" in output
