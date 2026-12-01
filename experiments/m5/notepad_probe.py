"""Probe a unique scratch document on a separate, never-activated Windows desktop."""
import ctypes as C
from ctypes import wintypes as W
from contextlib import ExitStack
from pathlib import Path
import os
import subprocess
import sys
import tempfile
import time
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))
from rich_edit import RichRange
from selection_input import read_selection
from win_target import Target, WindowsTarget, bind, document_profile


class Startup(C.Structure):
    _fields_ = [("size", W.DWORD), ("reserved", W.LPWSTR), ("desktop", W.LPWSTR),
                ("title", W.LPWSTR), ("geometry", W.DWORD * 7), ("flags", W.DWORD),
                ("show", W.WORD), ("reserved_size", W.WORD), ("reserved_ptr", C.c_void_p),
                ("stdin", W.HANDLE), ("stdout", W.HANDLE), ("stderr", W.HANDLE)]


def run_on_desktop(desktop, report):
    kernel = C.WinDLL("kernel32")
    class Process(C.Structure):
        _fields_ = [("process", W.HANDLE), ("thread", W.HANDLE), ("pid", W.DWORD), ("tid", W.DWORD)]
    start = Startup(size=C.sizeof(Startup), desktop=desktop)
    info = Process()
    create = bind(kernel, "CreateProcessW", W.BOOL, W.LPCWSTR, W.LPWSTR, C.c_void_p, C.c_void_p,
                  W.BOOL, W.DWORD, C.c_void_p, W.LPCWSTR, C.POINTER(Startup), C.POINTER(Process))
    cmd = subprocess.list2cmdline([sys.executable, "-B", __file__, "--child", desktop, str(report)])
    if not create(sys.executable, C.create_unicode_buffer(cmd), None, None, False,
                  subprocess.CREATE_NO_WINDOW, None, None, C.byref(start), C.byref(info)):
        return "private process unavailable"
    close = bind(kernel, "CloseHandle", W.BOOL, W.HANDLE)
    try:
        bind(kernel, "WaitForSingleObject", W.DWORD, W.HANDLE, W.DWORD)(info.process, 18000)
        return report.read_text() if report.is_file() else "probe did not return"
    finally:
        close(info.thread)
        close(info.process)


def run():
    native = WindowsTarget()
    user = native.user
    desktop_name = "whisper-test-" + uuid4().hex
    create = bind(user, "CreateDesktopW", W.HANDLE, W.LPCWSTR, W.LPCWSTR, C.c_void_p, W.DWORD,
                  W.DWORD, C.c_void_p)
    desktop = create(desktop_name, None, None, 0, 0x1ff, None)
    if not desktop:
        return "desktop unavailable"
    try:
        with tempfile.TemporaryDirectory(prefix="m5-report-") as temp:
            return run_on_desktop(desktop_name, Path(temp) / "report")
    finally:
        bind(user, "CloseDesktop", W.BOOL, W.HANDLE)(desktop)


def private_job(native, target, folder, selected):
    """Exercise storage and delivery with only the private desktop's foreground HWND supplied."""
    from types import SimpleNamespace
    from dictation import Coordinator
    from delivery_worker import PinnedTarget
    from history import HistoryStore
    from input_policy import InputText
    from presets import BUILTINS
    from uia_guard import FieldGuard

    actual = native.foreground
    native.foreground = lambda: target.window
    try:
        if native.capture() != target:
            return "private native focus unavailable"
        with ExitStack() as stack:
            guard = FieldGuard(stack, target)
            pinned = PinnedTarget(stack, native, target, field_allowed=guard.allowed)
            if not pinned.valid() or pinned.selected != selected:
                return "private pin unavailable"
            store = HistoryStore(folder / "m5.sqlite", folder)
            stack.callback(store.close)
            results = []
            jobs = Coordinator(store, results.append)
            processor = SimpleNamespace(enabled=True, preset=BUILTINS["formatter"], model="fixture",
                                        process=lambda original: "bravo" if original == selected else "")
            adapter = SimpleNamespace(verify=pinned.valid, deliver=pinned.deliver, close=lambda: None)
            job = jobs.admit(processor, auto=True, input_text=InputText("selection", selected), target=adapter)
            try:
                jobs.run(job, None, None)
                row = store.entry(job.id)
                if not results or (row["original"], row["text"], row["delivery"]) != (selected, "bravo", "confirmed"):
                    return "private coordinator delivery unconfirmed"
                if not pinned.span.contains_result(target.start, "bravo"):
                    return "private readback failed"
                pinned.span.replace(selected)
                if not pinned.span.contains_result(target.start, selected):
                    return "private restoration failed"
                return "coordinator, SQLite Original/result and TOM confirmed with supplied foreground"
            finally:
                jobs.release(job)
    finally:
        native.foreground = actual


def console_classification(native):
    # Create a separate console on the probe desktop. Only its own HWND crosses the pipe.
    source = ("import ctypes as c,sys; f=c.WinDLL('kernel32').GetConsoleWindow; "
              "f.restype=c.c_void_p; print(f() or 0,flush=True); sys.stdin.readline()")
    with subprocess.Popen([sys._base_executable, "-I", "-B", "-c", source],
                          creationflags=subprocess.CREATE_NEW_CONSOLE,
                          stdin=subprocess.PIPE, stdout=subprocess.PIPE) as host:
        try:
            hwnd = int(host.stdout.readline())
            process = W.DWORD()
            if not hwnd or not native.thread(hwnd, C.byref(process)):
                return "console unavailable"
            path, created = native._process(process.value)
            root_class = native._class(hwnd)
            if not created or root_class != "ConsoleWindowClass":
                return "legacy console unavailable"
            if document_profile(path, root_class, root_class):
                raise AssertionError("console unexpectedly allowlisted")
            return "ConsoleWindowClass rejected before text access"
        finally:
            host.stdin.write(b"\n")
            host.stdin.flush()


def character_map(native, desktop):
    exe = Path(os.environ["SystemRoot"]) / "System32/charmap.exe"
    if not exe.is_file():
        return "Character Map unavailable"
    process = subprocess.Popen([str(exe)])
    callback = C.WINFUNCTYPE(W.BOOL, W.HWND, W.LPARAM)
    enum = bind(native.user, "EnumDesktopWindows", W.BOOL, W.HANDLE, callback, W.LPARAM)
    message = bind(native.user, "PostMessageW", W.BOOL, W.HWND, W.UINT, W.WPARAM, W.LPARAM)
    try:
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline:
            windows = []
            enum(desktop, callback(lambda hwnd, _: windows.append(hwnd) or True), 0)
            for hwnd in windows:
                pid = W.DWORD()
                native.thread(hwnd, C.byref(pid))
                if pid.value != process.pid or not native.visible(hwnd):
                    continue
                image, created = native._process(pid.value)
                if not created or Path(image).name.casefold() != "charmap.exe":
                    continue
                if document_profile(image, native._class(hwnd), "Edit"):
                    raise AssertionError("Character Map unexpectedly allowlisted")
                message(hwnd, 0x10, 0, 0)
                return "Character Map profile rejected"
            time.sleep(.05)
        return "Character Map window unavailable"
    finally:
        try:
            process.wait(timeout=1)
        except subprocess.TimeoutExpired:
            process.terminate()  # exact disposable instance created on the probe desktop
            process.wait(timeout=2)


def child(desktop_name):
    native = WindowsTarget()
    user = native.user
    desktop = bind(user, "GetThreadDesktop", W.HANDLE, W.DWORD)(C.WinDLL("kernel32").GetCurrentThreadId())
    actual = C.create_unicode_buffer(128)
    size = W.DWORD()
    get_info = bind(user, "GetUserObjectInformationW", W.BOOL, W.HANDLE, C.c_int, C.c_void_p, W.DWORD,
                    C.POINTER(W.DWORD))
    if not get_info(desktop, 2, actual, C.sizeof(actual), C.byref(size)) or actual.value != desktop_name:
        return "private desktop identity mismatch"
    other_apps = character_map(native, desktop) + "; " + console_classification(native)
    marker = "m5-" + uuid4().hex
    source = "alpha alpha"
    callback = C.WINFUNCTYPE(W.BOOL, W.HWND, W.LPARAM)
    enum = bind(user, "EnumDesktopWindows", W.BOOL, W.HANDLE, callback, W.LPARAM)
    children = bind(user, "EnumChildWindows", W.BOOL, W.HWND, callback, W.LPARAM)
    title = bind(user, "GetWindowTextW", C.c_int, W.HWND, W.LPWSTR, C.c_int)
    close = bind(user, "PostMessageW", W.BOOL, W.HWND, W.UINT, W.WPARAM, W.LPARAM)
    handle = None
    try:
        with tempfile.TemporaryDirectory(prefix="input-m5-") as folder:
            path = Path(folder) / (marker + ".txt")
            path.write_text(source, encoding="utf-8")
            shell = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
            package = subprocess.check_output([str(shell), "-NoProfile", "-NonInteractive", "-Command",
                "(Get-AppxPackage Microsoft.WindowsNotepad).InstallLocation"], creationflags=subprocess.CREATE_NO_WINDOW)
            exe = Path(os.fsdecode(package.strip())) / "Notepad/Notepad.exe"
            if not exe.is_file():
                return "package unavailable"
            subprocess.Popen([str(exe), str(path)])
            deadline = time.monotonic() + 6
            while not handle and time.monotonic() < deadline:
                roots = []
                enum(desktop, callback(lambda hwnd, _: roots.append(hwnd) or True), 0)
                for hwnd in roots:
                    if native._class(hwnd) != "Notepad":
                        continue
                    name = C.create_unicode_buffer(260)
                    if title(hwnd, name, len(name)) and marker in name.value:
                        handle = hwnd
                        break
                time.sleep(.05)
            if not handle:
                return "no scratch document on private desktop"
            subs = []
            children(handle, callback(lambda hwnd, _: subs.append(hwnd) or True), 0)
            pid = W.DWORD()
            tid = native.thread(handle, C.byref(pid))
            image, created = native._process(pid.value)
            docs = [h for h in subs if document_profile(image, "Notepad", native._class(h)) and native.visible(h)]
            if len(docs) != 1:
                return "document unavailable"
            field = docs[0]
            value = C.create_unicode_buffer(32)
            reply = C.c_size_t()
            if not native.send(field, 0x0d, 32, C.addressof(value), 0x22, 300, C.byref(reply)) or value.value != source:
                return "scratch content unavailable"
            target = Target(pid.value, tid, handle, field, 6, 11, native.sequence(), created,
                            native.thread(field, None))
            if not native.send(field, 0xb1, 6, 11, 0x22, 300, C.byref(reply)):
                return "selection unavailable"
            actual_foreground = native.foreground() == handle
            # The UIA child must run on this desktop too. Never make it the input desktop.
            kind, selected = read_selection(target)
            if kind != "text" or selected != "alpha":
                return "UIA selection unavailable"
            integrated = private_job(native, target, Path(folder), selected)
            if not native.send(field, 0xb1, 6, 11, 0x22, 300, C.byref(reply)):
                return "selection unavailable"
            with ExitStack() as stack:
                from uia_guard import FieldGuard
                if not FieldGuard(stack, target).allowed():
                    return "UIA identity or safety unavailable"
                span = RichRange(stack, field)
                if not span.matches(6, 11) or span.text() != selected:
                    return "range unavailable"
                span.replace("bravo")
                if not span.contains_result(6, "bravo"):
                    return "unconfirmed replacement"
                span.replace("alpha")
                if not span.contains_result(6, "alpha"):
                    return "unconfirmed restoration"
            return ("UIA selection and addressed TOM replacement verified on private desktop; "
                    + ("foreground available; " if actual_foreground else "no private foreground; ")
                    + integrated + "; " + other_apps)
    finally:
        if handle:
            close(handle, 0x10, 0, 0)  # only the unique scratch window on this desktop


if __name__ == "__main__":
    if len(sys.argv) == 4 and sys.argv[1] == "--child":
        Path(sys.argv[3]).write_text(child(sys.argv[2]))
    else:
        print(run())
