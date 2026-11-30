"""M4 acceptance on isolated SQLite and synthetic Qt inputs."""

import sqlite3
import threading
import time
from unittest.mock import patch

from test_m0 import IsolatedApp, RAW


class WorkspaceTests(IsolatedApp):
    def setUp(self):
        super().setUp()
        self.window = self.app.window
        self.store = self.app.history

    def wait_until(self, condition):
        deadline = time.monotonic() + 4
        while not condition() and time.monotonic() < deadline:
            self.qt.processEvents()
            time.sleep(0.005)
        self.assertTrue(condition())

    def test_v2_backup_and_migration(self):
        from history import SCHEMA, HistoryStore, migrate_results

        path = self.database.parent / "v2.sqlite"
        with sqlite3.connect(path) as db:
            for statement in SCHEMA:
                db.execute(statement)
            migrate_results(db)
            db.execute("INSERT INTO artifacts(id,original_text) VALUES('a','Оригинал')")
            db.execute("INSERT INTO artifacts(id,legacy_text,trashed) VALUES('b','Arquivo antigo',1)")
        db.close()
        migrated = HistoryStore(path, path.parent)
        self.addCleanup(migrated.close)
        self.assertEqual(migrated.page(query="ориг")[0]["id"], "a")
        self.assertFalse(migrated.page(query="antigo"))
        self.assertIsNone(migrated.page(section="Trash")[0]["original"])
        migrated.restore("b")
        self.assertEqual(migrated.page(query="arquivo")[0]["legacy_text"], "Arquivo antigo")
        (backup,) = path.parent.glob("v2.sqlite.v2-*")
        with sqlite3.connect(backup) as restored:
            self.assertEqual(restored.execute("PRAGMA user_version").fetchone()[0], 2)
            self.assertEqual(restored.execute("PRAGMA integrity_check").fetchone()[0], "ok")
            self.assertEqual(restored.execute("SELECT count(*) FROM artifacts").fetchone()[0], 2)
        restored.close()

    def test_index_versions_favorite_edit_restore_and_cascade(self):
        from history import StaleAttempt

        s = self.store
        s.original("a", "Мікрофон вільний", True, model="model")
        s.result("a", "síntese exclusiva", 132)
        s.edit("a", "strict", 1, "ação revista", "strict")
        self.assertEqual(s.page(query="acao revi")[0]["id"], "a")
        self.assertEqual(s.page(query="МІКРОФОН")[0]["original"], "Мікрофон вільний")
        self.assertFalse(s.page(query="exclusiva"))
        self.assertFalse(s.page(query='"*%'))
        s.favorite("a", True)
        self.assertEqual(len(s.page(section="Favorites", query="revista")), 1)
        from presets import BUILTINS

        s.start_repeat("late", "a", "strict", 2, BUILTINS["translator"], "test")
        s.remove("a")
        self.assertFalse(s.page(section="Favorites"))
        self.assertFalse(s.page(query="revista"))
        s.restore("a")
        with self.assertRaises(StaleAttempt):
            s.result("late", "late translation", 50)
        self.assertEqual(s.versions("a")["strict"]["text"], "ação revista")
        self.assertEqual(s.page(section="Favorites", query="revista")[0]["id"], "a")
        s.remove("a")
        s.delete_from_trash("a")
        with sqlite3.connect(self.database) as db:
            for table in ("artifact_fts", "artifacts", "results", "jobs", "attempts"):
                self.assertEqual(db.execute("SELECT count(*) FROM " + table).fetchone()[0], 0)
            self.assertEqual(db.execute("PRAGMA foreign_key_check").fetchall(), [])
        db.close()

    def test_retention_defaults_favorites_restore_and_expiration(self):
        now = time.time()
        for key in ("old", "favorite", "recent"):
            self.store.original(key, key, False)
        self.store._execute(
            "UPDATE artifacts SET created_at=? WHERE id IN ('old','favorite')", (now - 50 * 86400,)
        )
        self.store.favorite("favorite", True)
        self.store.retention(0, 30, now).result()
        self.assertEqual(len(self.store.page()), 3)
        self.store.retention(10, 30, now).result()
        self.assertEqual([r["id"] for r in self.store.page(section="Trash")], ["old"])
        self.store.restore("old")
        self.store.retention(10, 30, now).result()
        self.assertEqual(len(self.store.page()), 3)
        self.store.remove("old")
        self.store.retention(0, 30, now + 29 * 86400).result()
        self.assertEqual(len(self.store.page(section="Trash")), 1)
        self.store.retention(0, 30, now + 31 * 86400).result()
        self.assertFalse(self.store.page(section="Trash"))
        self.assertEqual({r["id"] for r in self.store.page()}, {"favorite", "recent"})

    def test_restore_never_reauthorizes_delivery(self):
        from history import StaleAttempt

        self.store.original("send", "Synthetic", False, auto=True)
        self.store.remove("send")
        self.store.restore("send")
        self.assertEqual(self.store.entry("send")["delivery"], "skipped")
        with self.assertRaises(StaleAttempt):
            self.store.begin_delivery("send", "original")
        self.store.original("busy", "Sending", False, auto=True)
        self.store.begin_delivery("busy", "original")
        with self.assertRaises(StaleAttempt):
            self.store.remove("busy")

    def test_search_large_library_and_nonblocking_query(self):
        from PySide6.QtCore import QTimer

        def populate(db):
            db.executemany(
                "INSERT INTO artifacts(id,legacy_text) VALUES(?,?)",
                ((str(i), f"synthetic notebook {i}") for i in range(5000)),
            )

        self.store._write(populate)
        self.window.refresh_history()
        self.assertEqual(len(self.window._cards), 50)
        self.window._load_page()
        self.assertEqual(len(self.window._cards), 100)
        entered = threading.Event()
        release = threading.Event()
        self.store._submit(lambda: (entered.set(), release.wait(2)))
        self.assertTrue(entered.wait(1))
        self.window.search.setText("notebook 4999")
        self.window.search_timer.stop()
        self.window.refresh_history()
        beats = []
        QTimer.singleShot(0, lambda: beats.append(1))
        self.wait_until(lambda: bool(beats))
        self.assertFalse(self.window._pending_page.done())
        self.window.search.setText("notebook 3785")
        self.window.search_timer.stop()
        self.window.refresh_history()
        release.set()
        self.wait_until(lambda: self.window._pending_page is None)
        self.assertEqual(list(self.window._cards), ["3785"])

    def test_edit_export_trash_restore_and_empty(self):
        from PySide6.QtWidgets import QMessageBox

        self.process(False)
        w = self.window
        key = w._artifact
        w.text_edit.setPlainText("Edited synthetic note")
        w._save_edit()
        self.assertEqual(self.store.entry(key)["original"], RAW)
        self.assertEqual(w.version_combo.currentData(), "raw")
        target = self.database.parent / "sample.txt"
        with patch("gui.QFileDialog.getSaveFileName", return_value=(str(target), "")):
            w._export()
        self.assertEqual(target.read_bytes(), b"Edited synthetic note")
        w._favorite()
        w.navigate("Favorites")
        self.assertIn(key, w._cards)
        w._cards[key].clicked.emit("Edited synthetic note")
        w._trash_current()
        self.assertFalse(w._cards)
        w.navigate("Trash")
        w._cards[key].clicked.emit("Edited synthetic note")
        self.assertTrue(w.text_edit.isReadOnly())
        w._restore()
        self.assertFalse(self.store.page(section="Trash"))
        self.store.remove(key)
        w.refresh_history()
        with patch("gui.QMessageBox.question", return_value=QMessageBox.No):
            w._empty_trash()
        self.assertEqual(len(w._cards), 1)
        with patch("gui.QMessageBox.question", return_value=QMessageBox.Yes):
            w._empty_trash()
        self.wait_until(lambda: w._purging is None)
        self.assertFalse(self.store.page(section="Trash"))

    def test_four_languages_and_persisted_layout(self):
        from gui import MainWindow
        from settings import SettingsStore

        w = self.window
        self.process(False)
        w.text_edit.setPlainText("Keep this draft")
        for key, caption in (
            ("ru", "Настройки"),
            ("uk", "Налаштування"),
            ("en", "Settings"),
            ("pt_BR", "Configurações"),
        ):
            w.locale_combo.setCurrentIndex(w.locale_combo.findData(key))
            self.assertEqual(w._nav["Settings"].text(), caption)
            self.assertEqual(w.text_edit.toPlainText(), "Keep this draft")
            self.assertTrue(w._dirty)
        for theme in ("dark", "system", "light"):
            w.theme_combo.setCurrentIndex(w.theme_combo.findData(theme))
            self.assertEqual(self.app.settings.get("theme"), theme)
        w.resize(1040, 660)
        w.show()
        self.qt.processEvents()
        w.splitter.setSizes([190, 300, 550])
        w._save_splitter()
        w._toggle_panel("Navigation", False)
        w.navigate("Settings")
        w.resize(700, 480)
        self.qt.processEvents()
        w.save_layout()
        new = MainWindow(SettingsStore(self.store), self.store, lambda: [])
        self.addCleanup(new.deleteLater)
        self.assertEqual(new.section, "Settings")
        self.assertTrue(new.nav_panel.isHidden())
        self.assertEqual(new.locale_combo.currentData(), "pt_BR")
        self.assertEqual(new.theme_combo.currentData(), "light")
        self.assertEqual(new._nav["Models"].text(), "Modelos")
        self.assertTrue(self.app.settings.get("splitter"))
        new.show()
        self.qt.processEvents()
        self.assertEqual(new.size(), w.size())
        self.assertEqual(new._artifact, w._artifact)
        self.assertEqual(new._view_key, w._view_key)
        self.assertEqual(new.text_edit.toPlainText(), RAW)

    def test_palette_keyboard_preset_and_artifact(self):
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        from command_palette import CommandPalette

        self.process(False)
        w = self.window
        dlg = CommandPalette(w)
        self.addCleanup(dlg.deleteLater)
        dlg.query.setText("Translator")
        QTest.keyClick(dlg.query, Qt.Key_Return)
        self.assertEqual(w.selection.once, "translator")
        dlg = CommandPalette(w)
        self.addCleanup(dlg.deleteLater)
        dlg.query.setText("2937")
        self.wait_until(lambda: dlg.list.count() == 1)
        QTest.keyClick(dlg.query, Qt.Key_Down)
        QTest.keyClick(dlg.query, Qt.Key_Return)
        self.assertEqual(w.text_edit.toPlainText(), RAW)
        self.send.assert_not_called()
        self.copy.assert_not_called()

    def test_overlay_signal_priority_geometry_and_nonactivation(self):
        import numpy as np
        from PySide6.QtCore import QRect, QSize, Qt
        from overlay import anchor

        overlay = self.app.overlay
        r = self.app.recorder
        r._buffer = np.empty(32, dtype=np.float32)
        r._recording = True
        for level in (0, 0.25, 0.8):
            r._callback(np.full((8, 1), level, dtype=np.float32), 8, None, None)
            overlay.event_state("mic", "Listening")
            overlay._sample()
            self.assertAlmostEqual(overlay.wave.samples[-1], level, places=5)
        r._recording = False
        self.assertTrue(overlay.windowFlags() & Qt.WindowDoesNotAcceptFocus)
        self.assertTrue(overlay.windowFlags() & Qt.WindowTransparentForInput)
        self.assertTrue(overlay.testAttribute(Qt.WA_ShowWithoutActivating))
        overlay.event_state("mic", "Transcribing")
        overlay.event_state("mic", "Processing")
        overlay.event_state("next", "Queued")
        self.assertEqual(overlay.state, "Queued")
        overlay.event_state("next", "Cancelled")
        self.assertEqual(overlay.state, "Processing")
        for result in ("Saved", "Fallback", "Error", "Cancelled"):
            overlay.event_state("mic", result)
            self.assertEqual(overlay.state, result)
        overlay.clear_terminal()
        self.assertFalse(overlay.isVisible())
        for area in (QRect(-1920, 0, 1920, 1040), QRect(300, -400, 800, 590)):
            for corner in ("left", "right", "bottom", "top"):
                size = QSize(120, 40)
                self.assertTrue(area.contains(QRect(anchor(area, size, corner), size)))

    def test_hidden_window_queue_and_cancel_still_publish(self):
        from PySide6.QtCore import QTimer

        started, release = threading.Event(), threading.Event()

        def transcribe(_):
            started.set()
            release.wait(3)
            return RAW

        self.app.transcriber.transcribe = transcribe
        job = self.app._admit()
        self.app._start_worker(self.audio, job)
        self.assertTrue(started.wait(1))
        self.window.show()
        self.window.close()
        self.assertTrue(self.window.isHidden())
        beats = []
        QTimer.singleShot(0, lambda: beats.append(1))
        self.wait_until(lambda: bool(beats))
        self.window.show_and_raise()
        self.window.cancel_requested.emit()
        release.set()
        self.wait_until(lambda: self.app._worker is None)
        self.assertFalse(self.store.page())
        self.window.navigate("Artifacts")

    def test_search_rollback_keeps_old_text_and_revision(self):
        from history import StorageError

        s = self.store
        s.original("a", "source marker", True)
        s.result("a", "previous marker", 200)
        s._execute(
            """CREATE TRIGGER break_edit AFTER UPDATE OF current_preset ON artifacts
                      BEGIN SELECT RAISE(ABORT,'synthetic'); END""",
            (),
        )
        with self.assertRaises(StorageError):
            s.edit("a", "strict", 1, "replacement marker", "strict")
        self.assertEqual(s.page(query="previous")[0]["revision"], 1)
        self.assertFalse(s.page(query="replacement"))
        self.assertNotIn("replacement marker", self.logs.getvalue())

    def test_application_stage_events_and_hidden_notifications(self):
        app = self.app
        stages = []
        app.bridge.overlay_state.connect(lambda job, state: stages.append(state))
        app.recorder.start = lambda: None
        app.recorder.stop = lambda: self.audio
        app.postprocessor.enabled = True
        app.settings.set("notifications", False)
        notices = []
        self.window.notification.connect(notices.append)
        app._on_hotkey_press()
        app._on_hotkey_release()
        self.wait_until(lambda: app._worker is None)
        self.qt.processEvents()
        for state in ("Listening", "Transcribing", "Processing", "Saved"):
            self.assertIn(state, stages)
        self.assertEqual(notices, [])
        (row,) = self.store.page()
        self.assertIsInstance(row["stt_ms"], int)
        self.assertIsInstance(self.store.versions(row["id"])["strict"]["processing_ms"], int)
        self.assertTrue(self.window.isHidden())

    def test_model_preferences_apply_only_to_next_launch(self):
        folder = self.database.parent / "synthetic-whisper"
        folder.mkdir()
        for name in ("model.bin", "config.json", "tokenizer.json"):
            (folder / name).write_bytes(b"synthetic")
        with patch("gui.QFileDialog.getExistingDirectory", return_value=str(folder)):
            self.window._choose_stt()
        self.window.policy_combo.setCurrentIndex(self.window.policy_combo.findData("economy"))
        self.assertNotEqual(self.app.config.resource_policy, "economy")
        self.store.close()
        new = self.main.DictationApp(self.qt, database=self.database, legacy_dir=self.root)
        self.addCleanup(new.history.close)
        self.addCleanup(new.window.deleteLater)
        self.assertTrue(folder.samefile(new.config.model.name))
        self.assertEqual(new.config.resource_policy, "economy")
        self.assertEqual(new.window.stt_choice.text(), folder.name)
        new.window._reset_stt()
        self.assertIsNone(new.settings.get("stt_path"))
