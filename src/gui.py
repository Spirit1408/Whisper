"""Artifact editing and application command bindings for the Qt workspace."""
from __future__ import annotations

from datetime import datetime
from pathlib import Path
import time
from PySide6.QtCore import QMimeData, QObject, Qt, QTimer, Signal
from PySide6.QtGui import QGuiApplication, QTextLayout, QTextOption
from PySide6.QtWidgets import (QApplication, QFileDialog, QFrame, QHBoxLayout, QLabel,
                               QMessageBox, QPushButton, QSizePolicy, QVBoxLayout)

from audio_recorder import list_input_devices
import autostart
from command_palette import CommandPalette
from history import HistoryStore, StaleAttempt, StorageError
from i18n import preset_label, tr
from preset_ui import PresetSelection
from local_files import local_file, write_new_file
from presets import InvalidPreset
from postprocessor import SMART_ERRORS
from settings import SettingsStore
from workspace import WorkspaceFrame, LIBRARY


STATUS_LABELS = {"ready":"Ready","fallback":"Fallback","failed":"Error","cancelled":"Cancelled",
                 "original":"Original","result":"Result","not_requested":"Artifact Only",
                 "paste_dispatched":"Paste dispatched","confirmed":"Confirmed","skipped":"Skipped"}


class GuiBridge(QObject):
    """Thread-safe bridge: worker threads emit, GUI thread receives."""

    transcribed = Signal(object)
    notice = Signal(str)
    status_changed = Signal(str)  # idle | listening | processing
    lm_progress = Signal(str)          # transient status text shown next to the button
    lm_models = Signal(list, object)   # (available [(key, name)], loaded_key | None)
    lm_ready = Signal(bool, object)    # (model_loaded, loaded_key | None)
    lm_selected = Signal(str)
    presets_used = Signal()
    queue_changed = Signal(bool)
    diagnostics = Signal(str)
    overlay_state = Signal(str,str)
    stt_changed = Signal(str)


class PreviewLabel(QLabel):
    """Two full lines at any DPI, eliding the tail after the first wrap."""
    def __init__(self, text):
        super().__init__()
        self.snippet = " ".join(text[:300].split())
        self.setTextFormat(Qt.PlainText)
        self.setAlignment(Qt.AlignLeft | Qt.AlignTop)
        self.setSizePolicy(QSizePolicy.Ignored,QSizePolicy.Fixed)
        self.setFixedHeight(self.fontMetrics().lineSpacing()*2+3)

    def resizeEvent(self,event):
        super().resizeEvent(event)
        width = max(1,self.contentsRect().width())
        layout = QTextLayout(self.snippet,self.font())
        option = QTextOption()
        option.setWrapMode(QTextOption.WrapAtWordBoundaryOrAnywhere)
        layout.setTextOption(option)
        layout.beginLayout()
        first = layout.createLine()
        if first.isValid():
            first.setLineWidth(width)
            # QTextLayout offsets use UTF-16, including for astral characters.
            encoded = self.snippet.encode("utf-16-le")
            end = first.textLength()*2
            first_line = encoded[:end].decode("utf-16-le").rstrip()
            tail = encoded[end:].decode("utf-16-le").lstrip()
            self.setText(first_line + ("\n"+self.fontMetrics().elidedText(tail,Qt.ElideRight,width) if tail else ""))
        layout.endLayout()


class HistoryCard(QFrame):
    """A history entry card with a delete button shown on hover."""

    clicked = Signal(str)   # entry text
    deleted = Signal(str)   # entry id

    def __init__(self, entry: dict):
        super().__init__()
        self.setObjectName("card")
        self._entry = entry
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setAccessibleName(" ".join(entry["text"][:100].split()))
        layout = QVBoxLayout(self)
        layout.setContentsMargins(10,8,10,8)
        layout.setSpacing(4)
        row = QHBoxLayout()
        if entry.get("ram"):
            stamp = tr("Not saved · RAM only")
        elif entry["ts"] is None:
            stamp = tr("Unknown date")
        else:
            stamp = datetime.fromtimestamp(entry["ts"]).strftime("%d.%m   %H:%M")
        self.time_label = QLabel(("★  " if entry.get("favorite") else "") + stamp)
        self.time_label.setObjectName("cardTime")
        self.time_label.setMinimumHeight(22)
        row.addWidget(self.time_label,1)
        self._delete_btn = QPushButton("×")
        self._delete_btn.setAccessibleName(tr("Move to trash"))
        self._delete_btn.setToolTip(tr("Move to trash"))
        self._delete_btn.setFixedSize(24,24)
        self._delete_btn.setStyleSheet("padding:0;min-height:0;")
        self._delete_btn.setEnabled(not entry.get("ram") and entry.get("trashed_at") is None)
        self._delete_btn.clicked.connect(lambda: self.deleted.emit(entry["id"]))
        self._delete_btn.hide()
        row.addWidget(self._delete_btn)
        layout.addLayout(row)
        layout.addWidget(PreviewLabel(entry["text"]))

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key_Return, Qt.Key_Enter, Qt.Key_Space):
            self.clicked.emit(self._entry["text"])
            return
        super().keyPressEvent(event)

    def mark_copied(self):
        self._entry["delivery"] = "copied"
        self.setAccessibleDescription(tr("copied"))

    def enterEvent(self, event) -> None:
        self._delete_btn.setVisible(self._delete_btn.isEnabled())
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        self._delete_btn.setVisible(False)
        super().leaveEvent(event)

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.LeftButton:
            self.clicked.emit(self._entry["text"])
        super().mousePressEvent(event)


class MainWindow(WorkspaceFrame):
    """Closing the workspace keeps dictation and the tray available."""

    overlay_changed = Signal()
    language_changed = Signal()

    lm_toggle_requested = Signal(bool)
    lm_ensure_requested = Signal()       # refresh clicked: bring LM Studio to ready state
    lm_model_changed = Signal(str)       # user picked a model key in the dropdown
    device_changed = Signal(object)  # device name (str) or None for system default
    notification = Signal(str)
    cancel_requested = Signal()
    repeat_requested = Signal(str, str, int)
    draft_started = Signal(str)
    manual_delivery_requested = Signal()
    input_requested = Signal(str)
    profiles_changed = Signal()

    def __init__(self, settings: SettingsStore, history: HistoryStore, ram_results, *, policy="balanced", sounds=True, stt_name="large-v3-turbo", effective_stt=None):
        super().__init__()
        from hotkey import defaults
        self.shortcut_diagnostic = ""
        self.default_shortcuts = defaults("ctrl+windows")
        self.settings = settings
        self.history = history
        self.ram_results = ram_results
        self.selection = PresetSelection(history, settings)
        self._cursor = None
        self._cards: dict[str, HistoryCard] = {}

        self._purging = None
        self._current_entry = None
        self._trashed = None
        self.configured_stt = stt_name
        self.stt_name = Path(effective_stt or settings.get("stt_path") or stt_name).name
        self.policy = policy
        self.sounds_default = sounds
        self._build_ui()
        self._plain_view("")
        self.navigate(settings.get("section","Artifacts"))
        view = settings.get("last_view")
        if view and self.section != "Trash":
            try:
                if self.section != "Favorites" or self.history.entry(view[0])["favorite"]:
                    self._open_entry(*view)
            except StorageError:
                pass
        issues = [f"{source}: {report.status} ({report.rejected})" for source, report in history.reports.items()
                  if report.status not in ("imported","already_imported","absent") or report.rejected]
        if issues:
            self.show_notice(tr("Storage") + " · " + " · ".join(issues))

    # --- microphone selector ----------------------------------------------

    def _populate_devices(self) -> None:
        """Fill the combobox with input devices, keeping the saved selection."""
        saved = self.settings.get("audio_device")
        self.mic_combo.blockSignals(True)
        self.mic_combo.clear()
        self.mic_combo.addItem(tr("System default microphone"), None)
        for _idx, name in list_input_devices():
            self.mic_combo.addItem(name, name)
        if saved:
            pos = self.mic_combo.findData(saved)
            if pos >= 0:
                self.mic_combo.setCurrentIndex(pos)
        self.mic_combo.blockSignals(False)

    def _on_device_selected(self, _index: int) -> None:
        name = self.mic_combo.currentData()
        self.settings.set("audio_device", name)
        self.device_changed.emit(name)

    # --- history ----------------------------------------------------------

    def _search_changed(self):
        self._cancel_page()
        self.more_btn.hide()
        self.search_timer.start()

    def _cancel_page(self):
        self.poll_page.stop()
        if self._pending_page is not None:
            self._pending_page.cancel()
            self._pending_page = None

    def refresh_history(self):
        self._cancel_page()
        if self.section not in LIBRARY:
            return
        for key in list(self._cards):
            self._remove_card_widget(key)
        self._cursor = None
        if self.section == "Artifacts" and not self.search.text().strip():
            for item in reversed(self.ram_results()):
                self._insert_card(dict(id="ram-" + item.id, text=item.text, original=None, ts=None, ram=True))
        self._load_page()

    def _load_page(self):
        if self._pending_page is not None:
            return
        try:
            query = self.search.text().strip() if self.section != "Trash" else ""
            if query:
                self._pending_page = self.history.page(self._cursor, limit=51, section=self.section,
                                                       query=query, asynchronous=True)
                self.empty_label.setText(tr("Searching…"))
                self.empty_label.show()
                self.more_btn.hide()
                self.poll_page.start()
            else:
                self._append_page(self.history.page(self._cursor, limit=51, section=self.section))
        except StorageError:
            self.show_notice("History unavailable. Use Copy for text in the editor.")
            self._append_page([])

    def _finish_page(self):
        if not self._pending_page or not self._pending_page.done():
            return
        future = self._pending_page
        self._pending_page = None
        self.poll_page.stop()
        try:
            self._append_page(future.result())
        except StorageError:
            self.show_notice("History unavailable. Use Copy for text in the editor.")
            self._append_page([])

    def _append_page(self, entries):
        for entry in entries[:50]:
            self._insert_card(entry)
            self._cursor = entry["cursor"]
        self.more_btn.setVisible(len(entries) > 50)
        self.empty_trash_btn.setEnabled(bool(self._cards) and self._purging is None)
        empty = {"Favorites":"No favorites yet","Trash":"Trash is empty"}.get(self.section,"No artifacts yet")
        self.empty_label.setText(tr("No matches" if self.search.text().strip() else empty))
        self.empty_label.setVisible(not self._cards)
        self._mark_selected()

    def _mark_selected(self):
        for key, card in self._cards.items():
            chosen = key == (self._trashed or self._artifact)
            if card.property("selected") != chosen:
                card.setProperty("selected",chosen)
                card.style().unpolish(card)
                card.style().polish(card)

    def _insert_card(self, entry):
        card = HistoryCard(entry)
        card.clicked.connect(lambda text: self._select_text(entry, text))
        card.deleted.connect(self._on_card_deleted)
        self._cards[entry["id"]] = card
        self.cards_layout.insertWidget(self.cards_layout.count() - 1, card)

    def _select_text(self, entry, text):
        if self._dirty:
            self.show_notice("Save or discard the editor changes first.")
            return
        if self.section == "Trash":
            self._plain_view(text)
            self._trashed = entry["id"]
            self._current_entry = entry
            self._sync_editor()
            return
        if entry.get("ram"):
            self._plain_view(text)
            return
        source = "original" if text == entry["original"] and text != entry["text"] else entry.get("preset_id")
        try:
            self._open_entry(entry["id"], source)
        except StorageError:
            self.show_notice("Entry unavailable.")

    def _plain_view(self, text):
        self._current_entry = self._trashed = None
        self._artifact = self._selected = None
        self._versions = {}
        self._view_key = self._original_job = None
        self._root_text = ""
        self.version_combo.clear()
        self.version_combo.setEnabled(False)
        self._display(text)

    def _display(self, text):
        self._base_text = text
        self._dirty = False
        self.text_edit.blockSignals(True)
        self.text_edit.setPlainText(text)
        self.text_edit.blockSignals(False)
        self._sync_editor()

    def _open_entry(self, artifact, source=None):
        entry = self.history.entry(artifact)
        versions = self.history.versions(artifact)
        root = "original" if entry["original"] is not None else "legacy"
        self._current_entry = entry
        self._trashed = None
        self._artifact = artifact
        self._versions = versions
        self._original_job = artifact if entry["job_id"] == artifact and entry["storage"] == "original" else None
        self._root_text = entry["original"] if root == "original" else entry["legacy_text"]
        combo = self.version_combo
        combo.blockSignals(True)
        combo.clear()
        combo.addItem(tr("Original" if root == "original" else "Legacy text · Original unknown"), root)
        for key, row in versions.items():
            preset = self.selection.definitions.get(key)
            name = preset_label(preset,include_language=False) if preset else key
            combo.addItem(f"{name} · r{row['revision']}" + (" · " + tr("edited") if row["manual"] else ""), key)
        combo.setCurrentIndex(max(0, combo.findData(source or entry["preset_id"] or root)))
        combo.blockSignals(False)
        combo.setEnabled(True)
        self._load_version()

    def _load_version(self):
        self._view_key = self.version_combo.currentData()
        row = self._versions.get(self._view_key)
        text = row["text"] if row else self._root_text
        selected_job = row["job_id"] if row else self._original_job
        self._selected = (selected_job, text) if selected_job else None
        self._display(text)

    def _change_version(self):
        if self._artifact is None:
            return
        if self._dirty:
            self.version_combo.blockSignals(True)
            self.version_combo.setCurrentIndex(self.version_combo.findData(self._view_key))
            self.version_combo.blockSignals(False)
            self.show_notice("Save or discard the editor changes first.")
            return
        self._load_version()

    def _text_changed(self):
        was_dirty = self._dirty
        self._dirty = self.text_edit.toPlainText() != self._base_text
        if self._dirty and not was_dirty and self._artifact:
            self.draft_started.emit(self._artifact)
        self._sync_editor()

    def _discard_edit(self):
        if self._artifact:
            try:
                self._open_entry(self._artifact, self._view_key)
            except StaleAttempt:
                self._plain_view("")
                self.show_notice("Entry removed.")
            except StorageError:
                self.show_notice("Entry unavailable. Copy can recover your edit.")
        else:
            self._display(self._base_text)

    def _save_edit(self):
        if not self._artifact or not self._dirty:
            self.show_notice("Select a saved entry and edit its text first.")
            return
        key = self._view_key if self._view_key in self._versions else "raw"
        revision = self._versions.get(key, {}).get("revision", 0)
        try:
            self.history.edit(self._artifact, key, revision, self.text_edit.toPlainText(), self._view_key)
            self._open_entry(self._artifact, key)
            self.refresh_history()
            self.show_notice("Edit saved.")
        except (StorageError, ValueError):
            self.show_notice("Edit not saved. Copy your draft or discard it to reload the saved revision.")

    def _repeat(self):
        if self._artifact and not self._dirty:
            revision = self._versions.get(self._view_key, {}).get("revision", 0)
            self.repeat_requested.emit(self._artifact, self._view_key, revision)
        else:
            self.show_notice("Select a saved version. Save or discard any editor changes first.")

    def add_transcription(self, outcome):
        if getattr(outcome, "preview", False) and not self._dirty:
            self.navigate("Artifacts")
            self._toggle_panel("Editor", True)
            self.show_and_raise()
        self.refresh_history()
        if self.section == "Trash":
            self.show_notice(outcome.describe(tr))
            return
        if self._dirty or outcome.keep_editor or (outcome.artifact and self._artifact != outcome.artifact):
            self.show_notice(outcome.describe(tr) + (" "+tr("Editor changes retained.") if self._dirty else ""))
            return
        try:
            if outcome.error:
                self._plain_view(outcome.text)
            else:
                self._open_entry(outcome.artifact or outcome.id)
        except StaleAttempt:
            self.show_notice("Entry removed.")
            return
        except StorageError:
            self._plain_view(outcome.text)
        self.show_notice(outcome.describe(tr))

    def _remove_card_widget(self, entry_id: str) -> None:
        card = self._cards.pop(entry_id, None)
        if card is not None:
            card.hide()
            self.cards_layout.removeWidget(card)
            card.deleteLater()

    def _on_card_deleted(self, entry_id: str) -> None:
        selected = entry_id == self._artifact
        if selected and self._dirty and self.text_edit.toPlainText().strip():
            self.show_notice("Save or discard the editor changes before deleting this entry.")
            return
        try:
            self.history.remove(entry_id)
            self._remove_card_widget(entry_id)
            self.refresh_history()
            if selected:
                self._plain_view("")
                self.show_notice("Entry removed.")
        except StorageError:
            self.show_notice("History change could not be saved.")

    # --- checkboxes & buttons ----------------------------------------------

    def _on_autostart_toggled(self, checked: bool) -> None:
        if not autostart.set_enabled(checked):
            self.autostart_cb.blockSignals(True)
            self.autostart_cb.setChecked(not checked)
            self.autostart_cb.blockSignals(False)

    def _on_lm_toggled(self, checked: bool) -> None:
        self.settings.set("lm_studio", checked)
        self.presets.active.setCurrentIndex(self.presets.active.findData("strict" if checked else "raw"))

    def _set_delivery(self):
        mode = self.delivery_combo.currentData()
        with self.selection.lock:
            previous = self.settings.get("delivery_mode", "artifact")
            if mode != previous:
                self.manual_delivery_requested.emit()
            if not self._preference("delivery_mode", mode):
                self.delivery_combo.blockSignals(True)
                self.delivery_combo.setCurrentIndex(self.delivery_combo.findData(previous))
                self.delivery_combo.blockSignals(False)

    def _on_ensure_clicked(self) -> None:
        """Refresh clicked: start the server and load a model in the background."""
        self._set_lm_busy("checking...")
        self.lm_ensure_requested.emit()

    def _on_lm_model_selected(self, _index: int) -> None:
        """User picked a model in the dropdown - request a load."""
        key = self.lm_model_combo.currentData()
        if key is None:
            return
        self._set_lm_busy("loading...")
        self.lm_model_changed.emit(key)

    def _set_lm_busy(self, text: str) -> None:
        """Lock LM Studio controls while a background operation runs."""
        self.lm_recheck_btn.setEnabled(False)
        self.lm_model_combo.setEnabled(False)
        self._show_lm_choice(False)
        self.lm_status_label.setProperty("source",text)
        self.lm_status_label.setText(tr(text))

    def library_changed(self):
        self.refresh_history()
        if self._artifact and not self._dirty:
            try:
                self._open_entry(self._artifact,self._view_key)
            except StaleAttempt:
                self._plain_view("")
            except StorageError:
                self.show_notice("Entry unavailable.")
        elif self._trashed and self._trashed not in self._cards:
            self._plain_view("")

    def retranslate_editor(self):
        if self.version_combo.count():
            root = self.version_combo.itemData(0)
            self.version_combo.setItemText(0,tr("Original" if root == "original" else "Legacy text · Original unknown"))
            for i in range(1,self.version_combo.count()):
                key = self.version_combo.itemData(i)
                row = self._versions[key]
                preset = self.selection.definitions.get(key)
                name = preset_label(preset,include_language=False) if preset else key
                self.version_combo.setItemText(i,f"{name} · r{row['revision']}" + (" · "+tr("edited") if row["manual"] else ""))
        if self.lm_model_combo.count() and self.lm_model_combo.itemData(0) is None:
            self.lm_model_combo.setItemText(0,tr("Select a downloaded model" if self._lm_has_models else "No models found"))

    def set_stt_state(self, state):
        self.stt_label.setProperty("source",state)
        self.stt_label.setText(tr(state))

    def set_lm_progress(self, text: str) -> None:
        """Show transient progress text emitted by the worker thread."""
        self.lm_status_label.setProperty("source",text)
        self.lm_status_label.setText(tr(text))

    def show_diagnostics(self, text):
        self.diagnostic_label.setText(tr(text))

    def set_lm_models(self, available: list, loaded_key) -> None:
        """Populate the model dropdown without triggering a load."""
        self._lm_has_models = bool(available)
        self.lm_model_combo.blockSignals(True)
        self.lm_model_combo.clear()
        if available:
            if loaded_key is None:
                self.lm_model_combo.addItem(tr("Select a downloaded model"), None)
            for key, name in available:
                self.lm_model_combo.addItem(name, key)
            pos = self.lm_model_combo.findData(loaded_key) if loaded_key else -1
            if pos >= 0:
                self.lm_model_combo.setCurrentIndex(pos)
        else:
            self.lm_model_combo.addItem(tr("No models found"), None)
        self.lm_model_combo.blockSignals(False)

    def remember_lm_model(self, key: str) -> None:
        if self.settings.get("lm_model") != key:
            self.settings.set("lm_model", key)

    def set_lm_ready(self, model_loaded: bool, loaded_key) -> None:
        """Re-enable controls and reflect the final readiness state."""
        self.lm_recheck_btn.setEnabled(True)
        self.lm_model_combo.setEnabled(self._lm_has_models)
        if loaded_key:
            self.lm_model_combo.blockSignals(True)
            pos = self.lm_model_combo.findData(loaded_key)
            if pos >= 0:
                self.lm_model_combo.setCurrentIndex(pos)
            self.lm_model_combo.blockSignals(False)
        if model_loaded:
            self.set_lm_progress("ready")
        self._show_lm_choice(model_loaded)

    def _show_lm_choice(self, ready):
        # Losing readiness cannot turn an opted-in Smart request into an automatic Raw paste.
        self._lm_ready = ready
        requested = self.selection.active != "raw"
        self.lm_cb.blockSignals(True)
        self.lm_cb.setChecked(requested)
        self.lm_cb.setEnabled(ready or requested)
        self.lm_cb.blockSignals(False)
        self.lm_toggle_requested.emit(requested)

    def _on_copy(self) -> None:
        text = self.text_edit.toPlainText()
        if text:
            try:
                clipboard = QGuiApplication.clipboard()
                data = QMimeData()
                data.setText(text)
                clipboard.setMimeData(data)
                if not clipboard.ownsClipboard() or clipboard.mimeData() is not data:
                    self.show_notice("Copy could not be verified. The text is still in the editor.")
                    return
                if self._selected and self._selected[1] == text:
                    selected = self._selected[0]
                    if self.history.copied(selected):
                        if self._current_entry and self._current_entry.get("job_id") == selected:
                            self._current_entry["delivery"] = "copied"
                            self._sync_editor()
                        card = self._cards.get(self._artifact)
                        if card and card._entry.get("job_id") == selected:
                            card.mark_copied()
                self.show_notice("Copied to clipboard.")
            except StorageError:
                self.show_notice("Copied to clipboard. Copy status could not be saved.")
            except (RuntimeError, OSError):
                self.show_notice("Copy failed. The result is available in the editor.")

    def show_notice(self, message: str) -> None:
        self.result_label.setProperty("source",message)
        translated = tr(message)
        self.result_label.setText(translated)
        self.result_label.show()
        error = any(word in message.lower() for word in ("failed","not saved","unavailable","could not","rejected"))
        self.result_label.setProperty("severity","error" if error else "info")
        self.result_label.style().unpolish(self.result_label)
        self.result_label.style().polish(self.result_label)
        if self.settings.get("notifications",True) and (not self.isVisible() or self.isMinimized()):
            self.notification.emit(translated)

    # --- window behavior ----------------------------------------------------

    def closeEvent(self, event) -> None:
        """Hide to tray instead of quitting."""
        if QApplication.instance().property("really_quit"):
            event.accept()
            return
        self.save_layout()
        event.ignore()
        self.hide()

    def set_status(self, status: str) -> None:
        self.status_key = status
        names = {"idle":"Idle","listening":"Listening","processing":"Processing",
                 "Processing · one queued":"Queued"}
        self.status_bar.showMessage(tr(names.get(status,status)))

    def _sync_editor(self):
        trashed = self.section == "Trash"
        self.text_edit.setReadOnly(trashed)
        self.trash_actions.setVisible(trashed)
        self.draft_label.setVisible(self._dirty and not trashed)
        hint = "Saves as a Raw result" if self._view_key in ("original","legacy") else "Unsaved changes"
        self.draft_label.setText(tr(hint))
        self.trash_actions.setEnabled(bool(self._trashed))
        self.version_combo.setVisible(not trashed)
        self.star_btn.setVisible(not trashed)
        self.trash_btn.setVisible(not trashed)
        self.star_btn.setEnabled(bool(self._artifact))
        self.trash_btn.setEnabled(bool(self._artifact))
        entry = self._current_entry or {}
        star = bool(entry.get("favorite"))
        self.star_btn.setText("★" if star else "☆")
        title = tr("Remove from favorites" if star else "Add to favorites")
        self.star_btn.setAccessibleName(title)
        self.star_btn.setToolTip(title)
        for key, b in self.editor_actions.items():
            edit = key in ("Save edit","Discard edit")
            permitted = bool(self._artifact and self._dirty) if edit else (
                bool(self._artifact and not self._dirty) if key == "Run preset" else bool(self.text_edit.toPlainText()))
            b.setEnabled(permitted and not trashed)
            b.setVisible(not trashed)
        if entry:
            row = self._versions.get(self._view_key) or {}
            model = row.get("model") if row else entry.get("stt_model")
            ms = row.get("processing_ms") if row else entry.get("stt_ms")
            elapsed = tr("Unavailable") if ms is None else f"{ms/1000:.2f} s"
            status = "   ·   ".join(tr(key)+"  "+tr(STATUS_LABELS.get(value,value) or "Unavailable") for key,value in (
                ("Processing",entry.get("processing")),("Storage",entry.get("storage") or "legacy"),
                ("Delivery",entry.get("delivery"))))
            first = entry.get("dictation_delivery")
            if entry.get("job_id") != entry["id"] and first in ("confirmed","unknown","paste_dispatched"):
                status += "   ·   " + tr("Initial delivery") + "  " + tr(first)
            if entry.get("error"):
                status += "   ·   " + tr(SMART_ERRORS.get(entry["error"],entry["error"]))
            from input_ui import SOURCE_LABELS
            kind = entry.get("source_kind")
            source = tr(SOURCE_LABELS.get(kind, "Voice" if kind == "voice" else "Original unknown"))
            self.metadata.setText(status+"\n"+source+"   ·   "+tr("Model")+"  "+(model or tr("Unavailable"))+
                                  "   ·   "+tr("Time")+"  "+elapsed)
        else:
            self.metadata.clear()
        for key, action in self.commands.items():
            if key in self.editor_actions:
                action.setEnabled(self.editor_actions[key].isEnabled())
            elif key == "Clear editor":
                action.setEnabled(self.editor_actions["Copy"].isEnabled())
        if not self._dirty:
            self._mark_selected()

    def open_palette(self):
        if getattr(self, "prepare_palette", None) and self.prepare_palette():
            return
        dialog = CommandPalette(self)
        try:
            dialog.exec()
        finally:
            dialog.deleteLater()

    def _choose_stt(self):
        folder = QFileDialog.getExistingDirectory(self,tr("Choose local folder"))
        if not folder:
            return
        try:
            path = local_file(folder)
            if not all((path/name).is_file() for name in ("model.bin","config.json","tokenizer.json")):
                raise ValueError("incomplete")
            if self._preference("stt_path", str(path)):
                self.stt_choice.setText(path.name)
        except (OSError, ValueError, InvalidPreset):
            self.show_notice("Select a complete local Whisper snapshot.")

    def _reset_stt(self):
        if self._preference("stt_path", None):
            self.stt_choice.setText(Path(self.configured_stt).name)

    def _export(self):
        text = self.text_edit.toPlainText()
        if not text or self.section == "Trash":
            return
        path,_ = QFileDialog.getSaveFileName(self,tr("Export text to a new file"),"artifact.txt","Text (*.txt)")
        if path:
            try:
                write_new_file(local_file(path),text.encode("utf-8"))
                self.show_notice("Exported.")
            except (OSError, UnicodeError, InvalidPreset):
                self.show_notice("Export failed. Choose a new writable file.")

    def _favorite(self):
        if self._artifact:
            value = not bool(self._current_entry["favorite"])
            try:
                self.history.favorite(self._artifact,value)
                self._current_entry["favorite"] = value
                self.refresh_history()
                self._sync_editor()
            except StorageError:
                self.show_notice("History change could not be saved.")

    def _trash_current(self):
        if self._artifact:
            self._on_card_deleted(self._artifact)

    def _restore(self):
        if self._trashed:
            try:
                self.history.restore(self._trashed)
                self._plain_view("")
                self.refresh_history()
            except StorageError:
                self.show_notice("History change could not be saved.")

    def _empty_trash(self):
        if self.section == "Trash" and QMessageBox.question(self,tr("Empty trash"),
                tr("Permanently delete all artifacts in the trash?"),
                QMessageBox.Yes | QMessageBox.No,QMessageBox.No) == QMessageBox.Yes:
            try:
                self._trash_cutoff = time.time()
                self._purging = self.history.empty_trash_batch(self._trash_cutoff)
                self.empty_trash_btn.setEnabled(False)
                QTimer.singleShot(20,self,self._finish_empty_trash)
            except StorageError:
                self.show_notice("History change could not be saved.")

    def _finish_empty_trash(self):
        if self._purging.done():
            try:
                count = self._purging.result()
                self._purging = None
                if count < 100:
                    self.library_changed()
                    return
                self._purging = self.history.empty_trash_batch(self._trash_cutoff)
            except StorageError:
                self._purging = None
                self.show_notice("History change could not be saved.")
                self.refresh_history()
                return
        QTimer.singleShot(20,self,self._finish_empty_trash)

    def _purge(self):
        if self._trashed and QMessageBox.question(self,tr("Delete permanently"),
                tr("Permanently delete this artifact and its results?"),
                QMessageBox.Yes | QMessageBox.No,QMessageBox.No) == QMessageBox.Yes:
            try:
                self.history.delete_from_trash(self._trashed)
                self._plain_view("")
                self.refresh_history()
            except StorageError:
                self.show_notice("History change could not be saved.")

    def show_and_raise(self) -> None:
        self.show()
        self.setWindowState(self.windowState() & ~Qt.WindowMinimized)
        self.raise_()
        self.activateWindow()
