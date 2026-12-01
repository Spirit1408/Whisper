"""Release regressions on synthetic inputs without writing Windows settings."""
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

from test_m0 import IsolatedApp

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import autostart
from postprocessor import SmartFailure, validate_candidate
from presets import BUILTINS


class ReleaseTests(unittest.TestCase):
    def test_packaged_autostart_quotes_the_actual_executable(self):
        import winreg
        path = r"C:\Example Folder\LocalAIInput.exe"
        with patch.object(sys, "workspace_executable", path, create=True), patch.object(winreg, "OpenKey"), \
                patch.object(winreg, "SetValueEx") as write, patch.object(winreg, "QueryValueEx") as read:
            self.assertTrue(autostart.set_enabled(True))
            self.assertEqual(write.call_args.args[-1], f'"{path}"')
            read.return_value = (f'"{path}"', winreg.REG_SZ)
            self.assertTrue(autostart.is_enabled())
            read.return_value = ("wscript.exe old.vbs", winreg.REG_SZ)
            self.assertFalse(autostart.is_enabled())

    def test_unicode_equivalent_preserves_lexical_protection(self):
        sample = "Não é a пʼятниця?"
        result = "Na\u0303o e\u0301 a п’ятниця?"
        self.assertEqual(validate_candidate(BUILTINS["strict"], sample, result), result)
        with self.assertRaises(SmartFailure):
            validate_candidate(BUILTINS["strict"], sample, "É a п’ятниця?")

    def test_rephrasing_cannot_silently_drop_a_question(self):
        for op in ("natural", "professional", "formatter"):
            with self.subTest(op=op), self.assertRaises(SmartFailure):
                validate_candidate(BUILTINS[op], "Há 12 cópias?", "Há 12 cópias.")


class ReleaseWorkspaceTests(IsolatedApp):
    def test_rejected_snapshot_and_failed_preference_leave_model_label_intact(self):
        from presets import InvalidPreset
        folder = self.database.parent / "rc-snapshot"
        folder.mkdir()
        for file in ("model.bin", "config.json", "tokenizer.json"):
            (folder / file).write_bytes(b"fixture")
        self.window = self.app.window
        label = self.window.stt_choice.text()
        with patch("gui.QFileDialog.getExistingDirectory", return_value=str(folder)):
            with patch("gui.local_file", side_effect=InvalidPreset("local_file_required")):
                self.window._choose_stt()
            with patch.object(self.window.settings, "set", return_value=False):
                self.window._choose_stt()
        self.assertEqual(self.window.stt_choice.text(), label)
        self.assertIsNone(self.window.settings.get("stt_path"))

    def test_resource_policy_labels_in_each_locale(self):
        window = self.app.window
        for lang in ("ru", "uk", "pt_BR", "en"):
            window.locale_combo.setCurrentIndex(window.locale_combo.findData(lang))
            index = window.policy_combo.findData("balanced")
            self.assertEqual(window.policy_combo.itemText(index) == "Balanced", lang == "en")
