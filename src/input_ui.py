"""Workspace pages and keyboard-accessible editors for local input preferences."""
from pathlib import PureWindowsPath

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QComboBox, QDialog, QDialogButtonBox, QFileDialog, QFormLayout, QHBoxLayout, QLabel,
    QLineEdit, QPlainTextEdit, QPushButton, QScrollArea, QVBoxLayout, QWidget,
)
from i18n import preset_label, tr
from input_policy import POLICIES, app_key, executable
from hotkey import ACTIONS

SOURCE_LABELS = {"manual": "Manual editor", "selection": "Selection", "clipboard": "Clipboard"}
ACTION_LABELS = {"ptt": "Push-to-Talk", "toggle": "Toggle-to-Talk", "palette": "Command palette", **SOURCE_LABELS}
POLICY_LABELS = {"inherit": "Inherit", "artifact": "Artifact Only", "auto": "Auto Paste · verified fields",
                 "preview": "Preview result"}


def build_input_page(host):
    from workspace import button, label
    page = host._page("Input workspace")
    page.addWidget(label("Manual editor", "subheading"))
    host.manual_text = QPlainTextEdit()
    host.manual_text.setProperty("field", "Manual editor")
    host.manual_text.setAccessibleName(tr("Manual editor"))
    host.manual_text.setTabChangesFocus(True)
    host.manual_text.setMinimumHeight(100)
    page.addWidget(host.manual_text)
    row = QHBoxLayout()
    row.addWidget(button("Process text", lambda: host.input_requested.emit("manual"), "primary"))
    row.addWidget(button("Preview result", lambda: host.input_requested.emit("preview/manual")))
    row.addWidget(button("Process clipboard", lambda: host.input_requested.emit("clipboard")))
    row.addStretch()
    page.addLayout(row)
    page.addWidget(label("Quick Actions", "subheading"))
    hint = label("Selection uses the highlighted text in the source document. Clipboard uses the last copied plain text.", "caption")
    hint.setWordWrap(True)
    page.addWidget(hint)
    for title, dialog in (("Configure actions", ActionDialog), ("Application profiles", ProfileDialog),
                          ("Global shortcuts", ShortcutDialog)):
        page.addWidget(button(title, lambda checked=False, cls=dialog: show_dialog(host, cls)))
    host._add_command("Process text", "", lambda: host.input_requested.emit("manual"))
    host._add_command("Process clipboard", "", lambda: host.input_requested.emit("clipboard"))
    host._add_command("Process selection", "", lambda: host.input_requested.emit("selection"))
    host._add_command("Preview selection", "", lambda: host.input_requested.emit("preview/selection"))
    host._add_command("Preview clipboard", "", lambda: host.input_requested.emit("preview/clipboard"))


def show_dialog(host, cls):
    dialog = cls(host)
    try:
        dialog.exec()
    finally:
        dialog.deleteLater()


def combo(pairs):
    obj = QComboBox()
    for name, key in pairs:
        obj.addItem(name, key)
    return obj


class PreferencesDialog(QDialog):
    def __init__(self, host, title):
        super().__init__(host)
        self.host = host
        self.setWindowTitle(tr(title))
        self.resize(585, 450)
        self.body = QVBoxLayout(self)
        self.body.setContentsMargins(20, 18, 20, 18)
        title_label = QLabel(tr(title))
        title_label.setObjectName("heading")
        self.body.addWidget(title_label)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        self.body.addWidget(scroll, 1)
        fields = QWidget()
        self.form = QFormLayout(fields)
        self.form.setFieldGrowthPolicy(QFormLayout.AllNonFixedFieldsGrow)
        scroll.setWidget(fields)
        self.note = QLabel()
        self.note.setTextFormat(Qt.PlainText)
        self.note.setWordWrap(True)
        self.body.addWidget(self.note)
        self.buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        self.buttons.accepted.connect(self.save)
        self.buttons.rejected.connect(self.reject)
        self.body.addWidget(self.buttons)

    def rule(self, value):
        presets = [(tr("Inherit"), "")] + [(preset_label(p), p.id) for p in self.host.selection.definitions.values()]
        preset = combo(presets)
        key = value.get("preset", "")
        if preset.findData(key) < 0:
            preset.addItem(tr("Unavailable preset"), key)
        preset.setCurrentIndex(preset.findData(key))
        delivery = combo([(tr(POLICY_LABELS[p]), p) for p in POLICIES])
        delivery.setCurrentIndex(delivery.findData(value.get("delivery", "inherit")))
        self.form.addRow(tr("Preset"), preset)
        self.form.addRow(tr("Delivery"), delivery)
        return preset, delivery

    def store(self, key, value):
        if self.host.settings.set(key, value):
            self.host.profiles_changed.emit()
            return True
        self.note.setText(tr("Preference could not be saved."))
        return False


class ActionDialog(PreferencesDialog):
    def __init__(self, host):
        super().__init__(host, "Configure actions")
        self.rules = {}
        for source, title in SOURCE_LABELS.items():
            self.form.addRow(QLabel(tr(title)))
            self.rules[source] = self.rule(host.settings.get("quick_actions", {}).get(source, {}))

    def save(self):
        rules = {source: {"preset": p.currentData(), "delivery": d.currentData()}
                 for source, (p, d) in self.rules.items()}
        if self.store("quick_actions", rules):
            self.accept()


class ProfileDialog(PreferencesDialog):
    def __init__(self, host):
        super().__init__(host, "Application profiles")
        self.profiles = dict(host.settings.get("app_profiles", {}))
        self.list = combo([(tr("New profile"), "")] +
                          [(str(PureWindowsPath(k)), k) for k in sorted(self.profiles)])
        self.form.addRow(tr("Profile"), self.list)
        self.path = QLineEdit()
        self.form.addRow(tr("Application path"), self.path)
        browse = QPushButton(tr("Choose application"))
        browse.clicked.connect(self.browse)
        self.form.addRow(browse)
        self.preset, self.delivery = self.rule({})
        self.remove = QPushButton(tr("Remove profile"))
        self.remove.clicked.connect(self.remove_current)
        self.form.addRow(self.remove)
        self.exclusions = QLineEdit(", ".join(host.settings.get("app_exclusions", []) or []))
        self.form.addRow(tr("Excluded executables"), self.exclusions)
        self.exclusions.setPlaceholderText("example.exe, second.exe")
        if host.settings.get("app_exclusions", []) is None:
            self.note.setText(tr("Check the application path and exclusions"))
        self.list.currentIndexChanged.connect(self.load)
        self.load()

    def load(self):
        key = self.list.currentData()
        self.path.setText(key)
        rule = self.profiles.get(key, {})
        preset = rule.get("preset", "")
        if self.preset.findData(preset) < 0:
            self.preset.addItem(tr("Unavailable preset"), preset)
        self.preset.setCurrentIndex(self.preset.findData(preset))
        self.delivery.setCurrentIndex(self.delivery.findData(rule.get("delivery", "inherit")))
        self.remove.setEnabled(bool(key))

    def browse(self):
        path, _ = QFileDialog.getOpenFileName(self, tr("Choose application"), "", "*.exe")
        if path:
            self.path.setText(path)

    def remove_current(self):
        key = self.list.currentData()
        if key:
            self.profiles.pop(key, None)
            self.list.removeItem(self.list.currentIndex())

    def save(self):
        excluded = [s.strip().casefold() for s in self.exclusions.text().split(",") if s.strip()]
        path = self.path.text().strip()
        key = app_key(path)
        if (path and not key or len(excluded) > 128 or not all(executable(s) for s in excluded)
                or key and key != self.list.currentData() and key in self.profiles):
            self.note.setText(tr("Check the application path and exclusions"))
            return
        profiles = dict(self.profiles)
        if self.list.currentData():
            profiles.pop(self.list.currentData(), None)
        if key:
            profiles[key] = {"preset": self.preset.currentData(), "delivery": self.delivery.currentData()}
        if len(profiles) > 128:
            self.note.setText(tr("Too many profiles"))
            return
        if self.host.settings.set_many({"app_profiles": profiles, "app_exclusions": excluded}):
            self.host.profiles_changed.emit()
            self.accept()
        else:
            self.note.setText(tr("Preference could not be saved."))


class ShortcutDialog(PreferencesDialog):
    def __init__(self, host):
        super().__init__(host, "Global shortcuts")
        self.resize(580, 565)
        self.rows = {}
        bindings = host.settings.get("input_hotkeys", host.default_shortcuts)
        actions = [(name, tr(ACTION_LABELS[name])) for name in ACTIONS]
        actions.extend(("preset/" + p.id, preset_label(p)) for p in host.selection.definitions.values())
        for key, title in actions:
            edit = QLineEdit(bindings.get(key, ""))
            edit.setMaxLength(80)
            self.form.addRow(title, edit)
            self.rows[key] = edit
        previous = host.settings.get("previous_hotkeys")
        if previous is not None:
            restore = self.buttons.addButton(tr("Restore previous shortcuts"), QDialogButtonBox.ActionRole)
            restore.clicked.connect(lambda: self.restore(previous))
        self.note.setText(host.shortcut_diagnostic or tr("Leave blank to disable. Preset shortcuts use Push-to-Talk."))

    def restore(self, previous):
        for key, edit in self.rows.items():
            edit.setText(previous.get(key, ""))

    def save(self):
        bindings = {k: edit.text().strip() for k, edit in self.rows.items()}
        reason = self.host.configure_shortcuts(bindings)
        if reason:
            self.note.setText(reason)
        else:
            self.accept()
