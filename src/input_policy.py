"""Settings and immutable operation context for Windows input commands."""
from dataclasses import dataclass
from pathlib import PureWindowsPath
import re

from presets import valid_id

SOURCES = ("manual", "selection", "clipboard")
POLICIES = ("inherit", "artifact", "preview", "auto")


def executable(name):
    return isinstance(name, str) and len(name) <= 255 and bool(
        re.fullmatch(r'[^<>:"/\\|?*\x00-\x1f]+\.exe', name, re.I))


def app_key(path):
    if not isinstance(path, str) or len(path) > 32767:
        return ""
    path = PureWindowsPath(path)
    return str(path).casefold() if path.is_absolute() and executable(path.name) else ""


def valid_rule(rule):
    return (isinstance(rule, dict) and set(rule) == {"preset", "delivery"}
            and (rule["preset"] == "" or valid_id(rule["preset"]))
            and rule["delivery"] in POLICIES)


def valid_input_setting(key, value):
    if key == "app_profiles":
        return isinstance(value, dict) and len(value) <= 128 and all(
            k and k == app_key(k) and valid_rule(v) for k, v in value.items())
    if key == "app_exclusions":
        return isinstance(value, list) and len(value) <= 128 and all(executable(s) for s in value)
    if key == "quick_actions":
        return isinstance(value, dict) and all(k in SOURCES and valid_rule(v) for k, v in value.items())
    if key in ("input_hotkeys", "previous_hotkeys"):
        from hotkey import parse_bindings
        try:
            parse_bindings(value)
            return True
        except ValueError:
            return False
    return False


@dataclass(frozen=True)
class InputText:
    source: str
    text: str

    def __post_init__(self):
        if (self.source not in SOURCES or not isinstance(self.text, str) or not self.text.strip()
                or len(self.text) > 65536 or "\0" in self.text):
            raise ValueError("invalid_input")
        self.text.encode("utf-8")


@dataclass(frozen=True)
class Foreground:
    image: str
    window: int
    pid: int
    created: int


def resolve(settings, source, image, active, once=None, explicit=None):
    profile = settings.get("app_profiles", {}).get(app_key(image), {})
    action = settings.get("quick_actions", {}).get(source, {})
    preset = explicit or once or action.get("preset") or profile.get("preset") or active
    delivery = next((v for v in (action.get("delivery"), profile.get("delivery"))
                     if v and v != "inherit"), settings.get("delivery_mode", "artifact"))
    return preset, delivery


def excluded_names(settings, configured):
    extra = settings.get("app_exclusions", [])
    if configured is None or not valid_input_setting("app_exclusions", extra):
        return None
    return frozenset(name.casefold() for name in (*configured, *extra))
