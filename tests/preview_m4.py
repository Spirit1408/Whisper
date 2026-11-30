"""Render only synthetic Qt windows. No backend, microphone, clipboard or live profile."""

import argparse
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from unittest.mock import patch


def main(output):
    if os.name == "nt":
        os.environ["QT_QPA_PLATFORM"] = "windows"
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QApplication
    import numpy as np
    from audio_recorder import AudioRecorder
    from command_palette import CommandPalette
    from gui import MainWindow
    from history import HistoryStore
    from overlay import Indicator
    from presets import BUILTINS
    from settings import SettingsStore

    app = QApplication([])
    output.mkdir(parents=True, exist_ok=True)

    def capture(widget, name):
        app.processEvents()
        if not widget.grab().save(str(output / (name + ".png"))):
            raise RuntimeError("preview_write_failed")

    with (
        TemporaryDirectory() as temp,
        patch("gui.list_input_devices", return_value=[]),
        patch("autostart.is_enabled", return_value=False),
    ):
        folder = Path(temp)
        store = HistoryStore(folder / "artifacts.sqlite3", folder)
        try:
            notes = [
                "Check the microphone level before the recording session.",
                "The draft is ready for a second pass. Keep the short introduction.",
                "Review the three alternatives and export the selected translation.",
                "Compare the two interface themes with the studio team.",
                "Send the revised outline on Thursday. Keep the review local.",
                "Workshop notes: confirm the room, prepare the materials and share a short agenda.",
            ]
            for i, note in enumerate(notes):
                key = f"sample-{i}"
                store.original(
                    key,
                    note,
                    i == 5,
                    preset=BUILTINS["formatter"],
                    model="Qwen2.5 14B",
                    stt_model="large-v3-turbo",
                    stt_ms=284,
                )
                store._execute("UPDATE artifacts SET created_at=? WHERE id=?", (1795861200 + i * 960, key))
            store.result(
                "sample-5",
                "Workshop notes\n\nConfirm the room reservation for Thursday.\n\nPrepare the materials and share a short agenda with the studio team.",
                684,
            )
            store.favorite("sample-5", True)
            store.favorite("sample-2", True)
            settings = SettingsStore(store)
            window = MainWindow(settings, store, lambda: [])
            window.setAttribute(Qt.WA_DontShowOnScreen)
            window.resize(1160, 736)
            window.show()
            window._open_entry("sample-5")
            window.theme_combo.setCurrentIndex(window.theme_combo.findData("light"))
            capture(window, "workspace-light")
            window.theme_combo.setCurrentIndex(window.theme_combo.findData("dark"))
            capture(window, "workspace-dark")
            dialog = CommandPalette(window)
            dialog.setAttribute(Qt.WA_DontShowOnScreen)
            dialog.query.setText("")
            dialog.show()
            capture(dialog, "palette")
            dialog.close()
            window.locale_combo.setCurrentIndex(window.locale_combo.findData("ru"))
            window.navigate("Settings")
            capture(window, "settings-ru")
            window.navigate("Diagnostics")
            window.show_diagnostics("Local diagnostics unavailable.")
            capture(window, "diagnostics-ru")
            recorder = AudioRecorder()
            recorder._recording = True
            recorder._buffer = np.empty(4096, dtype=np.float32)
            overlay = Indicator(settings, lambda: recorder.level)
            overlay.setAttribute(Qt.WA_DontShowOnScreen)
            overlay.event_state("sample", "Listening")
            for peak in (0.12, 0.22, 0.5, 0.65, 0.4, 0.3, 0.8, 0.96, 0.5, 0.2, 0.4, 0.16):
                pcm = (peak * np.sin(np.arange(200) * 0.17)).astype(np.float32).reshape(-1, 1)
                recorder._callback(pcm, len(pcm), None, None)
                overlay._sample()
            capture(overlay, "overlay")
            overlay.hide()
            window.hide()
        finally:
            store.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("output", type=Path)
    main(parser.parse_args().output)
