"""One voice delivery to a retained editable UI Automation element on Windows."""
from contextlib import ExitStack
import ctypes as C
from ctypes import wintypes as W
import json
import sys
import unicodedata
import uuid
from queue import Empty, Queue
from threading import Thread
from time import monotonic, sleep

from input_policy import Foreground
from rich_edit import Interface, checked
from uia_guard import Variant
from win_target import WindowsTarget, bind


def interface(owner, slot, stack, types=(), args=()):
    ptr = C.c_void_p()
    checked(owner.call(slot, (*types, C.POINTER(C.c_void_p)), (*args, C.byref(ptr))))
    return Interface(ptr, stack)


def matches_bool(owner, slot, args, expected):
    flag = W.BOOL()
    checked(owner.call(slot, (C.c_void_p,) * len(args) + (C.POINTER(W.BOOL),), (*args, C.byref(flag))))
    return bool(flag.value) == expected


class Editor:
    def __init__(self, stack, app):
        ole = C.OleDLL("ole32")
        checked(ole.CoInitializeEx(None, 0))
        stack.callback(ole.CoUninitialize)
        ptr = C.c_void_p()
        clsid = uuid.UUID("ff48dba4-60ef-4201-aa87-54103eef594e").bytes_le
        iid = uuid.UUID("30cbe57d-d9d0-452a-ab13-7ac5ac4825ee").bytes_le
        checked(ole.CoCreateInstance(clsid, None, 1, iid, C.byref(ptr)))
        self.uia = Interface(ptr, stack)
        self.clear = bind(C.OleDLL("oleaut32"), "VariantClear", W.LONG, C.POINTER(Variant))
        self.app = app
        self.focus_condition = None
        # Chromium may initially expose only the host pane while it enables accessibility.
        deadline = monotonic() + .45
        while True:
            with ExitStack() as candidate:
                self.node = self.focused(candidate)
                if self.node.number(21) not in (50032, 50033) or monotonic() >= deadline:
                    stack.enter_context(candidate.pop_all())
                    break
            sleep(.03)
        if not self.permitted():
            raise ValueError("ineligible_editor")
        self.text = self.pattern(10014, stack)  # UIA_TextPatternId
        self.value = self.pattern(10002, stack)  # UIA_ValuePatternId
        if self.node.number(21) != 50004 and not self.text:
            raise ValueError("missing_text_pattern")
        self.selection = self.range(stack) if self.text else None
        if not self.writable() or not (self.selection or self.value):
            raise ValueError("unsupported_editor")

    def focused(self, stack):
        node = interface(self.uia, 8, stack)  # GetFocusedElement
        if node.number(21) != 50032 or node.number(20) != self.app.pid:
            return node
        handle = W.HWND()
        checked(node.call(36, (C.POINTER(W.HWND),), (C.byref(handle),)))
        if handle.value != self.app.window:
            return node
        # Qt can report its native window as focused while its virtual editor
        # also has HasKeyboardFocus. Require exactly one focused Edit below it.
        if self.focus_condition is None:
            def condition(prop, kind, value):
                variant = Variant(kind=kind)
                C.c_int32.from_address(C.addressof(variant) + Variant.payload.offset).value = value
                return interface(self.uia, 23, self.uia.stack, (W.LONG, Variant), (prop, variant))
            focused = condition(30008, 11, -1)
            edit = condition(30003, 3, 50004)
            self.focus_condition = interface(self.uia, 25, self.uia.stack, (C.c_void_p, C.c_void_p),
                                             (focused.pointer, edit.pointer))
        matches = interface(node, 6, stack, (W.LONG, C.c_void_p), (4, self.focus_condition.pointer))
        if matches.number(3) == 1:
            return interface(matches, 4, stack, (W.LONG,), (0,))
        return node

    def permitted(self):
        # Chromium also exposes a contenteditable div as Group. All three must
        # independently advertise a writable editor pattern, focus and password status.
        if self.node.number(20) != self.app.pid or self.node.number(21) not in (50004, 50026, 50030):
            return False
        password = Variant()
        try:
            # GetCurrentPropertyValueEx(ignoreDefault=True). Missing password metadata fails closed.
            checked(self.node.call(11, (W.LONG, W.BOOL, C.POINTER(Variant)), (30019, True, C.byref(password))))
            flag = C.c_int16.from_address(C.addressof(password) + Variant.payload.offset).value
            return password.kind == 11 and flag == 0 and self.node.number(26) and self.node.number(28)
        finally:
            self.clear(C.byref(password))

    def pattern(self, pattern_id, stack):
        ptr = C.c_void_p()
        hr = self.node.call(16, (W.LONG, C.POINTER(C.c_void_p)), (pattern_id, C.byref(ptr)))
        return Interface(ptr, stack) if hr == 0 and ptr else None

    def range(self, stack):
        ranges = interface(self.text, 5, stack)  # GetSelection, no text retrieval
        if ranges.number(3) != 1:
            raise ValueError("ambiguous_selection")
        return interface(ranges, 4, stack, (W.LONG,), (0,))

    def writable(self):
        if self.value:
            return self.value.number(5) == 0  # CurrentIsReadOnly
        attr = Variant()
        try:
            if self.selection is None:
                return False
            checked(self.selection.call(9, (W.LONG, C.POINTER(Variant)), (40015, C.byref(attr))))
            return attr.kind == 11 and not C.c_int16.from_address(C.addressof(attr) + Variant.payload.offset).value
        finally:
            self.clear(C.byref(attr))

    def current(self):
        with ExitStack() as stack:
            other = self.focused(stack)
            if not matches_bool(self.uia, 3, (self.node.pointer, other.pointer), True):
                return False
            if not self.permitted() or not self.writable():
                return False
            return not self.selection or matches_bool(self.selection, 4, (self.range(stack).pointer,), True)

    def covers_plain_field(self):
        # SetValue is safe for a whole plain Edit. Never read or reconstruct neighbouring text.
        if not self.value or self.node.number(21) != 50004:
            return False
        with ExitStack() as stack:
            if self.selection:
                document = interface(self.text, 7, stack)
                if matches_bool(self.selection, 4, (document.pointer,), True):
                    return True
            # Some providers give an empty editor a document range with a placeholder.
            # Ask UIA whether this element matches Value == ""; never fetch the field's value.
            empty = Variant(kind=8)  # VT_BSTR, null BSTR is the empty string.
            condition = interface(self.uia, 23, stack, (W.LONG, Variant), (30045, empty))
            ptr = C.c_void_p()
            checked(self.node.call(5, (W.LONG, C.c_void_p, C.POINTER(C.c_void_p)),
                                   (1, condition.pointer, C.byref(ptr))))  # TreeScope_Element
            if ptr:
                Interface(ptr, stack)
                return True
            return False

    def set_value(self, text):
        ole = C.WinDLL("oleaut32")
        allocate = bind(ole, "SysAllocString", C.c_void_p, W.LPCWSTR)
        free = bind(ole, "SysFreeString", None, C.c_void_p)
        value = allocate(text)
        if not value:
            raise MemoryError
        try:
            checked(self.value.call(3, (C.c_void_p,), (value,)))
        finally:
            free(value)


class RawDevice(C.Structure):
    _fields_ = [("page", W.WORD), ("usage", W.WORD), ("flags", W.DWORD), ("target", W.HWND)]


class RawHeader(C.Structure):
    _fields_ = [("kind", W.DWORD), ("size", W.DWORD), ("device", W.HANDLE), ("param", W.WPARAM)]


class FocusEvents:
    """Latch changes, including a switch away and back inside the same top-level HWND."""
    def __init__(self, stack, native, app, field, recording_keys):
        self.changed = False
        callback_type = C.WINFUNCTYPE(None, W.HANDLE, W.DWORD, W.HWND, W.LONG, W.LONG, W.DWORD, W.DWORD)

        @callback_type
        def event(hook, kind, hwnd, obj, child, thread, stamp):
            if kind == 3:
                self.changed |= hwnd != app.window
            elif kind == 0x8001:  # destruction of the native focus container
                self.changed |= hwnd == field and obj == 0
            elif kind == 0x800c:  # e.g. a tab changing the window title
                self.changed |= hwnd == app.window and obj == 0
            else:
                self.changed = True

        self.callback = event
        # A messenger may reuse one editor across chats. Clicking or pressing a
        # different key revokes the attempt even if UIA reports the same node.
        # Observe only during this pending dictation. Never translate or retain input.
        create = bind(native.user, "CreateWindowExW", W.HWND, W.DWORD, W.LPCWSTR, W.LPCWSTR, W.DWORD,
                      C.c_int, C.c_int, C.c_int, C.c_int, W.HWND, W.HMENU, W.HINSTANCE, C.c_void_p)
        sink = create(0, "STATIC", None, 0, 0, 0, 0, 0, -3, None, None, None)  # HWND_MESSAGE
        if not sink:
            raise OSError("input_guard_unavailable")
        stack.callback(bind(native.user, "DestroyWindow", W.BOOL, W.HWND), sink)
        devices = (RawDevice * 2)(RawDevice(1, 2, 0x100, sink), RawDevice(1, 6, 0x100, sink))
        register = bind(native.user, "RegisterRawInputDevices", W.BOOL, C.POINTER(RawDevice), W.UINT, W.UINT)
        if not register(devices, len(devices), C.sizeof(RawDevice)):
            raise OSError("input_guard_unavailable")
        remove_devices = (RawDevice * 2)(RawDevice(1, 2, 1, None), RawDevice(1, 6, 1, None))
        stack.callback(register, remove_devices, len(remove_devices), C.sizeof(RawDevice))
        self.recording_keys = frozenset(recording_keys)
        self.raw = bind(native.user, "GetRawInputData", W.UINT, W.HANDLE, W.UINT, C.c_void_p,
                        C.POINTER(W.UINT), W.UINT)
        install = bind(native.user, "SetWinEventHook", W.HANDLE, W.DWORD, W.DWORD, W.HMODULE,
                       callback_type, W.DWORD, W.DWORD, W.DWORD)
        remove = bind(native.user, "UnhookWinEvent", W.BOOL, W.HANDLE)
        # Foreground, mouse capture start, focus, selectable items, invoked controls, name and destruction.
        for first, last in ((3, 3), (8, 8), (0x8005, 0x8009), (0x8013, 0x8013),
                            (0x800c, 0x800c), (0x8001, 0x8001)):
            hook = install(first, last, None, event, 0 if first == 3 else app.pid, 0, 0)
            if not hook:
                raise OSError("focus_guard_unavailable")
            stack.callback(remove, hook)
        self.peek = bind(native.user, "PeekMessageW", W.BOOL, C.POINTER(W.MSG), W.HWND, W.UINT, W.UINT, W.UINT)
        self.dispatch = bind(native.user, "DispatchMessageW", W.LPARAM, C.POINTER(W.MSG))

    def unchanged(self):
        msg = W.MSG()
        while self.peek(C.byref(msg), None, 0, 0, 1):
            if msg.message == 0xff and not self.changed:  # WM_INPUT
                self.changed = self.interrupted(msg.lParam)
            self.dispatch(C.byref(msg))
        return not self.changed

    def interrupted(self, handle):
        packet = C.create_string_buffer(64)
        size = W.UINT(C.sizeof(packet))
        header = C.sizeof(RawHeader)
        length = self.raw(handle, 0x10000003, packet, C.byref(size), header)  # RID_INPUT
        if length < header + 8 or length > len(packet):
            return True
        kind = RawHeader.from_buffer(packet).kind
        if kind == 0:
            # RAWMOUSE.usButtonFlags. Ordinary pointer motion is harmless.
            return W.WORD.from_buffer(packet, header + 4).value != 0
        if kind == 1:
            # RAWKEYBOARD.VKey. Only compare against the active recording chord.
            return W.WORD.from_buffer(packet, header + 6).value not in self.recording_keys
        return True


class KeyboardInput(C.Structure):
    _fields_ = [("vk", W.WORD), ("scan", W.WORD), ("flags", W.DWORD),
                ("time", W.DWORD), ("extra", C.c_size_t)]


class MouseInput(C.Structure):
    _fields_ = [("x", W.LONG), ("y", W.LONG), ("data", W.DWORD), ("flags", W.DWORD),
                ("time", W.DWORD), ("extra", C.c_size_t)]


class InputData(C.Union):
    _fields_ = [("key", KeyboardInput), ("mouse", MouseInput)]


class Input(C.Structure):
    _fields_ = [("type", W.DWORD), ("data", InputData)]


def unicode_events(text):
    raw = text.encode("utf-16-le")
    events = (Input * len(raw))()
    for i in range(0, len(raw), 2):
        unit = raw[i] | raw[i + 1] << 8
        for j, flags in ((i, 4), (i + 1, 6)):  # KEYEVENTF_UNICODE, optionally KEYUP
            events[j].type = 1
            events[j].data.key = KeyboardInput(0, unit, flags, 0, 0)
    return events


def acceptable(text):
    return (isinstance(text, str) and 0 < len(text) <= 16384 and "\ufffc" not in text
            and all(unicodedata.category(c) not in ("Cc", "Cs") or c in "\n\r\t" for c in text))


class CursorTarget:
    def __init__(self, stack, native, app, tick, recording_keys=()):
        self.native, self.app = native, app
        if native.foreground_app() != app:
            raise ValueError("recipient_changed")
        if native._class(app.window) in ("ConsoleWindowClass", "CASCADIA_HOSTING_WINDOW_CLASS"):
            raise ValueError("terminal_window")
        self.field = self.focus()
        if not self.field:
            raise ValueError("missing_focus")
        self.editor = Editor(stack, app)
        self.events = FocusEvents(stack, native, app, self.field, recording_keys)
        self.key = bind(native.user, "GetAsyncKeyState", C.c_short, C.c_int)
        self.send = bind(native.user, "SendInput", W.UINT, W.UINT, C.POINTER(Input), C.c_int)
        if native.input_tick() != tick or not self.valid():
            raise ValueError("recipient_changed")

    def focus(self):
        native, app = self.native, self.app
        thread = native.thread(app.window, None)
        field = native._focused_field(thread, app.window)
        pid = W.DWORD()
        if (field and native.root(field, 2) == app.window and native.thread(field, C.byref(pid))
                and pid.value == app.pid and native.visible(field) and native.enabled(field)):
            field_class = native._class(field).casefold()
            if field_class == "edit" or field_class.startswith("richedit"):
                password = C.c_size_t()
                if (native.style(field, -16) & (0x20 | 0x800)
                        or not native.send(field, 0xd2, 0, 0, 0x22, 80, C.byref(password)) or password.value):
                    return None
            return field
        return None

    def valid(self):
        return (self.native.foreground_app() == self.app and self.focus() == self.field
                and self.events.unchanged() and self.editor.current()
                and self.events.unchanged() and self.focus() == self.field and self.native.foreground() == self.app.window)

    def deliver(self, text):
        if not acceptable(text) or not self.valid():
            return "skipped"
        if any(c in text for c in "\r\n\t"):
            if self.editor.covers_plain_field():
                if not self.valid() or not self.editor.covers_plain_field():
                    return "skipped"
                self.editor.set_value(text)
                return "paste_dispatched"
            # Do not synthesize Return or Tab in a chat. Preserve visible line breaks
            # as Unicode line separators; a literal tab needs a lossless manual paste.
            if "\t" in text:
                return "skipped"
            text = text.replace("\r\n", "\n").replace("\r", "\n").replace("\n", "\u2028")
        events = unicode_events(text)
        if not self.valid() or any(self.key(k) & 0x8000 for k in (0x10, 0x11, 0x12, 0x5b, 0x5c)):
            return "skipped"
        count = self.send(len(events), events, C.sizeof(Input))
        if count == len(events):
            return "paste_dispatched"
        return "unknown" if count else "skipped"


def serve():
    status = "skipped"
    try:
        with ExitStack() as stack:
            request = json.loads(sys.stdin.buffer.readline())
            target = CursorTarget(stack, WindowsTarget(), Foreground(**request["app"]), request["tick"],
                                  request["keys"])
            commands = Queue()
            def read_commands():
                try:
                    for line in sys.stdin.buffer:
                        message = json.loads(line)
                        commands.put(message)
                        if message != "verify":
                            return
                except (ValueError, OSError):
                    pass
                finally:
                    commands.put(None)
            Thread(target=read_commands, daemon=True).start()
            print("ready", flush=True)
            changed = False
            while True:
                try:
                    command = commands.get(timeout=None if changed else .06)
                except Empty:
                    # A virtual editor can lose and regain focus inside the same HWND.
                    # Keep observing its retained UIA identity while inference is running.
                    if not changed:
                        changed = not target.valid()
                        if changed:
                            stack.close()
                    continue
                if command is None:
                    return
                if command == "verify":
                    changed = changed or not target.valid()
                    if changed:
                        stack.close()
                    print("skipped" if changed else "ready", flush=True)
                elif isinstance(command, dict) and "text" in command:
                    if changed:
                        return
                    status = "unknown"
                    status = target.deliver(command["text"])
                    return
                else:
                    return
    except Exception:
        pass  # Providers may include window content in diagnostic messages.
    finally:
        print(status, flush=True)


if __name__ == "__main__":
    serve()
