"""Layout and navigation of the desktop workspace. Commands live on MainWindow."""

from PySide6.QtCore import QByteArray, QSize, Qt, QTimer
from PySide6.QtGui import QAction, QGuiApplication
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QSplitter,
    QStackedWidget,
    QStatusBar,
    QVBoxLayout,
    QWidget,
)

import autostart
from design import ROW_GAP, colors, icon, stylesheet
from i18n import set_language, tr
from preset_ui import PresetControls
from resources import recorded_benchmark

LIBRARY = ("Artifacts", "Favorites", "Trash")
SECTIONS = (*LIBRARY, "Presets", "Models", "Diagnostics", "Input workspace", "Settings")


def column(parent=None, margins=(18, 16, 18, 16)):
    widget = QWidget(parent)
    layout = QVBoxLayout(widget)
    layout.setContentsMargins(*margins)
    layout.setSpacing(10)
    return widget, layout


def label(source, role=""):
    widget = QLabel()
    widget.setTextFormat(Qt.PlainText)
    widget.setObjectName(role)
    widget.setProperty("source", source)
    widget.setText(tr(source))
    return widget


def button(source, slot, role=""):
    widget = QPushButton(tr(source))
    widget.setProperty("source", source)
    widget.setObjectName(role)
    widget.clicked.connect(slot)
    return widget


def rule():
    line = QFrame()
    line.setObjectName("rule")
    line.setFixedHeight(1)
    return line


class WorkspaceFrame(QWidget):
    def _build_ui(self):
        version = QApplication.applicationVersion()
        self.setWindowTitle(f"Local Input · {version}" if version else "Local Input")
        self.resize(1150, 735)
        self.ui_ready = False
        self.section = "Artifacts"
        self._nav = {}
        self._icons = []
        self._combos = []
        self.commands = {}
        self._page_widgets = {}
        self._pending_page = None
        set_language(self.settings.get("locale", "en"))
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        header = QHBoxLayout()
        header.setSpacing(ROW_GAP)
        header.setContentsMargins(18, 10, 18, 10)
        self.brand = QLabel()
        self.brand.setFixedSize(28, 28)
        header.addWidget(self.brand)
        header.addWidget(label("Local Input", "brand"))
        header.addSpacing(12)
        self.path_label = label("Workspace", "caption")
        header.addWidget(self.path_label)
        header.addStretch()
        self.palette_btn = button("Commands", self.open_palette)
        self._icons.append((self.palette_btn, "Search"))
        header.addWidget(self.palette_btn)
        self.panel_buttons = {}
        for source in ("Navigation", "Artifact list", "Editor"):
            toggle = QPushButton()
            toggle.setCheckable(True)
            toggle.setFixedWidth(34)
            toggle.setToolTip(tr(source))
            toggle.setAccessibleName(tr(source))
            toggle.clicked.connect(lambda checked, s=source: self._toggle_panel(s, checked))
            self.panel_buttons[source] = toggle
            self._icons.append((toggle, source))
            header.addWidget(toggle)
        root.addLayout(header)
        root.addWidget(rule())
        self.splitter = QSplitter(Qt.Horizontal)
        self.splitter.setHandleWidth(1)
        root.addWidget(self.splitter, 1)
        nav, nav_layout = column(margins=(12, 16, 12, 14))
        nav.setObjectName("sidebar")
        self.nav_panel = nav
        nav.setMinimumWidth(155)
        self.splitter.addWidget(nav)
        for key in SECTIONS:
            if key in ("Artifacts", "Presets"):
                if key == "Presets":
                    nav_layout.addSpacing(18)
                nav_layout.addWidget(label("Library" if key == "Artifacts" else "Preferences", "section"))
            b = button(key, lambda checked=False, k=key: self.navigate(k), "nav")
            b.setCheckable(True)
            b.setIconSize(QSize(18, 18))
            nav_layout.addWidget(b)
            self._icons.append((b, key))
            self._nav[key] = b
        nav_layout.addStretch()
        nav_layout.addWidget(rule())
        self.status_bar = QStatusBar()
        self.status_bar.setSizeGripEnabled(False)
        nav_layout.addWidget(self.status_bar)
        self.status_key = "idle"
        self.set_status("idle")

        self.list_panel, listing = column(margins=(14, 17, 14, 12))
        self.list_panel.setMinimumWidth(185)
        self.splitter.addWidget(self.list_panel)
        self.list_heading = label("Artifacts", "heading")
        listing.addWidget(self.list_heading)
        self.search = QLineEdit()
        self.search.setClearButtonEnabled(True)
        self.search.setMaxLength(256)
        self.search.setPlaceholderText(tr("Search artifacts"))
        self.search.setAccessibleName(tr("Search artifacts"))
        self.search_timer = QTimer(self, interval=150, singleShot=True)
        self.search_timer.timeout.connect(self.refresh_history)
        self.search.textChanged.connect(self._search_changed)
        self.poll_page = QTimer(self, interval=15)
        self.poll_page.timeout.connect(self._finish_page)
        listing.addWidget(self.search)
        self.empty_label = label("", "caption")
        self.empty_label.setWordWrap(True)
        listing.addWidget(self.empty_label)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        container, self.cards_layout = column(margins=(0, 0, 2, 0))
        self.cards_layout.setSpacing(6)
        self.cards_layout.addStretch()
        scroll.setWidget(container)
        listing.addWidget(scroll, 1)
        self.more_btn = button("Older entries", self._load_page)
        listing.addWidget(self.more_btn)
        self.empty_trash_btn = button("Empty trash", self._empty_trash)
        listing.addWidget(self.empty_trash_btn)

        self.stack = QStackedWidget()
        self.splitter.addWidget(self.stack)
        editor, content = column(margins=(24, 17, 24, 14))
        self.stack.addWidget(editor)
        self.editor_page = editor
        title = QHBoxLayout()
        title.addWidget(label("Editor", "heading"))
        title.addStretch()
        self.star_btn = button("Add to favorites", self._favorite)
        self.star_btn.setText("☆")
        self.star_btn.setFixedWidth(34)
        title.addWidget(self.star_btn)
        self.trash_btn = button("Move to trash", self._trash_current)
        title.addWidget(self.trash_btn)
        content.addLayout(title)
        self.version_combo = QComboBox()
        self.version_combo.setAccessibleName(tr("Version"))
        self.version_combo.currentIndexChanged.connect(self._change_version)
        content.addWidget(self.version_combo)
        self.text_edit = QPlainTextEdit()
        self.text_edit.setObjectName("editor")
        self.text_edit.setTabChangesFocus(True)
        self.text_edit.setAccessibleName(tr("Editor"))
        self.text_edit.setPlaceholderText(tr("Select an artifact or start dictating."))
        self.text_edit.textChanged.connect(self._text_changed)
        content.addWidget(self.text_edit, 1)
        self.editor_actions = {}
        for actions in (
            (("Copy", self._on_copy), ("Export text", self._export), ("Run preset", self._repeat)),
            (("Save edit", self._save_edit), ("Discard edit", self._discard_edit)),
        ):
            row = QHBoxLayout()
            row.setSpacing(ROW_GAP)
            for key, action in actions:
                b = button(key, action, "primary" if key == "Copy" else "")
                self.editor_actions[key] = b
                row.addWidget(b)
            row.addStretch()
            content.addLayout(row)
        self.draft_label = label("", "caption")
        content.addWidget(self.draft_label)
        self.trash_actions = QWidget()
        row = QHBoxLayout(self.trash_actions)
        row.setContentsMargins(0, 0, 0, 0)
        row.addWidget(button("Restore", self._restore))
        row.addWidget(button("Delete permanently", self._purge))
        row.addStretch()
        content.addWidget(self.trash_actions)
        content.addWidget(rule())
        self.metadata = label("", "caption")
        self.metadata.setWordWrap(True)
        content.addWidget(self.metadata)

        self._build_pages()
        from input_ui import build_input_page
        build_input_page(self)
        self.result_label = label("", "notice")
        self.result_label.setWordWrap(True)
        self.result_label.hide()
        root.addWidget(self.result_label)
        self.splitter.setSizes([180, 310, 650])
        for index in range(3):
            self.splitter.setStretchFactor(index, int(index == 2))
            self.splitter.setCollapsible(index, False)
        self.splitter.splitterMoved.connect(self._save_splitter)
        self._add_command("Commands", "Ctrl+K", self.open_palette)
        self._add_command("Search artifacts", "Ctrl+F", self.focus_search)
        self._add_command("Save edit", "Ctrl+S", self._save_edit)
        self._add_command("Export text", "Ctrl+Shift+E", self._export)
        self._add_command("Run preset", "Ctrl+Return", self._repeat)
        self._add_command("Settings", "Ctrl+,", lambda: self.navigate("Settings"))
        self._add_command("Copy", "", self._on_copy)
        self._add_command("Clear editor", "", self.text_edit.clear)
        self._add_command("Cancel queued", "", self.cancel_queue_btn.click)
        self._add_command("Cancel dictation", "", self.cancel_requested.emit)
        self.commands["Cancel queued"].setEnabled(False)
        self.ui_ready = True
        for name, widget in (("geometry", self), ("splitter", self.splitter)):
            value = self.settings.get(name)
            if value:
                data = QByteArray.fromHex(value.encode())
                if name == "geometry":
                    widget.restoreGeometry(data)
                else:
                    widget.restoreState(data)
        self.apply_theme()
        QGuiApplication.styleHints().colorSchemeChanged.connect(self.apply_theme)

    def _add_command(self, title, shortcut, callback):
        action = QAction(tr(title), self)
        action.setShortcut(shortcut)
        action.triggered.connect(callback)
        self.addAction(action)
        self.commands[title] = action

    def _page(self, title):
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        widget, layout = column(margins=(28, 20, 28, 24))
        layout.setAlignment(Qt.AlignTop)
        layout.addWidget(label(title, "heading"))
        scroll.setWidget(widget)
        self.stack.addWidget(scroll)
        self._page_widgets[title] = scroll
        return layout

    def _group(self, layout, name):
        layout.addSpacing(8)
        layout.addWidget(label(name, "subheading"))
        form = QFormLayout()
        form.setFieldGrowthPolicy(QFormLayout.AllNonFixedFieldsGrow)
        form.setRowWrapPolicy(QFormLayout.WrapLongRows)
        form.setVerticalSpacing(9)
        layout.addLayout(form)
        return form

    def _field(self, form, name, widget):
        caption = label(name)
        if isinstance(widget, QWidget):
            widget.setProperty("field", name)
            widget.setAccessibleName(tr(name))
            caption.setBuddy(widget)
        form.addRow(caption, widget)

    def _combo(self, pairs, current, callback):
        combo = QComboBox()
        for key, source in pairs:
            combo.addItem(tr(source), key)
        combo.setCurrentIndex(max(0, combo.findData(current)))
        combo.currentIndexChanged.connect(lambda: callback(combo.currentData()))
        self._combos.append((combo, pairs))
        return combo

    def _preference(self, key, value):
        if self.settings.set(key, value):
            return True
        self.show_notice("Preference could not be saved.")
        return False

    def _check(self, form, title, key, default, callback=None):
        box = QCheckBox(tr(title))
        box.setProperty("source", title)
        box.setChecked(self.settings.get(key, default))
        box.toggled.connect(lambda enabled: self._preference(key, enabled))
        if callback:
            box.toggled.connect(callback)
        form.addRow(box)
        return box

    def _build_pages(self):
        preset_page = self._page("Presets")
        self.presets = PresetControls(self.history, self.settings, self.selection)
        self.presets.changed.connect(lambda: self._show_lm_choice(self._lm_ready))
        self.presets.notice.connect(self.show_notice)
        preset_page.addWidget(self.presets)

        model = self._page("Models")
        form = self._group(model, "Local inference")
        self.stt_label = label("Unavailable")
        self._field(form, "Speech recognition", self.stt_label)
        self.stt_choice = label(self.stt_name)
        self.stt_choice.setProperty("source", None)
        self._field(form, "Whisper", self.stt_choice)
        stt_actions = QHBoxLayout()
        stt_actions.addWidget(button("Choose local folder", self._choose_stt))
        stt_actions.addWidget(button("Use configured model", self._reset_stt))
        form.addRow(label("On next launch"), stt_actions)
        self.lm_status_label = label("Unavailable")
        self._field(form, "Language model", self.lm_status_label)
        self.lm_model_combo = QComboBox()
        self.lm_model_combo.setEnabled(False)
        self.lm_model_combo.addItem(tr("No model loaded"), None)
        self.lm_model_combo.currentIndexChanged.connect(self._on_lm_model_selected)
        self._field(form, "Model", self.lm_model_combo)
        self._lm_has_models = self._lm_ready = False
        self.lm_recheck_btn = button("Load model", self._on_ensure_clicked)
        form.addRow("", self.lm_recheck_btn)
        self.lm_cb = QCheckBox(tr("LM Studio post-processing"))
        self.lm_cb.setProperty("source", "LM Studio post-processing")
        self.lm_cb.setEnabled(False)
        self.lm_cb.toggled.connect(self._on_lm_toggled)
        form.addRow(self.lm_cb)
        form = self._group(model, "Resource policy")
        self.policy_combo = self._combo(
            [(p.lower(), p) for p in ("Performance", "Balanced", "Economy")],
            self.policy,
            lambda value: self._preference("resource_policy", value),
        )
        self._field(form, "On next launch", self.policy_combo)

        diag = self._page("Diagnostics")
        diag.addWidget(label("Local counters", "subheading"))
        self.diagnostic_btn = button("Diagnostics", lambda: None)
        self.diagnostic_btn.setCheckable(True)
        self.diagnostic_btn.hide()
        diag.addWidget(self.diagnostic_btn)
        self.diagnostic_label = label("Reading local counters…")
        self.diagnostic_label.setWordWrap(True)
        diag.addWidget(self.diagnostic_label)
        diag.addWidget(rule())
        form = self._group(diag, "Queue")
        self.queue_label = label("No waiting job")
        form.addRow(self.queue_label)
        self.cancel_queue_btn = button("Cancel queued", lambda: None)
        self.cancel_queue_btn.setEnabled(False)
        form.addRow(button("Cancel dictation", self.cancel_requested.emit), self.cancel_queue_btn)
        diag.addWidget(rule())
        form = self._group(diag, "Benchmark")
        measured = recorded_benchmark()
        form.addRow(label("Short corpus · passed / attempted" if measured else "Unavailable", "caption"))
        for name, passed, count, p50, p95 in measured:
            self._field(form, name, label(f"{passed}/{count}   ·   p50 {p50:.3f} s   ·   p95 {p95:.3f} s"))

        settings = self._page("Settings")
        form = self._group(settings, "Appearance")
        self.theme_combo = self._combo(
            [("system", "System"), ("dark", "Dark"), ("light", "Light")],
            self.settings.get("theme", "system"),
            self._set_theme,
        )
        self._field(form, "Theme", self.theme_combo)
        self.locale_combo = self._combo(
            [("en", "English"), ("ru", "Русский"), ("uk", "Українська"), ("pt_BR", "Português brasileiro")],
            self.settings.get("locale", "en"),
            self._set_locale,
        )
        self._field(form, "Interface language", self.locale_combo)
        form = self._group(settings, "Dictation")
        row = QHBoxLayout()
        self.mic_combo = QComboBox()
        row.addWidget(self.mic_combo, 1)
        row.addWidget(button("Refresh", self._populate_devices))
        self._field(form, "Microphone", row)
        self._populate_devices()
        self.mic_combo.currentIndexChanged.connect(self._on_device_selected)
        self.delivery_combo = self._combo(
            [("artifact", "Artifact Only"), ("auto", "Auto Paste · verified fields"),
             ("cursor", "Dictate into the focused field")],
            self.settings.get("delivery_mode", "artifact"),
            lambda _: self._set_delivery(),
        )
        self._field(form, "Delivery", self.delivery_combo)
        self.autostart_cb = QCheckBox(tr("Start with Windows"))
        self.autostart_cb.setProperty("source", "Start with Windows")
        self.autostart_cb.setChecked(autostart.is_enabled())
        self.autostart_cb.toggled.connect(self._on_autostart_toggled)
        form.addRow(self.autostart_cb)
        self._check(form, "Sound cues", "sounds", self.sounds_default)
        self._check(form, "Tray notifications", "notifications", True)
        form = self._group(settings, "Floating indicator")
        self._check(form, "Show indicator", "overlay_enabled", True, self.overlay_changed.emit)

        def placement(key, value):
            self._preference(key, value)
            self.overlay_changed.emit()

        self.corner_combo = self._combo(
            [
                ("bottom", "Bottom center"),
                ("top", "Top center"),
                ("left", "Bottom left"),
                ("right", "Bottom right"),
            ],
            self.settings.get("overlay_corner", "bottom"),
            lambda v: placement("overlay_corner", v),
        )
        self._field(form, "Position", self.corner_combo)
        self.screen_combo = QComboBox()
        self._screens()
        self.screen_combo.currentIndexChanged.connect(
            lambda: placement("overlay_screen", self.screen_combo.currentData())
        )
        app = QApplication.instance()
        app.screenAdded.connect(self._screens)
        app.screenRemoved.connect(self._screens)
        self._field(form, "Monitor", self.screen_combo)
        form = self._group(settings, "Retention")
        for key, title, default in (
            ("history_days", "Move to trash after (days)", 0),
            ("trash_days", "Empty trash after (days)", 30),
        ):
            spin = QSpinBox()
            spin.setRange(0 if key == "history_days" else 1, 36500)
            spin.setKeyboardTracking(False)
            if key == "history_days":
                spin.setSpecialValueText(tr("Keep indefinitely"))
                self.history_days_spin = spin
            spin.setValue(self.settings.get(key, default))
            spin.valueChanged.connect(lambda value, k=key: self._preference(k, value))
            self._field(form, title, spin)

    def _screens(self, *_):
        self.screen_combo.blockSignals(True)
        self.screen_combo.clear()
        self.screen_combo.addItem(tr("Follow pointer"), "")
        for screen in QGuiApplication.screens():
            self.screen_combo.addItem(screen.name(), screen.name())
        self.screen_combo.setCurrentIndex(
            max(0, self.screen_combo.findData(self.settings.get("overlay_screen", "")))
        )
        self.screen_combo.blockSignals(False)

    def _set_theme(self, theme):
        self._preference("theme", theme)
        self.apply_theme()

    def apply_theme(self, *_):
        p = colors(self.settings.get("theme", "system"))
        self.setStyleSheet(stylesheet(p))
        self.brand.setPixmap(icon("Brand", p.accent).pixmap(28, 28))
        for b, key in self._icons:
            b.setIcon(icon(key, p.ink))
        self.overlay_changed.emit()

    def _set_locale(self, language):
        self._preference("locale", language)
        set_language(language)
        for widget in self.findChildren(QWidget):
            source = widget.property("source")
            if source and hasattr(widget, "setText"):
                widget.setText(tr(source))
            name = widget.property("field")
            if name:
                widget.setAccessibleName(tr(name))
        for combo, pairs in self._combos:
            for i, (_, source) in enumerate(pairs):
                combo.setItemText(i, tr(source))
        for title, action in self.commands.items():
            action.setText(tr(title))
        self.presets.retranslate()
        self.retranslate_editor()
        self._screens()
        self.history_days_spin.setSpecialValueText(tr("Keep indefinitely"))
        self.mic_combo.setItemText(0, tr("System default microphone"))
        self.search.setPlaceholderText(tr("Search artifacts"))
        self.search.setAccessibleName(tr("Search artifacts"))
        self.version_combo.setAccessibleName(tr("Version"))
        self.text_edit.setAccessibleName(tr("Editor"))
        self.text_edit.setPlaceholderText(tr("Select an artifact or start dictating."))
        self.set_status(self.status_key)
        self._update_labels()
        self.refresh_history()
        self._sync_editor()
        self.overlay_changed.emit()
        self.language_changed.emit()

    def _toggle_panel(self, key, visible):
        self._preference(
            {
                "Navigation": "navigation_visible",
                "Artifact list": "list_visible",
                "Editor": "editor_visible",
            }[key],
            visible,
        )
        self._layout_panels()

    def _layout_panels(self):
        library = self.section in LIBRARY
        for key, pref, widget in (
            ("Navigation", "navigation_visible", self.nav_panel),
            ("Artifact list", "list_visible", self.list_panel),
            ("Editor", "editor_visible", self.stack),
        ):
            enabled = library or key == "Navigation"
            visible = self.settings.get(pref, True)
            widget.setVisible(visible if enabled else key == "Editor")
            self.panel_buttons[key].setChecked(visible if enabled else key == "Editor")
            self.panel_buttons[key].setEnabled(enabled)

    def _save_splitter(self, *_):
        if (
            self.ui_ready
            and self.section in LIBRARY
            and all(b.isChecked() for b in self.panel_buttons.values())
        ):
            self._preference("splitter", bytes(self.splitter.saveState().toHex()).decode())

    def save_layout(self):
        self._preference("geometry", bytes(self.saveGeometry().toHex()).decode())
        view = [self._artifact, self._view_key] if self._artifact else None
        if view != self.settings.get("last_view"):
            self._preference("last_view", view)

    def _update_labels(self):
        self.path_label.setText(tr("Workspace") + "   /   " + tr(self.section))
        self.list_heading.setText(tr(self.section))
        self.palette_btn.setText(tr("Commands") + "   Ctrl+K")
        for key, b in self.panel_buttons.items():
            b.setToolTip(tr(key))
            b.setAccessibleName(tr(key))

    def navigate(self, section):
        if section not in SECTIONS:
            return
        if self._dirty and (section == "Trash" or self.section == "Trash"):
            self.show_notice("Save or discard the editor changes first.")
            self._nav[section].setChecked(section == self.section)
            return
        previous = self.section
        self.section = section
        for key, b in self._nav.items():
            b.setChecked(key == section)
        self.stack.setCurrentWidget(self._page_widgets.get(section, self.editor_page))
        self.diagnostic_btn.setChecked(section == "Diagnostics")
        self._update_labels()
        self._layout_panels()
        if previous != section:
            self._preference("section", section)
        if section in LIBRARY:
            if previous != section:
                self.search.clear()
                self.search_timer.stop()
                keep = self._artifact and (
                    section == "Artifacts"
                    or (section == "Favorites" and self._current_entry.get("favorite"))
                )
                if not self._dirty and not keep:
                    self._plain_view("")
            self.search.setVisible(section != "Trash")
            self.empty_trash_btn.setVisible(section == "Trash")
            self.refresh_history()
            self._sync_editor()

    def focus_search(self):
        if self.section not in LIBRARY or self.section == "Trash":
            self.navigate("Artifacts")
        self._toggle_panel("Artifact list", True)
        self.search.setFocus()
        self.search.selectAll()

    def set_waiting(self, waiting):
        self.cancel_queue_btn.setEnabled(waiting)
        self.commands["Cancel queued"].setEnabled(waiting)
        source = "One waiting job" if waiting else "No waiting job"
        self.queue_label.setProperty("source", source)
        self.queue_label.setText(tr(source))
