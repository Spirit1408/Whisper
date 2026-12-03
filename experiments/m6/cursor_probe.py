"""Exercise cursor delivery only in disposable, owned browser windows and a Qt draft."""
import argparse
from contextlib import closing
import ctypes as C
from ctypes import wintypes as W
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
from uuid import uuid4
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[2]
runtime = Path(sys.executable).parent
sys.path.insert(0, str((runtime if (runtime / "python311._pth").is_file() else ROOT) / "src"))
from delivery import WindowsDelivery
from win_target import WindowsTarget, bind

TEXT = "café Тест 🙂"
MULTI = "first\nsecond"
HTML = r"""<!doctype html><meta charset=utf-8><title>MARKER</title>
<form><input id=single><textarea id=multi></textarea><div id=rich contenteditable=true></div>
<input id=secret type=password><input id=locked readonly><input id=other></form>
<script>
const id = location.hash.slice(1), el = document.getElementById(id) || single;
el.setAttribute('aria-label', 'RC fixture editor');
let sent = false;
let ready = false;
window.addEventListener('focus', () => { if (!ready) el.focus(); });
document.querySelector('form').onsubmit = e => { e.preventDefault(); sent = true; };
document.onkeydown = e => { if (e.key === 'Enter') sent = true; };
if (id === 'rich') el.innerHTML = '<b>left</b>right';
if (id === 'single') el.value = 'leftXright';
el.focus();
if (id === 'single') el.setSelectionRange(4,5);
if (id === 'rich') window.getSelection().collapse(el.firstChild.firstChild, 4);
if (id === 'away') setInterval(() => {
    const cmd = document.createElement('script');
    cmd.src = 'command.js?t=' + Date.now();
    cmd.onload = () => cmd.remove();
    document.head.append(cmd);
}, 120);
const expected = id === 'multi' ? 'first\nsecond' : 'leftSAMPLEright';
setInterval(() => {
    if (!ready && document.hasFocus() && document.activeElement === el) {
        ready = true; document.title = 'MARKER-ready';
    }
    const text = el.isContentEditable ? el.textContent : el.value;
    if (!sent && text === expected && (id !== 'rich' || el.querySelector('b'))) document.title = 'MARKER-ok';
}, 50);
</script>"""


def wait_for(check, timeout=6):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        result = check()
        if result:
            return result
        time.sleep(.05)
    raise RuntimeError("test window or expected result unavailable")


def native_trial(command, marker, case, second_tab=None, control=None):
    native = WindowsTarget()
    read = bind(native.user, "GetWindowTextW", C.c_int, W.HWND, W.LPWSTR, C.c_int)
    title = C.create_unicode_buffer(160)
    close = bind(native.user, "PostMessageW", W.BOOL, W.HWND, W.UINT, W.WPARAM, W.LPARAM)
    visit_type = C.WINFUNCTYPE(W.BOOL, W.HWND, W.LPARAM)
    enumerate_windows = bind(native.user, "EnumWindows", W.BOOL, visit_type, W.LPARAM)
    activate = bind(native.user, "SetForegroundWindow", W.BOOL, W.HWND)
    output = subprocess.PIPE if case == "qt" else subprocess.DEVNULL
    with subprocess.Popen(command, stdout=output, stderr=subprocess.DEVNULL) as proc:
        window = None
        requested_focus = False
        try:
            owner = int(proc.stdout.readline()) if case == "qt" else proc.pid
            @visit_type
            def find_window(hwnd, unused):
                nonlocal window
                pid = W.DWORD()
                native.thread(hwnd, C.byref(pid))
                if pid.value == owner and read(hwnd, title, len(title)) and title.value.startswith(marker):
                    window = hwnd
                    return False
                return True

            def owned():
                nonlocal requested_focus
                if not window:
                    enumerate_windows(find_window, 0)
                if window and native.foreground() != window:
                    activate(window)
                    if native.foreground() != window and not requested_focus:
                        requested_focus = True
                        native.user.ShowWindow(W.HWND(window), 6)
                        native.user.ShowWindow(W.HWND(window), 9)
                        script = ("Add-Type -AssemblyName UIAutomationClient,UIAutomationTypes; "
                                  "$type = [Windows.Automation.AutomationElement]; "
                                  f"$root = $type::FromHandle([IntPtr]{window}); $root.SetFocus(); "
                                  "$name = [Windows.Automation.PropertyCondition]::new("
                                  "$type::NameProperty,'RC fixture editor'); "
                                  "$edit = $root.FindFirst([Windows.Automation.TreeScope]::Descendants,$name); "
                                  "if ($edit) { $edit.SetFocus() }")
                        subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script],
                                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=4,
                                       creationflags=subprocess.CREATE_NO_WINDOW)
                app = native.foreground_app()
                if app and app.pid == owner and read(app.window, title, len(title)) and title.value.startswith(marker):
                    return app
            app = wait_for(owned)
            window = app.window
            if case != "qt":
                wait_for(lambda: read(window, title, len(title)) and title.value.startswith(marker + "-ready"))
            time.sleep(.25)
            clipboard = native.sequence()
            attempt = WindowsDelivery(frozenset()).capture_cursor(app)
            if case in ("secret", "locked"):
                if attempt:
                    attempt.close()
                    raise AssertionError("protected field accepted")
            else:
                if not attempt:
                    raise AssertionError("test field rejected: " + case)
                try:
                    if case == "tab":
                        subprocess.run(second_tab, timeout=8, check=True, stdout=subprocess.DEVNULL,
                                       stderr=subprocess.DEVNULL)
                        wait_for(lambda: read(window, title, len(title)) and title.value.startswith("second-" + marker))
                    elif case == "away":
                        control.write_text("if (!window.switched) { window.switched = true; "
                                           "other.focus(); setTimeout(() => single.focus(), 250); }", encoding="ascii")
                        time.sleep(1)
                    if case in ("tab", "away"):
                        assert not attempt.verify() and attempt.deliver(TEXT) == "skipped"
                    else:
                        payload = MULTI if case in ("multi", "qt") else TEXT
                        from dictation import Coordinator
                        from history import HistoryStore
                        with tempfile.TemporaryDirectory() as scratch:
                            profile = Path(scratch)
                            with closing(HistoryStore(profile / "artifacts.sqlite3", profile)) as store:
                                results = []
                                jobs = Coordinator(store, results.append)
                                job = jobs.admit(SimpleNamespace(enabled=False), auto=True, target=attempt)
                                try:
                                    jobs.run(job, None, lambda audio: payload)
                                    row = store.entry(job.id)
                                    assert (row["original"], row["delivery"]) == (payload, "paste_dispatched")
                                    assert len(results) == 1
                                finally:
                                    jobs.release(job)
                                    attempt = None
                        wait_for(lambda: read(window, title, len(title)) and title.value.startswith(marker + "-ok"))
                finally:
                    if attempt:
                        attempt.close()
            assert native.sequence() == clipboard, "Clipboard changed during test"
            print("PASS", case, flush=True)
        finally:
            if window:
                close(window, 0x10, 0, 0)
            try:
                proc.wait(3)
            except subprocess.TimeoutExpired:
                proc.terminate()
                proc.wait(5)


def qt_host(marker):
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QApplication, QTextEdit, QWidget, QVBoxLayout
    class Draft(QTextEdit):
        submitted = False
        def keyPressEvent(self, event):
            if event.key() in (Qt.Key_Return, Qt.Key_Enter):
                self.submitted = True
            super().keyPressEvent(event)
    app = QApplication([])
    window = QWidget()
    window.setWindowTitle(marker)
    draft = Draft(window)
    draft.setAccessibleName("RC fixture editor")
    QVBoxLayout(window).addWidget(draft)
    draft.setPlainText("prefix ")
    draft.moveCursor(draft.textCursor().MoveOperation.End)
    def changed():
        if draft.toPlainText() == "prefix " + MULTI and not draft.submitted:
            window.setWindowTitle(marker + "-ok")
    draft.textChanged.connect(changed)
    window.show()
    window.raise_()
    window.activateWindow()
    draft.setFocus()
    window.setFocusProxy(draft)
    print(os.getpid(), flush=True)
    return app.exec()


def run(browser, cases):
    for case in cases:
        marker = "rc-paste-" + uuid4().hex
        if case == "qt":
            native_trial([sys.executable, "-B", __file__, "--qt-host", marker], marker, case)
            continue
        with tempfile.TemporaryDirectory(prefix="cursor-test-", ignore_cleanup_errors=True) as directory:
            folder = Path(directory)
            page = folder / "fixture.html"
            page.write_text(HTML.replace("MARKER", marker).replace("SAMPLE", TEXT), encoding="utf-8")
            other = folder / "second.html"
            control = folder / "command.js"
            control.write_text("", encoding="ascii")
            other.write_text("<title>second-" + marker + "</title><input autofocus>", encoding="utf-8")
            args = [str(browser), "--user-data-dir=" + str(folder / "profile"), "--no-first-run",
                    "--no-default-browser-check", "--disable-sync", "--disable-background-networking",
                    "--disable-component-update", "--disable-extensions", "--disable-background-mode",
                    "--proxy-server=127.0.0.1:9", "--host-resolver-rules=MAP * ~NOTFOUND"]
            url = page.as_uri() + "#" + case
            launch = [*args, "--new-window", url] if case == "tab" else [*args, "--app=" + url]
            native_trial(launch, marker, case, [*args, other.as_uri()], control)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--qt-host")
    parser.add_argument("--browser", type=Path,
                        default=Path(os.environ["ProgramFiles"]) / "Google/Chrome/Application/chrome.exe")
    parser.add_argument("cases", nargs="*", default=["single", "multi", "rich", "secret", "locked", "away", "tab", "qt"])
    args = parser.parse_args()
    if args.qt_host:
        sys.exit(qt_host(args.qt_host))
    run(args.browser, args.cases)

