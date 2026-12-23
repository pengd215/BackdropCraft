"""Native system-tray icon for the resident build (Windows, ctypes only, no new packages)."""

from __future__ import annotations

import ctypes
import logging
import os
import sys
import threading
from collections.abc import Callable
from pathlib import Path

logger = logging.getLogger(__name__)

CMD_OPEN = 1
CMD_AUTOSTART = 2
CMD_QUIT = 3
STATUS_COMMAND = 0

FLAG_STRING = 0x0000
FLAG_GRAYED = 0x0001
FLAG_CHECKED = 0x0008
FLAG_SEPARATOR = 0x0800

WM_APP = 0x8000
WM_NULL = 0x0000
WM_DESTROY = 0x0002
WM_CLOSE = 0x0010
WM_CONTEXTMENU = 0x007B
WM_LBUTTONDBLCLK = 0x0203
WM_RBUTTONUP = 0x0205
NIM_ADD = 0x00000000
NIM_DELETE = 0x00000002
NIF_MESSAGE = 0x00000001
NIF_ICON = 0x00000002
NIF_TIP = 0x00000004
IMAGE_ICON = 1
LR_LOADFROMFILE = 0x0010
SM_CXSMICON = 49
IDI_APPLICATION = 32512
TPM_RIGHTBUTTON = 0x0002
TPM_NONOTIFY = 0x0080
TPM_RETURNCMD = 0x0100


def menu_entries(
    *, status_text: str, autostart_available: bool, autostart_enabled: bool
) -> list[tuple[str | None, int, int]]:
    """Rows of the tray context menu: (label, command id, flags), top to bottom."""
    entries: list[tuple[str | None, int, int]] = [
        ("打开工作台", CMD_OPEN, FLAG_STRING),
        (status_text, STATUS_COMMAND, FLAG_STRING | FLAG_GRAYED),
        (None, 0, FLAG_SEPARATOR),
    ]
    if autostart_available:
        checked = FLAG_CHECKED if autostart_enabled else 0
        entries.append(("开机自启", CMD_AUTOSTART, FLAG_STRING | checked))
    else:
        entries.append(("开机自启（仅打包版可用）", CMD_AUTOSTART, FLAG_STRING | FLAG_GRAYED))
    entries.append((None, 0, FLAG_SEPARATOR))
    entries.append(("退出 BackdropCraft", CMD_QUIT, FLAG_STRING))
    return entries


def default_icon_path() -> Path | None:
    if getattr(sys, "frozen", False):
        base = Path(getattr(sys, "_MEIPASS", Path(sys.executable).parent))
        candidate = base / "backdropcraft" / "assets" / "backdropcraft.ico"
    else:
        candidate = Path(__file__).resolve().parent / "assets" / "backdropcraft.ico"
    return candidate if candidate.is_file() else None


if os.name == "nt":
    from ctypes import wintypes

    # 3.12/3.13 wintypes lacks HCURSOR/HBRUSH/HMODULE aliases; plain handles are portable.
    HANDLE = ctypes.c_void_p
    HICON = HANDLE
    HMENU = HANDLE
    HINSTANCE = HANDLE
    HMODULE = HANDLE

    _user32 = ctypes.WinDLL("user32", use_last_error=True)
    _shell32 = ctypes.WinDLL("shell32", use_last_error=True)
    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

    _WNDPROC = ctypes.WINFUNCTYPE(
        ctypes.c_ssize_t, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM
    )

    class _WNDCLASSEXW(ctypes.Structure):
        _fields_ = [
            ("cbSize", wintypes.UINT),
            ("style", wintypes.UINT),
            ("lpfnWndProc", _WNDPROC),
            ("cbClsExtra", ctypes.c_int),
            ("cbWndExtra", ctypes.c_int),
            ("hInstance", HINSTANCE),
            ("hIcon", HICON),
            ("hCursor", HANDLE),
            ("hbrBackground", HANDLE),
            ("lpszMenuName", wintypes.LPCWSTR),
            ("lpszClassName", wintypes.LPCWSTR),
            ("hIconSm", HICON),
        ]

    class _NOTIFYICONDATAW(ctypes.Structure):
        _fields_ = [
            ("cbSize", wintypes.DWORD),
            ("hWnd", wintypes.HWND),
            ("uID", wintypes.UINT),
            ("uFlags", wintypes.UINT),
            ("uCallbackMessage", wintypes.UINT),
            ("hIcon", HICON),
            ("szTip", wintypes.WCHAR * 128),
            ("dwState", wintypes.DWORD),
            ("dwStateMask", wintypes.DWORD),
            ("szInfo", wintypes.WCHAR * 256),
            ("uVersion", wintypes.UINT),
            ("szInfoTitle", wintypes.WCHAR * 64),
            ("dwInfoFlags", wintypes.DWORD),
            ("guidItem", ctypes.c_byte * 16),
            ("hBalloonIcon", HICON),
        ]

    _user32.DefWindowProcW.argtypes = [
        wintypes.HWND,
        wintypes.UINT,
        wintypes.WPARAM,
        wintypes.LPARAM,
    ]
    _user32.DefWindowProcW.restype = ctypes.c_ssize_t
    _user32.RegisterClassExW.argtypes = [ctypes.POINTER(_WNDCLASSEXW)]
    _user32.RegisterClassExW.restype = ctypes.c_ushort
    _user32.CreateWindowExW.argtypes = [
        wintypes.DWORD,
        wintypes.LPCWSTR,
        wintypes.LPCWSTR,
        wintypes.DWORD,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        wintypes.HWND,
        HMENU,
        HINSTANCE,
        ctypes.c_void_p,
    ]
    _user32.CreateWindowExW.restype = wintypes.HWND
    _user32.DestroyWindow.argtypes = [wintypes.HWND]
    _user32.DestroyWindow.restype = wintypes.BOOL
    _user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    _user32.PostMessageW.restype = wintypes.BOOL
    _user32.PostQuitMessage.argtypes = [ctypes.c_int]
    _user32.PostQuitMessage.restype = None
    _user32.GetMessageW.argtypes = [
        ctypes.POINTER(wintypes.MSG),
        wintypes.HWND,
        wintypes.UINT,
        wintypes.UINT,
    ]
    _user32.GetMessageW.restype = wintypes.BOOL
    _user32.TranslateMessage.argtypes = [ctypes.POINTER(wintypes.MSG)]
    _user32.TranslateMessage.restype = wintypes.BOOL
    _user32.DispatchMessageW.argtypes = [ctypes.POINTER(wintypes.MSG)]
    _user32.DispatchMessageW.restype = ctypes.c_ssize_t
    _user32.LoadImageW.argtypes = [
        HINSTANCE,
        wintypes.LPCWSTR,
        wintypes.UINT,
        ctypes.c_int,
        ctypes.c_int,
        wintypes.UINT,
    ]
    _user32.LoadImageW.restype = HANDLE
    _user32.LoadIconW.argtypes = [HINSTANCE, ctypes.c_void_p]
    _user32.LoadIconW.restype = HICON
    _user32.DestroyIcon.argtypes = [HICON]
    _user32.DestroyIcon.restype = wintypes.BOOL
    _user32.GetSystemMetrics.argtypes = [ctypes.c_int]
    _user32.GetSystemMetrics.restype = ctypes.c_int
    _user32.CreatePopupMenu.argtypes = []
    _user32.CreatePopupMenu.restype = HMENU
    _user32.AppendMenuW.argtypes = [
        HMENU,
        wintypes.UINT,
        ctypes.c_size_t,
        wintypes.LPCWSTR,
    ]
    _user32.AppendMenuW.restype = wintypes.BOOL
    _user32.TrackPopupMenuEx.argtypes = [
        HMENU,
        wintypes.UINT,
        ctypes.c_int,
        ctypes.c_int,
        wintypes.HWND,
        ctypes.c_void_p,
    ]
    _user32.TrackPopupMenuEx.restype = wintypes.UINT
    _user32.DestroyMenu.argtypes = [HMENU]
    _user32.DestroyMenu.restype = wintypes.BOOL
    _user32.SetForegroundWindow.argtypes = [wintypes.HWND]
    _user32.SetForegroundWindow.restype = wintypes.BOOL
    _user32.GetCursorPos.argtypes = [ctypes.POINTER(wintypes.POINT)]
    _user32.GetCursorPos.restype = wintypes.BOOL
    _kernel32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
    _kernel32.GetModuleHandleW.restype = HMODULE
    _shell32.Shell_NotifyIconW.argtypes = [
        wintypes.DWORD,
        ctypes.POINTER(_NOTIFYICONDATAW),
    ]
    _shell32.Shell_NotifyIconW.restype = wintypes.BOOL

    class TrayIcon:
        """Hidden message window plus notification-area icon; runs its own message loop."""

        _CLASS_NAME = "BackdropCraftTrayHost"

        def __init__(
            self,
            *,
            tooltip: str,
            on_open: Callable[[], None],
            on_quit: Callable[[], None],
            status_text: Callable[[], str] | None = None,
            autostart=None,
        ) -> None:
            self._tooltip = tooltip[:127]
            self._on_open = on_open
            self._on_quit = on_quit
            self._status_text = status_text or (lambda: "")
            self._autostart = autostart
            self._callback_message = WM_APP + 1
            self._hwnd = None
            self._icon = None
            self._nid = None
            self._thread: threading.Thread | None = None
            self._ready = threading.Event()
            self._ok = False
            # Keep the callback alive for the lifetime of the hidden window.
            self._proc = _WNDPROC(self._wndproc)

        def start(self, timeout: float = 5.0) -> bool:
            self._thread = threading.Thread(
                target=self._run, name="backdropcraft-tray", daemon=True
            )
            self._thread.start()
            self._ready.wait(timeout)
            return self._ok

        def stop(self, timeout: float = 3.0) -> None:
            hwnd = self._hwnd
            if hwnd:
                _user32.PostMessageW(hwnd, WM_CLOSE, 0, 0)
            thread = self._thread
            if thread is not None:
                thread.join(timeout)
            self._thread = None

        def _load_icon(self, hinstance):
            path = default_icon_path()
            if path is not None:
                size = _user32.GetSystemMetrics(SM_CXSMICON)
                handle = _user32.LoadImageW(
                    hinstance, str(path), IMAGE_ICON, size, size, LR_LOADFROMFILE
                )
                if handle:
                    return handle
            return _user32.LoadIconW(None, ctypes.c_void_p(IDI_APPLICATION))

        def _run(self) -> None:
            try:
                hinstance = _kernel32.GetModuleHandleW(None)
                window_class = _WNDCLASSEXW()
                window_class.cbSize = ctypes.sizeof(_WNDCLASSEXW)
                window_class.lpfnWndProc = self._proc
                window_class.hInstance = hinstance
                window_class.lpszClassName = self._CLASS_NAME
                _user32.RegisterClassExW(ctypes.byref(window_class))
                hwnd = _user32.CreateWindowExW(
                    0,
                    self._CLASS_NAME,
                    "BackdropCraft",
                    0,
                    0,
                    0,
                    0,
                    0,
                    None,
                    None,
                    hinstance,
                    None,
                )
                if not hwnd:
                    raise OSError(f"CreateWindowExW failed ({ctypes.get_last_error()})")
                self._hwnd = hwnd
                self._icon = self._load_icon(hinstance)
                self._nid = _NOTIFYICONDATAW()
                self._nid.cbSize = ctypes.sizeof(_NOTIFYICONDATAW)
                self._nid.hWnd = hwnd
                self._nid.uID = 1
                self._nid.uFlags = NIF_MESSAGE | NIF_ICON | NIF_TIP
                self._nid.uCallbackMessage = self._callback_message
                self._nid.hIcon = self._icon
                self._nid.szTip = self._tooltip
                if not _shell32.Shell_NotifyIconW(NIM_ADD, ctypes.byref(self._nid)):
                    raise OSError(f"Shell_NotifyIconW failed ({ctypes.get_last_error()})")
                self._ok = True
            except Exception:
                logger.exception("Tray icon is unavailable; the server keeps running")
                self._ok = False
                self._destroy_window()
                self._ready.set()
                return
            self._ready.set()
            try:
                message = wintypes.MSG()
                while _user32.GetMessageW(ctypes.byref(message), None, 0, 0) > 0:
                    _user32.TranslateMessage(ctypes.byref(message))
                    _user32.DispatchMessageW(ctypes.byref(message))
            finally:
                self._destroy_window()
                if self._nid is not None:
                    _shell32.Shell_NotifyIconW(NIM_DELETE, ctypes.byref(self._nid))
                if self._icon:
                    _user32.DestroyIcon(self._icon)
                    self._icon = None
                if self._thread is threading.current_thread():
                    self._hwnd = None

        def _destroy_window(self) -> None:
            hwnd = self._hwnd
            if hwnd:
                self._hwnd = None
                try:
                    _user32.DestroyWindow(hwnd)
                except Exception:
                    logger.debug("DestroyWindow failed during teardown", exc_info=True)

        def _wndproc(self, hwnd, message, wparam, lparam):
            try:
                if message == self._callback_message:
                    event = lparam & 0xFFFF
                    if event in (WM_RBUTTONUP, WM_CONTEXTMENU):
                        self._show_menu(hwnd)
                    elif event == WM_LBUTTONDBLCLK:
                        self._invoke(self._on_open)
                    return 0
                if message == WM_CLOSE:
                    _user32.DestroyWindow(hwnd)
                    return 0
                if message == WM_DESTROY:
                    _user32.PostQuitMessage(0)
                    return 0
            except Exception:
                logger.exception("Tray window callback failed")
            return _user32.DefWindowProcW(hwnd, message, wparam, lparam)

        def _invoke(self, callback: Callable[[], None]) -> None:
            try:
                callback()
            except Exception:
                logger.exception("Tray action failed")

        def _toggle_autostart(self) -> None:
            try:
                self._autostart.toggle()
            except OSError:
                logger.exception("Toggling auto-start failed")

        def _show_menu(self, hwnd) -> None:
            menu = _user32.CreatePopupMenu()
            if not menu:
                return
            choice = 0
            autostart_available = False
            try:
                autostart_available = bool(self._autostart and self._autostart.available())
                autostart_enabled = bool(autostart_available and self._autostart.enabled())
                entries = menu_entries(
                    status_text=self._status_text(),
                    autostart_available=autostart_available,
                    autostart_enabled=autostart_enabled,
                )
                for label, command, flags in entries:
                    if flags & FLAG_SEPARATOR:
                        _user32.AppendMenuW(menu, FLAG_SEPARATOR, 0, None)
                    else:
                        _user32.AppendMenuW(menu, flags, command, label)
                point = wintypes.POINT()
                _user32.GetCursorPos(ctypes.byref(point))
                _user32.SetForegroundWindow(hwnd)
                choice = _user32.TrackPopupMenuEx(
                    menu,
                    TPM_RIGHTBUTTON | TPM_NONOTIFY | TPM_RETURNCMD,
                    point.x,
                    point.y,
                    hwnd,
                    None,
                )
                _user32.PostMessageW(hwnd, WM_NULL, 0, 0)
            finally:
                _user32.DestroyMenu(menu)
            if choice == CMD_OPEN:
                self._invoke(self._on_open)
            elif choice == CMD_AUTOSTART and autostart_available:
                self._invoke(self._toggle_autostart)
            elif choice == CMD_QUIT:
                self._invoke(self._on_quit)

else:  # pragma: no cover - tray is a Windows-only surface

    class TrayIcon:  # type: ignore[no-redef]
        def __init__(self, *args, **kwargs) -> None:
            raise RuntimeError("The tray icon is only supported on Windows.")
