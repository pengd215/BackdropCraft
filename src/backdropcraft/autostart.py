"""Per-user Windows auto-start toggle (HKCU\\...\\Run). Never touches machine-wide keys.

Only the packaged build can register itself; a source checkout has no stable executable
to point Windows at. Registration is always an explicit tray-menu action by the user.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
VALUE_NAME = "BackdropCraft"


def available() -> bool:
    return os.name == "nt" and bool(getattr(sys, "frozen", False))


def executable() -> Path:
    return Path(sys.executable).resolve()


def command_for(target: str | os.PathLike[str]) -> str:
    return f'"{Path(target)}" --autostart'


class AutoStart:
    """Registry facade; the key path and value name are injectable for tests."""

    def __init__(
        self,
        *,
        key_path: str = RUN_KEY,
        value_name: str = VALUE_NAME,
        target: Path | None = None,
    ) -> None:
        self.key_path = key_path
        self.value_name = value_name
        self._target = target

    def _command(self) -> str:
        return command_for(self._target or executable())

    def enabled(self) -> bool:
        import winreg

        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, self.key_path, 0, winreg.KEY_READ) as key:
                value, _ = winreg.QueryValueEx(key, self.value_name)
        except FileNotFoundError:
            return False
        except OSError:
            return False
        return isinstance(value, str) and bool(value.strip())

    def enable(self) -> None:
        import winreg

        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, self.key_path) as key:
            winreg.SetValueEx(key, self.value_name, 0, winreg.REG_SZ, self._command())

    def disable(self) -> None:
        import winreg

        try:
            with winreg.OpenKey(
                winreg.HKEY_CURRENT_USER, self.key_path, 0, winreg.KEY_SET_VALUE
            ) as key:
                winreg.DeleteValue(key, self.value_name)
        except FileNotFoundError:
            pass

    def toggle(self) -> bool:
        if self.enabled():
            self.disable()
            return False
        self.enable()
        return True
