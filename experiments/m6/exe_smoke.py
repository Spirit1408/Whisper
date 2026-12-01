"""Run release UI Automation on a private desktop. Never enumerate unrelated windows."""
import argparse
import ctypes as C
from ctypes import wintypes as W
from contextlib import closing
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "experiments/m5"))
sys.path.insert(0, str(ROOT / "src"))
from notepad_probe import Startup
from win_target import WindowsTarget, bind


def run(executable, folder, smart=False, gpu=False):
    native = WindowsTarget()
    name = "m6-" + uuid4().hex
    create = bind(native.user, "CreateDesktopW", W.HANDLE, W.LPCWSTR, W.LPCWSTR, C.c_void_p,
                  W.DWORD, W.DWORD, C.c_void_p)
    desktop = create(name, None, None, 0, 0x1ff, None)
    if not desktop:
        raise OSError("Private desktop unavailable")
    try:
        shell = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
        marker = folder / "m6-test-profile"
        marker.touch(exist_ok=False)
        if smart:
            from history import HistoryStore
            with closing(HistoryStore(folder / "artifacts.sqlite3", folder)) as store:
                store.set_preference("active_preset", "strict")
                store.set_preference("lm_model", "qwen2.5-14b-instruct")
        script = Path(__file__).with_suffix(".ps1")
        # subprocess.STARTUPINFO lacks lpDesktop on CPython 3.11.
        report = folder / "status.txt"
        def literal(value):
            return "'" + str(value).replace("'", "''") + "'"
        command = ("$ErrorActionPreference='Stop'; try { & " + literal(script) + " -Exe "
                   + literal(executable) + " -TestDirectory " + literal(folder)
                   + (" -Smart" if smart else "") + (" -Gpu" if gpu else "")
                   + " | Out-File -Encoding UTF8 " + literal(report)
                   + " } catch { $_.Exception.Message | Out-File -Append -Encoding UTF8 "
                   + literal(report) + "; exit 1 }")
        cmd = subprocess.list2cmdline([str(shell), "-NoLogo", "-NoProfile", "-NonInteractive", "-Command", command])
        class Process(C.Structure):
            _fields_ = [("process", W.HANDLE), ("thread", W.HANDLE), ("pid", W.DWORD), ("tid", W.DWORD)]
        kernel = C.WinDLL("kernel32", use_last_error=True)
        start = Startup(size=C.sizeof(Startup), desktop=name)
        info = Process()
        create_proc = bind(kernel, "CreateProcessW", W.BOOL, W.LPCWSTR, W.LPWSTR, C.c_void_p, C.c_void_p,
                           W.BOOL, W.DWORD, C.c_void_p, W.LPCWSTR, C.POINTER(Startup), C.POINTER(Process))
        if not create_proc(str(shell), C.create_unicode_buffer(cmd), None, None, False, subprocess.CREATE_NO_WINDOW,
                           None, None, C.byref(start), C.byref(info)):
            raise C.WinError(C.get_last_error())
        close = bind(kernel, "CloseHandle", W.BOOL, W.HANDLE)
        try:
            timeout_ms = 135000 if gpu else 75000
            if bind(kernel, "WaitForSingleObject", W.DWORD, W.HANDLE, W.DWORD)(info.process, timeout_ms):
                raise RuntimeError("Private UI automation timed out")
            status = W.DWORD()
            bind(kernel, "GetExitCodeProcess", W.BOOL, W.HANDLE, C.POINTER(W.DWORD))(info.process, C.byref(status))
            if report.is_file():
                print(report.read_text(encoding="utf-8-sig").strip())
            if status.value:
                raise RuntimeError("Private EXE acceptance failed")
        finally:
            close(info.thread)
            close(info.process)
        with closing(sqlite3.connect(f"file:{(folder / 'artifacts.sqlite3').as_posix()}?mode=ro", uri=True)) as db:
            assert db.execute("PRAGMA quick_check").fetchone() == ("ok",)
            rows = db.execute("SELECT a.original_text, j.delivery FROM artifacts a JOIN jobs j ON j.id=a.id").fetchall()
            assert rows == [("Synthetic release note 418.", "not_requested")], "Unexpected persisted result"
            if smart:
                assert db.execute("SELECT preset_id,text FROM results").fetchall() == [("strict", rows[0][0])]
            else:
                assert db.execute("SELECT favorite,trashed FROM artifacts").fetchall() == [(1,0)]
                assert db.execute("SELECT preset_id,text,manual FROM results").fetchall() == [
                    ("raw", "Edited synthetic entry 418.", 1)]
        print("PASS one durable artifact after crash; no replay")
    finally:
        bind(native.user, "CloseDesktop", W.BOOL, W.HANDLE)(desktop)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("exe", type=Path)
    parser.add_argument("--smart", action="store_true", help="Use already resident Qwen2.5")
    parser.add_argument("--gpu", action="store_true", help="Require the cached Whisper model to warm up in the EXE")
    opts = parser.parse_args()
    with TemporaryDirectory(prefix="workspace-rc-") as temp:
        run(opts.exe.resolve(strict=True), Path(temp), opts.smart, opts.gpu)
