"""Observe production overlay against the current Windows focus, using synthetic PCM."""

import argparse
from collections import Counter
import os
import subprocess
import ctypes
from ctypes import wintypes
from pathlib import Path
import sys

from PySide6.QtCore import QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLineEdit
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))
from audio_recorder import AudioRecorder
from overlay import Indicator


class ThreadInfo(ctypes.Structure):
    _fields_ = [
        ("size", wintypes.DWORD),
        ("flags", wintypes.DWORD),
        *((name, wintypes.HWND) for name in ("active", "focus", "capture", "menu", "move", "caret")),
        ("rectangle", wintypes.RECT),
    ]


def focus():
    win = ctypes.windll.user32
    win.GetForegroundWindow.restype = wintypes.HWND
    info = ThreadInfo()
    info.size = ctypes.sizeof(info)
    return (win.GetForegroundWindow(), info.focus if win.GetGUIThreadInfo(0, ctypes.byref(info)) else None)


def main(typing=False, uia=False):
    app = QApplication([])
    app.setQuitOnLastWindowClosed(False)
    recorder = AudioRecorder()
    recorder._buffer = np.zeros(256, dtype=np.float32)
    recorder._recording = True
    settings = {"overlay_corner": "right"}
    overlay = Indicator(settings, lambda: recorder.level)
    field = None
    if typing:
        field = QLineEdit()
        field.setWindowTitle("Local Input · synthetic focus probe")
        field.show()
        field.activateWindow()
        field.setFocus()
        QTest.qWait(180)
    observer = None
    if uia:
        observer = subprocess.Popen(
            [
                "powershell.exe",
                "-NoProfile",
                "-File",
                str(Path(__file__).with_name("observe_focus.ps1")),
                "-OverlayProcessId",
                str(os.getpid()),
            ],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            text=True,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
        if observer.stdout.readline().strip() != "ready":
            raise RuntimeError("focus_observer_unavailable")

    def observe_element(command):
        observer.stdin.write(command + "\n")
        observer.stdin.flush()
        return observer.stdout.readline().strip()

    element_states = []
    if observer:
        observe_element("baseline")
    initial = focus()
    owned_focus = bool(field and initial[0] == int(field.winId()))
    samples, visible = [], []

    def observe():
        if field is not None:
            QTest.keyClicks(field, "x")
        samples.append(focus())
        if observer:
            element_states.append(observe_element("sample"))
        if overlay.isVisible():
            visible.append(
                any(s.availableGeometry().contains(overlay.frameGeometry()) for s in app.screens())
            )

    delay = 0
    for screen in app.screens():

        def use_monitor(name=screen.name()):
            settings["overlay_screen"] = name

        QTimer.singleShot(delay, use_monitor)
        for state in (
            "Listening",
            "Queued",
            "Transcribing",
            "Processing",
            "Saved",
            "Fallback",
            "Error",
            "Cancelled",
        ):
            QTimer.singleShot(delay, lambda s=state: overlay.event_state("sample", s))
            QTimer.singleShot(delay + 65, observe)
            delay += 90

    def microphone():
        recorder._callback(np.full((64, 1), 0.3, dtype=np.float32), 64, None, None)

    QTimer.singleShot(10, microphone)
    QTimer.singleShot(delay, overlay.clear_terminal)

    def finish():
        observe()
        app.quit()

    QTimer.singleShot(delay + 145, finish)
    app.exec()
    stable = all(sample == initial for sample in samples)
    in_bounds = bool(visible) and all(visible)
    print(
        "screens",
        len(app.screens()),
        "dpr",
        [s.devicePixelRatio() for s in app.screens()],
        "observations",
        len(samples),
        "observable_foreground",
        bool(initial[0]),
        "observable_focus",
        bool(initial[1]),
        "unchanged",
        stable,
        "within_screen",
        in_bounds,
    )
    if observer:
        observer.stdin.close()
        observer.wait(timeout=3)
        print("uia", dict(Counter(element_states)))
    typed = field is None or field.text() == "x" * len(samples)
    if field is not None:
        print("owned_foreground", owned_focus, "synthetic_typing_complete", typed)
        field.close()
    return int(not (stable and in_bounds and typed) or "probe_process" in element_states and not typing)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--test-field", action="store_true", help="Open an isolated synthetic typing field")
    parser.add_argument("--uia", action="store_true", help="Compare the focused UI Automation runtime ID")
    args = parser.parse_args()
    sys.exit(main(args.test_field, args.uia))
