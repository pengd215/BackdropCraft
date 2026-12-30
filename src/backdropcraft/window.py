"""Drive the private WebView2 host without putting launch URLs on its command line."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
from pathlib import Path


def window_executable() -> Path | None:
    if os.name != "nt":
        return None
    base = (
        Path(sys._MEIPASS)
        if getattr(sys, "frozen", False)
        else Path(__file__).resolve().parents[2] / ".cache"
    )
    exe = base / "desktop" / "BackdropCraft.Window.exe"
    return exe if exe.is_file() else None


class WorkbenchWindow:
    def __init__(self, exe, data_dir, on_exit, on_fallback):
        self.exe = exe
        self.profile = Path(data_dir) / "webview"
        self.on_exit = on_exit
        self.on_fallback = on_fallback
        self.lock = threading.Lock()
        self.child = None
        self.stopping = False

    @staticmethod
    def _send(child, value):
        child.stdin.write((json.dumps(value) + "\n").encode("ascii"))
        child.stdin.flush()

    def open(self, url):
        with self.lock:
            if self.stopping:
                return
            try:
                if self.child and self.child.poll() is None:
                    self._send(self.child, {"action": "activate"})
                    return
                if callable(url):
                    url = url()
                child = subprocess.Popen(
                    [str(self.exe)],
                    stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
                self.child = child
                threading.Thread(target=self._watch, args=(child, url), daemon=True).start()
                self._send(child, {"url": url, "profile": str(self.profile)})
                return
            except OSError:
                if self.child:
                    return  # the watcher handles a host that failed during startup
        self.on_fallback(url() if callable(url) else url)

    def _watch(self, child, url):
        message = child.stdout.readline().strip()
        code = child.wait()
        with self.lock:
            child.stdin.close()
            child.stdout.close()
            if self.stopping or self.child is not child:
                return
            self.child = None
        if message == b"exit":
            self.on_exit()
        elif message != b"background" and code != 0:
            self.on_fallback(url)

    def stop(self):
        child = None
        with self.lock:
            self.stopping = True
            child = self.child
            if child and child.poll() is None:
                try:
                    self._send(child, {"action": "stop"})
                except OSError:
                    pass
        if child is None or child.poll() is not None:
            return
        try:
            child.wait(timeout=6)
        except subprocess.TimeoutExpired:
            try:
                child.terminate()
                child.wait(timeout=3)
            except (OSError, subprocess.TimeoutExpired):
                pass
