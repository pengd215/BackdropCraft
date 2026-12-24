"""Windows GUI bootloader hook. Respect redirected pipes without allocating a console."""

import os
import sys


def _output_stream(handle_id):
    import _winapi
    import msvcrt

    # A graphical launch normally has no standard handles. Preserve explicit
    # subprocess redirection for diagnostics and command-line smoke tests.
    try:
        handle = _winapi.GetStdHandle(handle_id)
        if handle and _winapi.GetFileType(handle) in (1, 3):  # disk or pipe
            process = _winapi.GetCurrentProcess()
            duplicate = _winapi.DuplicateHandle(
                process, handle, process, 0, False, _winapi.DUPLICATE_SAME_ACCESS
            )
            try:
                fd = msvcrt.open_osfhandle(duplicate, os.O_WRONLY | os.O_BINARY)
            except OSError:
                _winapi.CloseHandle(duplicate)
                raise
            return os.fdopen(fd, "w", encoding="utf-8", errors="replace", buffering=1)
    except OSError:
        pass
    return open(os.devnull, "w", encoding="utf-8")


if sys.platform == "win32":
    import _winapi

    if sys.stdout is None:
        sys.stdout = _output_stream(_winapi.STD_OUTPUT_HANDLE)
    if sys.stderr is None:
        sys.stderr = _output_stream(_winapi.STD_ERROR_HANDLE)
