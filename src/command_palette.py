"""Window-scoped command palette. It only calls the workspace's existing actions."""

from PySide6.QtCore import QEvent, Qt, QTimer
from PySide6.QtWidgets import QDialog, QLabel, QLineEdit, QListWidget, QListWidgetItem, QVBoxLayout
from history import StorageError
from i18n import preset_label, tr
from workspace import SECTIONS


class CommandPalette(QDialog):
    def __init__(self, window):
        super().__init__(window)
        self.host = window
        self.setWindowTitle(tr("Command palette"))
        self.resize(590, 420)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 16, 18, 16)
        self.query = QLineEdit()
        self.query.setMaxLength(256)
        self.query.setPlaceholderText(tr("Search commands, presets or artifacts"))
        self.query.setAccessibleName(tr("Command palette"))
        layout.addWidget(self.query)
        self.list = QListWidget()
        layout.addWidget(self.list)
        self.empty = QLabel()
        layout.addWidget(self.empty)
        self.query.installEventFilter(self)
        self.list.itemActivated.connect(self._run)
        self.list.itemClicked.connect(self._run)
        self.timer = QTimer(self, interval=120, singleShot=True)
        self.poll = QTimer(self, interval=15)
        self.timer.timeout.connect(self._search)
        self.poll.timeout.connect(self._finish)
        self.query.textChanged.connect(self.refresh)
        self.pending = None
        self.refresh()
        self.query.setFocus()

    def _add(self, title, action):
        item = QListWidgetItem(title)
        item.setData(Qt.UserRole, action)
        self.list.addItem(item)

    def refresh(self):
        self.poll.stop()
        if self.pending:
            self.pending.cancel()
            self.pending = None
        self.timer.stop()
        self.list.clear()
        q = self.query.text().strip().casefold()
        for title, action in self.host.commands.items():
            if title == "Commands" or not action.isEnabled():
                continue
            if q in tr(title).casefold():
                self._add(tr(title) + "    " + action.shortcut().toString(), ("command", title))
        for section in SECTIONS:
            if section != "Settings" and q in tr(section).casefold():
                self._add(tr("Workspace") + "   /   " + tr(section), ("section", section))
        for preset in self.host.selection.definitions.values():
            title = tr("Next operation") + "   /   " + preset_label(preset)
            if q in title.casefold():
                self._add(title, ("preset", preset.id))
        self.empty.setText(tr("Searching…") if q else "")
        if q:
            self.timer.start()
        self.list.setCurrentRow(0)

    def _search(self):
        try:
            self.pending = self.host.history.page(query=self.query.text(), limit=12, asynchronous=True)
            self.poll.start()
        except StorageError:
            self.empty.setText(tr("History unavailable."))

    def _finish(self):
        if not self.pending.done():
            return
        self.poll.stop()
        try:
            for row in self.pending.result():
                self._add(
                    tr("Artifacts") + "   /   " + " ".join(row["text"][:100].split()),
                    ("artifact", row["id"]),
                )
            self.empty.setText("" if self.list.count() else tr("No matches"))
            if self.list.currentRow() < 0:
                self.list.setCurrentRow(0)
        except StorageError:
            self.empty.setText(tr("History unavailable."))

    def _run(self, item):
        if not item:
            return
        kind, key = item.data(Qt.UserRole)
        self.accept()
        if kind == "command":
            self.host.commands[key].trigger()
        elif kind == "section":
            self.host.navigate(key)
        elif kind == "preset":
            combo = self.host.presets.once
            combo.setCurrentIndex(combo.findData(key))
        elif self.host._dirty:
            self.host.show_notice("Save or discard the editor changes first.")
        else:
            self.host.navigate("Artifacts")
            self.host._toggle_panel("Editor", True)
            try:
                self.host._open_entry(key)
            except StorageError:
                self.host.show_notice("Entry unavailable.")

    def eventFilter(self, obj, event):
        if obj is self.query and event.type() == QEvent.KeyPress:
            if event.key() in (Qt.Key_Down, Qt.Key_Up):
                step = 1 if event.key() == Qt.Key_Down else -1
                self.list.setCurrentRow(max(0, min(self.list.count() - 1, self.list.currentRow() + step)))
                return True
            if event.key() in (Qt.Key_Return, Qt.Key_Enter):
                self._run(self.list.currentItem())
                return True
        return super().eventFilter(obj, event)
