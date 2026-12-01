"""Run with the shipped python.exe. Only test data and explicitly resident models."""
import os
from pathlib import Path
import sys
import shutil
from tempfile import TemporaryDirectory
from unittest.mock import patch

BUNDLE = Path(sys.executable).resolve().parent
if not (BUNDLE / "LocalAIInput.exe").is_file():
    raise SystemExit("Use python.exe from the release folder")
sys.path.append(str(Path(__file__).resolve().parents[2] / "tests"))
os.environ["QT_PLUGIN_PATH"] = str(BUNDLE / "packages/PySide6/plugins")

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QApplication
from gui import MainWindow
from history import HistoryStore
from main import DictationApp, RECOMMENDED_MODEL
from settings import SettingsStore
from synthetic_speech import expected_meaning, synthetic_speech


def measure(profile):
    qt = QApplication([])
    db = profile / "artifacts.sqlite3"
    pcm = synthetic_speech()
    host = DictationApp(qt, database=db, legacy_dir=profile)
    host.window.setAttribute(Qt.WA_DontShowOnScreen)
    try:
        # No sockets are permitted during Raw, including DNS. Native libraries
        # still require the separate clean-host, physically offline acceptance.
        raw_phase = [True]
        def sockets(event, args):
            if event in ("socket.connect", "socket.getaddrinfo", "socket.sendto"):
                if raw_phase[0] or event == "socket.connect" and args[1][0] not in ("127.0.0.1", "::1"):
                    raise RuntimeError("unexpected_network")
        sys.addaudithook(sockets)
        host._load_model()
        assert host._stt_state == "ready", "STT unavailable"
        host._process(pcm)
        qt.processEvents()
        row = host.history.page()[0]
        assert expected_meaning(row["original"]) and row["storage"] == "original"
        assert row["delivery"] == "not_requested"
        print("PASS CUDA Raw + VAD with Python network blocked", flush=True)
        raw_phase[0] = False
        loaded = host._read_loaded()
        if RECOMMENDED_MODEL not in loaded:
            raise RuntimeError("Required already resident Qwen2.5 unavailable")
        host.postprocessor.model = loaded[RECOMMENDED_MODEL]
        selector = host.window.presets.active
        selector.setCurrentIndex(selector.findData("strict"))
        host._process(pcm)
        qt.processEvents()
        row = host.history.page()[0]
        assert expected_meaning(row["text"]) and row["storage"] == "result"
        assert row["processing"] == "ready" and row["delivery"] == "not_requested"
        print("PASS GPU STT, real local Smart, SQLite Original/result", flush=True)
        host.window._open_entry(row["id"], "strict")
        exported = profile / "export.txt"
        with patch("gui.QFileDialog.getSaveFileName", return_value=(str(exported), "Text")):
            host.window._export()
        assert exported.read_bytes() == row["text"].encode("utf-8")
        print("PASS editor export to a new UTF-8 file", flush=True)
        host.window.theme_combo.setCurrentIndex(host.window.theme_combo.findData("dark"))
        host.window.locale_combo.setCurrentIndex(host.window.locale_combo.findData("uk"))
    finally:
        # Exercise the real menu action and the aboutToQuit connection.
        qt.aboutToQuit.connect(host._shutdown)
        QTimer.singleShot(0, host.tray.quit_action.trigger)
        qt.exec()
        assert host._closing.is_set()
    restored = profile / "restored"
    restored.mkdir()
    shutil.copyfile(db, restored / db.name)
    again = HistoryStore(restored / db.name, restored)
    try:
        settings = SettingsStore(again)
        window = MainWindow(settings, again, lambda: [])
        assert settings.get("locale") == "uk" and settings.get("theme") == "dark"
        assert settings.get("active_preset") == "strict" and len(again.page()) == 2
        assert all(row["delivery"] == "not_requested" for row in again.page())
        window.hide()
    finally:
        again.close()
    print("PASS closed database backup, preferences and delivery state in restored profile")


if __name__ == "__main__":
    with TemporaryDirectory(prefix="rc-speech-") as tmp:
        measure(Path(tmp))
