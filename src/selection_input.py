"""Inspect a single allowlisted document on explicit invocation."""
import base64
from pathlib import Path
import os
import subprocess


def read_selection(target):
    # Windows PowerShell's installed UIAutomationClient avoids a new runtime dependency.
    shell = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    script = Path(__file__).with_name("selection_uia.ps1")
    try:
        result = subprocess.run(
            [str(shell), "-NoLogo", "-NoProfile", "-NonInteractive", "-File", str(script),
             str(target.field), str(target.pid), str(target.end - target.start), str(target.start)],
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            creationflags=subprocess.CREATE_NO_WINDOW, timeout=3, check=True,
        )
        status = result.stdout.strip()
        if status == b"no-pattern":
            return status.decode(), None
        if status.startswith(b"text ") and len(status) < 4096:
            return "text", base64.b64decode(status[5:], validate=True).decode("utf-16-le")
    except (OSError, ValueError, subprocess.SubprocessError):
        pass
    return "denied", None
