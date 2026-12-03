"""Thread-owned Windows registrations and release tracking for the configured keys."""
import ctypes as C
from ctypes import wintypes as W
from dataclasses import dataclass
from string import ascii_lowercase, digits

from PySide6.QtCore import QAbstractNativeEventFilter, QTimer
from PySide6.QtWidgets import QApplication
from presets import valid_id


MODIFIERS = {"alt": 1, "ctrl": 2, "shift": 4, "windows": 8}
MOD_KEYS = {"alt": (0xA4, 0xA5), "ctrl": (0xA2, 0xA3),
            "shift": (0xA0, 0xA1), "windows": (0x5B, 0x5C)}
KEYS = {k: ord(k.upper()) for k in ascii_lowercase + digits}
KEYS.update({f"f{i}": 111 + i for i in range(1, 25)})
KEYS.update(space=32, insert=45, pause=19, home=36, end=35, tab=9, backspace=8, enter=13,
            escape=27, left=37, up=38, right=39, down=40, delete=46)
KEYS.update({"page up": 33, "page down": 34, ",": 188, ".": 190, "caps lock": 20})
ALIASES = {"win": "windows", "control": "ctrl", "return": "enter", "esc": "escape",
           **{side + " " + key: key for key in MODIFIERS for side in ("left", "right")}}
ACTIONS = ("ptt", "toggle", "selection", "clipboard", "palette")


def defaults(ptt):
    return {"ptt": ptt, "toggle": "ctrl+alt+f7", "selection": "ctrl+alt+f8",
            "clipboard": "ctrl+alt+f9", "palette": "ctrl+alt+f10"}


@dataclass(frozen=True)
class Chord:
    parts: frozenset
    modifiers: int
    key: int


def parse_bindings(bindings):
    if not isinstance(bindings, dict) or len(bindings) > 128:
        raise ValueError("Invalid shortcut")
    result = {}
    for action, value in bindings.items():
        if not isinstance(action, str) or (action not in ACTIONS and not (
                action.startswith("preset/") and valid_id(action[7:]))):
            raise ValueError("Invalid shortcut")
        if not isinstance(value, str) or len(value) > 80:
            raise ValueError("Invalid shortcut")
        if not value.strip():
            continue
        parts = [part.strip().lower() for part in value.split("+")]
        parts = [ALIASES.get(p, p) for p in parts]
        tokens = frozenset(parts)
        keys = tokens - MODIFIERS.keys()
        if (len(tokens) != len(parts) or len(keys) > 1 or not keys <= KEYS.keys()
                or not keys and (action != "ptt" or len(tokens) < 2)):
            raise ValueError("Invalid shortcut")
        if any(other.parts <= tokens or tokens <= other.parts for other in result.values()):
            raise ValueError("Overlapping shortcuts")
        if ((action != "palette" and tokens == {"ctrl", "k"})
                or tokens in ({"ctrl","f"}, {"ctrl","s"}, {"ctrl","shift","e"}, {"ctrl",","}, {"ctrl","enter"})):
            raise ValueError("Workspace shortcut conflict")
        result[action] = Chord(tokens, sum(MODIFIERS[p] for p in tokens if p in MODIFIERS),
                               KEYS[next(iter(keys))] if keys else 0)
    return result


class WindowsKeys:
    def __init__(self):
        self.user = C.WinDLL("user32", use_last_error=True)

    def register(self, identifier, chord):
        if not self.user.RegisterHotKey(None, identifier, chord.modifiers | 0x4000, chord.key):
            raise OSError(C.get_last_error(), "hotkey_registration_failed")

    def remove(self, identifier):
        self.user.UnregisterHotKey(None, identifier)

    def down(self, vk):
        return bool(self.user.GetAsyncKeyState(vk) & 0x8000)


class GlobalHotkeys(QAbstractNativeEventFilter):
    def __init__(self, bindings, trigger, release, parent, backend=None):
        super().__init__()
        self.bindings = bindings
        self.trigger, self.release = trigger, release
        self.backend = backend
        self.timer = QTimer(parent, interval=15)
        self.timer.timeout.connect(self.poll)
        self.registrations = {}
        self.actions = {}
        self.next_id = 0
        self.held = None
        self.mod_down = False
        self.started = False

    def start(self):
        if self.started:
            return
        self.backend = self.backend or WindowsKeys()
        requested = self.bindings
        self.apply({"ptt": requested.get("ptt", "")})
        self.listen()
        self.apply(requested)

    def listen(self):
        if not self.started:
            QApplication.instance().installNativeEventFilter(self)
            self.started = True
            self.timer.start()

    def recording_keys(self, action):
        chord = self.actions.get(action)
        if not chord:
            return ()
        keys = [chord.key] if chord.key else []
        generic = {"alt": 0x12, "ctrl": 0x11, "shift": 0x10}
        for name, sides in MOD_KEYS.items():
            if name in chord.parts:
                keys.extend(sides)
                if name in generic:
                    keys.append(generic[name])
        return tuple(keys)

    def apply(self, bindings, persist=None):
        proposed = parse_bindings(bindings)
        if self.held:
            raise ValueError("Release recording shortcut first")
        keep = {c for c in proposed.values() if c.key}
        staged = {}
        try:
            for chord in keep - self.registrations.keys():
                self.next_id += 1
                if self.next_id > 0xbfff:
                    raise ValueError("Restart to register more shortcuts")
                try:
                    self.backend.register(self.next_id, chord)
                except OSError as exc:
                    exc.chord = "+".join(sorted(chord.parts))
                    raise
                staged[chord] = self.next_id
            if persist and not persist():
                raise ValueError("Preference could not be saved.")
        except (OSError, ValueError):
            for identifier in staged.values():
                self.backend.remove(identifier)
            raise
        for chord in self.registrations.keys() - keep:
            self.backend.remove(self.registrations.pop(chord))
        self.registrations.update(staged)
        self.actions = proposed
        self.bindings = dict(bindings)
        self.mod_down = self.modifier_chord_down()

    def modifier_chord_down(self):
        chord = self.actions.get("ptt")
        if not chord or chord.key:
            return False
        return all(any(self.backend.down(k) for k in pair) == (modifier in chord.parts)
                   for modifier, pair in MOD_KEYS.items())

    def nativeEventFilter(self, event_type, message):
        msg = W.MSG.from_address(int(message))
        if msg.message == 0x312:  # WM_HOTKEY, delivered to the registering Qt thread
            for name, chord in self.actions.items():
                if self.registrations.get(chord) == msg.wParam:
                    # MOD_NOREPEAT makes a second message evidence of a new press,
                    # even if both edges fell between release polls.
                    if self.held == (name, chord):
                        self.held = None
                        self.release(name)
                    self.activate(name, chord)
                    return True, 0
        return False, 0

    def activate(self, name, chord):
        if name == "ptt" or name.startswith("preset/"):
            if self.held is not None:
                return
            self.held = (name, chord)
        self.trigger(name)

    def poll(self):
        modifiers = self.modifier_chord_down()
        if modifiers and not self.mod_down:
            self.activate("ptt", self.actions["ptt"])
        self.mod_down = modifiers
        if self.held:
            name, chord = self.held
            down = all(any(self.backend.down(k) for k in MOD_KEYS[p]) for p in chord.parts if p in MOD_KEYS)
            if not down or chord.key and not self.backend.down(chord.key):
                self.held = None
                self.release(name)

    def stop(self):
        self.timer.stop()
        if self.started:
            QApplication.instance().removeNativeEventFilter(self)
        for identifier in self.registrations.values():
            self.backend.remove(identifier)
        self.registrations.clear()
        self.actions.clear()
        self.held = None
        self.started = False
