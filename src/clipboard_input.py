"""One read of a plain Windows clipboard. Nothing here empties or writes it."""
import ctypes as C
from ctypes import wintypes as W
from pathlib import PureWindowsPath

from win_target import WindowsTarget, bind


def read_plain_clipboard(sequence, excluded):
    # A delayed-rendering owner may stall inside GetClipboardData.
    import json
    from pathlib import Path
    import subprocess
    import sys
    if not sequence or excluded is None:
        return None
    try:
        response = subprocess.run(
            [sys.executable, "-B", str(Path(__file__))],
            input=json.dumps([sequence, sorted(excluded)]).encode("ascii"),
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            creationflags=subprocess.CREATE_NO_WINDOW, timeout=1.5, check=True)
        return json.loads(response.stdout)
    except (OSError, ValueError, subprocess.SubprocessError):
        return None


class ClipboardReader:
    def __init__(self, native=None):
        self.native = native or WindowsTarget()
        user = self.native.user
        self.open = bind(user, "OpenClipboard", W.BOOL, W.HWND)
        self.close = bind(user, "CloseClipboard", W.BOOL)
        self.owner = bind(user, "GetClipboardOwner", W.HWND)
        self.formats = bind(C.WinDLL("user32", use_last_error=True), "EnumClipboardFormats", W.UINT, W.UINT)
        self.data = bind(user, "GetClipboardData", W.HANDLE, W.UINT)
        kernel = C.WinDLL("kernel32")
        self.size = bind(kernel, "GlobalSize", C.c_size_t, W.HANDLE)
        self.lock = bind(kernel, "GlobalLock", C.c_void_p, W.HANDLE)
        self.unlock = bind(kernel, "GlobalUnlock", W.BOOL, W.HANDLE)

    def read(self, sequence, excluded, *, expected_pid=None, expected_owners=None):
        if not sequence or excluded is None or not self.open(None):
            return None
        try:
            owner = self.owner()
            pid = W.DWORD()
            if (not owner or expected_owners is not None and owner not in expected_owners
                    or not self.native.thread(owner, C.byref(pid))):
                return None
            path, created = self.native._process(pid.value)
            if (not created or PureWindowsPath(path).name.casefold() in excluded
                    or expected_pid is not None and expected_pid != pid.value
                    or self.native.sequence() != sequence):
                return None
            fmt = 0
            seen = set()
            while True:
                C.set_last_error(0)
                fmt = self.formats(fmt)
                if not fmt:
                    if C.get_last_error():
                        return None
                    break
                if fmt not in (1, 7, 13, 16) or fmt in seen:
                    return None
                seen.add(fmt)
            if 13 not in seen:
                return None
            handle = self.data(13)
            length = self.size(handle) if handle else 0
            if not 2 <= length <= 131074 or length % 2:
                return None
            pointer = self.lock(handle)
            if not pointer:
                return None
            try:
                raw = C.string_at(pointer, length)
                end = next((i for i in range(0, length, 2) if raw[i:i+2] == b"\0\0"), None)
                if end is None:
                    return None
                value = raw[:end].decode("utf-16-le")
            finally:
                self.unlock(handle)
            if self.owner() == owner and self.native.sequence() == sequence:
                return value
        except (OSError, UnicodeError):
            return None
        finally:
            self.close()
        return None


if __name__ == "__main__":
    import json
    import sys
    sequence, excluded = json.load(sys.stdin)
    print(json.dumps(ClipboardReader().read(sequence, excluded), ensure_ascii=True))
