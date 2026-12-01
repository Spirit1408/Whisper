"""Capture only at the user's command, before any workspace window takes focus."""
from dataclasses import dataclass
import os
from pathlib import PureWindowsPath

from clipboard_input import read_plain_clipboard
from input_policy import Foreground, InputText
from win_target import WindowsTarget


@dataclass
class CommandContext:
    app: Foreground | None = None
    target: object | None = None
    selected: str | None = None
    sequence: int = 0
    permitted: bool = False

    @property
    def replace_allowed(self):
        return self.app is not None and self.target is not None and self.target.replacement_safe

    def close(self):
        if self.target:
            self.target.close()
            self.target = None


def capture_command(delivery, source):
    native = WindowsTarget()
    app = native.foreground_app()
    context = CommandContext(app=app, sequence=native.sequence())
    if (not app or delivery.excluded is None
            or PureWindowsPath(app.image).name.casefold() in delivery.excluded):
        return context
    if app.pid == os.getpid():
        # Only explicit workspace clipboard commands read from this branch.
        context.permitted = source != "selection"
        return context
    expected = native.capture(delivery.excluded)
    if expected is None or context.sequence != expected.clipboard_sequence:
        return context
    if source in ("selection", "palette"):
        context.target = delivery.capture(foreground=app, selection=True, fallback=source == "selection", expected=expected)
        if context.target:
            context.selected = context.target.selected
    if source in ("clipboard", "palette") and context.target is None:
        context.target = delivery.capture(foreground=app, expected=expected)
    context.permitted = context.target is not None and native.sequence() == context.sequence
    return context


def read_command(source, context, excluded):
    if not context.permitted or not context.app or excluded is None:
        raise ValueError("Input unavailable")
    if PureWindowsPath(context.app.image).name.casefold() in excluded:
        raise ValueError("Input unavailable")
    if source == "selection":
        text = context.selected
    elif source == "clipboard":
        text = read_plain_clipboard(context.sequence, excluded)
    else:
        raise ValueError("Input unavailable")
    return InputText(source, text)
