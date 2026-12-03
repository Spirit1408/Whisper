"""RC-PASTE regressions. All recipients, audio and stored artifacts are synthetic."""
import ctypes as C
from ctypes import wintypes as W
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock, patch

from test_m0 import EDIT, RAW, IsolatedApp
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from cursor_delivery import CursorTarget, FocusEvents, RawHeader, acceptable, unicode_events


class CursorIntegration(IsolatedApp):
    def setUp(self):
        super().setUp()
        self.combo = self.app.window.delivery_combo
        self.combo.setCurrentIndex(self.combo.findData("cursor"))
        self.transport = Mock()
        self.app.jobs.delivery = self.transport
        self.attempt = self.transport.capture_cursor.return_value
        self.attempt.verify.return_value = True
        self.attempt.deliver.return_value = "paste_dispatched"
        self.block("sounddevice.InputStream")

    def record(self, smart=False, during=None):
        self.app.postprocessor.enabled = smart
        self.app._on_hotkey_press()
        self.assertTrue(self.app.recorder.is_recording)
        self.app.recorder._callback(self.audio.reshape(-1, 1), len(self.audio), None, None)
        if during:
            during()
        self.app._on_hotkey_release()
        worker = self.app._worker
        if worker:
            worker.join(5)
            self.assertFalse(worker.is_alive())
        self.qt.processEvents()
        return self.app.history.page()[0]

    def test_persisted_mode_dispatches_one_saved_voice_result(self):
        self.assertEqual(self.app.history.preferences()["delivery_mode"], "cursor")
        for smart, expected in ((False, RAW), (True, EDIT)):
            self.attempt.deliver.reset_mock()
            def dispatch(value):
                job = self.app.jobs.active
                row = self.app.history.entry(job.id)
                self.assertEqual((row["text"], row["delivery"]), (expected, "dispatching"))
                return "paste_dispatched"
            self.attempt.deliver.side_effect = dispatch
            self.assertEqual(self.record(smart)["delivery"], "paste_dispatched")
            self.attempt.deliver.assert_called_once_with(expected)
        self.transport.capture.assert_not_called()
        self.read.assert_not_called()
        self.copy.assert_not_called()

    def test_mode_switch_revokes_recording_and_cancellation_closes_attempt(self):
        row = self.record(during=lambda: self.combo.setCurrentIndex(self.combo.findData("auto")))
        self.assertEqual((row["text"], row["delivery"]), (RAW, "skipped"))
        self.attempt.deliver.assert_not_called()
        self.combo.setCurrentIndex(self.combo.findData("cursor"))
        self.app._on_hotkey_press()
        self.app._on_cancel()
        self.assertIsNone(self.app.jobs.active)
        self.assertEqual(self.attempt.close.call_count, 2)

    def test_changed_field_and_failed_smart_result_are_manual(self):
        self.attempt.verify.return_value = False
        self.assertEqual(self.record()["delivery"], "skipped")
        self.attempt.verify.return_value = True
        self.http.side_effect = TimeoutError()
        row = self.record(True)
        self.assertEqual((row["original"], row["delivery"]), (RAW, "skipped"))
        self.attempt.deliver.assert_not_called()

    def test_text_commands_never_acquire_a_cursor_target(self):
        from input_policy import InputText
        job = self.app._admit(auto=True, input_text=InputText("manual", "synthetic"))
        self.assertFalse(job.auto)
        self.app.jobs.release(job)
        self.transport.capture_cursor.assert_not_called()

    def test_preference_write_failure_restores_previous_mode(self):
        with patch.object(self.app.settings, "set", return_value=False):
            self.combo.setCurrentIndex(self.combo.findData("artifact"))
        self.assertEqual(self.combo.currentData(), "cursor")


class CursorInputTests(unittest.TestCase):
    def test_unicode_batch_has_no_virtual_key_and_preserves_utf16(self):
        value = "а 🙂‍💻"  # NBSP, astral characters and ZWJ
        self.assertTrue(acceptable(value))
        self.assertFalse(acceptable("x\x00y"))
        events = unicode_events(value)
        units = bytearray()
        for down, up in zip(events[::2], events[1::2]):
            a, b = down.data.key, up.data.key
            self.assertEqual((a.vk, b.vk, a.flags, b.flags, a.scan), (0, 0, 4, 6, b.scan))
            units.extend(a.scan.to_bytes(2, "little"))
        self.assertEqual(units.decode("utf-16-le"), value)

    def test_multiline_draft_and_partial_dispatch_never_generate_return_or_retry(self):
        target = CursorTarget.__new__(CursorTarget)
        target.editor = Mock()
        target.editor.covers_plain_field.return_value = False
        target.valid = Mock(return_value=True)
        target.key = Mock(return_value=0)
        target.send = Mock(return_value=1)
        self.assertEqual(target.deliver("a\r\nb"), "unknown")
        target.send.assert_called_once()
        keys = target.send.call_args.args[1]
        self.assertEqual([e.data.key.scan for e in keys[::2]], [97, 0x2028, 98])
        self.assertEqual(target.deliver("a\tb"), "skipped")
        target.valid.return_value = False
        self.assertEqual(target.deliver("later"), "skipped")
        target.send.assert_called_once()

    def test_navigation_revokes_even_when_the_editor_is_reused(self):
        guard = FocusEvents.__new__(FocusEvents)
        guard.recording_keys = {0x11, 0x5B}
        def observed(kind, flags, key):
            def read(handle, command, buf, size, header):
                RawHeader.from_buffer(buf).kind = kind
                W.WORD.from_buffer(buf, header + 4).value = flags
                W.WORD.from_buffer(buf, header + 6).value = key
                return header + 16
            guard.raw = read
            return guard.interrupted(0)
        self.assertFalse(observed(0, 0, 0))  # moving the pointer
        self.assertTrue(observed(0, 1, 0))   # click in another conversation
        self.assertFalse(observed(1, 0, 0x11))
        self.assertTrue(observed(1, 0, 9))   # tab navigation


if __name__ == "__main__":
    unittest.main()

