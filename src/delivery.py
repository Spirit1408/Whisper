"""Short-lived Windows delivery attempts owned by the dictation coordinator."""
from dataclasses import asdict
import json
import os
from pathlib import Path
import subprocess
import sys
import threading


def plain(text):
    # Rich content, embedded objects and control characters require their own policy.
    return isinstance(text, str) and 0 < len(text) <= 16384 and text.isprintable() and "\ufffc" not in text


class WindowsDelivery:
    def __init__(self, excluded):
        self.excluded = excluded

    def capture_cursor(self, foreground=None, recording_keys=()):
        if sys.platform != "win32" or self.excluded is None:
            return None
        from win_target import WindowsTarget
        native = WindowsTarget()
        tick = native.input_tick()
        app = native.foreground_app()
        if (not app or tick is None or app.pid == os.getpid() or foreground and foreground != app
                or Path(app.image).name.casefold() in self.excluded):
            return None
        attempt = CursorAttempt(subprocess.Popen(
            [sys.executable, "-B", "-u", str(Path(__file__).with_name("cursor_delivery.py"))],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            creationflags=subprocess.CREATE_NO_WINDOW))
        try:
            if attempt.exchange({"app": asdict(app), "tick": tick, "keys": recording_keys}, timeout=2) == "ready":
                return attempt
        except BaseException:
            attempt.close()
            raise
        attempt.close()
        return None

    def capture(self, *, foreground=None, selection=False, fallback=False, expected=None):
        if sys.platform != "win32" or self.excluded is None:
            return None
        from win_target import WindowsTarget
        native = WindowsTarget()
        tick = native.input_tick()
        target = native.capture(self.excluded)
        if (target is None or tick is None or expected is not None and target != expected
                or selection and not 0 < target.end - target.start <= 1024
                or foreground and (target.window, target.pid, target.process_start) != (
                    foreground.window, foreground.pid, foreground.created)):
            return None
        helper = subprocess.Popen(
            [sys.executable, "-B", "-u", str(Path(__file__).with_name("delivery_worker.py"))],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
        attempt = Attempt(helper)
        attempt.replacement_safe = native._class(target.field) == "RichEditD2DPT"
        try:
            packet = {"target": asdict(target), "input_tick": tick,
                      "selection": selection, "fallback": fallback,
                      "replace": attempt.replacement_safe}
            reply = attempt.exchange(packet, limit=16384, timeout=5)
            if selection and reply:
                method, _, payload = reply.partition(" ")
                if method in ("selected", "copied"):
                    attempt.selected = json.loads(payload)
                    attempt.replacement_safe &= method == "selected"
                    return attempt
            if reply == "ready" and not selection:
                return attempt
        except BaseException:
            attempt.close()
            raise
        attempt.close()
        return None


class Attempt:
    def __init__(self, process):
        self.process = process
        self.selected = None
        self.replacement_safe = True

    def exchange(self, packet, *, limit=40, timeout=1.5):
        # COM providers and even pipe writes can stall. The helper has no
        # autonomous send path and each request has a bounded response time.
        response = []

        def request():
            try:
                self.process.stdin.write(json.dumps(packet).encode("ascii") + b"\n")
                self.process.stdin.flush()
                response.append(self.process.stdout.readline(limit).strip().decode("ascii"))
            except (OSError, ValueError):
                pass

        io = threading.Thread(target=request, daemon=True)
        io.start()
        io.join(timeout)
        if io.is_alive():
            self.process.kill()
        return response[0] if response else None

    def verify(self):
        return self.replacement_safe and self.exchange("verify", timeout=4) == "ready"

    def deliver(self, text):
        if not self.replacement_safe or not plain(text):
            return "skipped"
        result = self.exchange({"text": text}, timeout=4)
        return result if result in ("confirmed", "paste_dispatched", "skipped") else "unknown"

    def close(self):
        try:
            self.process.stdin.close()  # EOF lets a healthy STA release its hooks and interfaces.
        except OSError:
            pass  # The timed-out helper may already have closed its end of the pipe.
        try:
            self.process.wait(timeout=0.2)
        except subprocess.TimeoutExpired:
            self.process.kill()
            self.process.wait()
        finally:
            self.process.stdout.close()


class CursorAttempt(Attempt):
    def deliver(self, text):
        result = self.exchange({"text": text}, timeout=4)
        return result if result in ("skipped", "paste_dispatched") else "unknown"
