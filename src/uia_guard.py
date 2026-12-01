"""Read only security and identity properties from one retained Windows UIA node."""
import ctypes as C
from ctypes import wintypes as W

from rich_edit import checked
from win_target import bind


class Variant(C.Structure):
    _fields_ = [("kind", W.WORD), ("reserved", W.WORD * 3), ("payload", C.c_void_p * 2)]


class FieldGuard:
    def __init__(self, stack, target):
        ole = C.OleDLL("ole32")
        checked(ole.CoInitializeEx(None, 2))
        stack.callback(ole.CoUninitialize)
        core = C.WinDLL("UIAutomationCore")
        node = C.c_void_p()
        checked(bind(core, "UiaNodeFromHandle", W.LONG, W.HWND, C.POINTER(C.c_void_p))(
            target.field, C.byref(node)))
        if not node:
            raise ValueError("uia_unavailable")
        stack.callback(bind(core, "UiaNodeRelease", W.BOOL, C.c_void_p), node)
        self.node = node
        self.target = target
        self.get = bind(core, "UiaGetPropertyValue", W.LONG, C.c_void_p, C.c_int, C.POINTER(Variant))
        self.clear = bind(C.OleDLL("oleaut32"), "VariantClear", W.LONG, C.POINTER(Variant))

    def matches(self, prop, kind, expected):
        value = Variant()
        try:
            checked(self.get(self.node, prop, C.byref(value)))
            if value.kind != kind:
                return False
            address = C.addressof(value) + Variant.payload.offset
            actual = (C.c_int16 if kind == 11 else C.c_uint32).from_address(address).value
            return actual == expected
        finally:
            self.clear(C.byref(value))

    def allowed(self):
        # UIA_IsPassword, IsEnabled, ProcessId and NativeWindowHandle. Unsupported
        # properties are reserved objects, hence a different VARIANT type.
        return (self.matches(30019, 11, 0) and self.matches(30010, 11, -1)
                and self.matches(30002, 3, self.target.pid)
                and self.matches(30020, 3, self.target.field & 0xffffffff))
