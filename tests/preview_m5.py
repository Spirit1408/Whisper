"""Capture only the M5 widgets, with a synthetic local profile and no global hooks."""
import argparse
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from unittest.mock import patch


def render(output):
    os.environ["QT_QPA_PLATFORM"] = "windows"
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QApplication
    from gui import MainWindow
    from history import HistoryStore
    from input_ui import ActionDialog, ProfileDialog, ShortcutDialog
    from settings import SettingsStore

    app = QApplication([])
    output.mkdir(exist_ok=True, parents=True)
    def capture(widget, name):
        widget.setAttribute(Qt.WA_DontShowOnScreen)
        widget.show()
        app.processEvents()
        if not widget.grab().save(str(output / (name + ".png"))):
            raise OSError("capture_failed")

    with TemporaryDirectory() as temp, patch("gui.list_input_devices", return_value=[]), patch("autostart.is_enabled", return_value=False):
        folder = Path(temp)
        store = HistoryStore(folder / "preview.sqlite3", folder)
        try:
            settings = SettingsStore(store)
            settings.set_many({"locale":"ru", "theme":"light", "app_exclusions":["example.exe"],
                               "app_profiles":{r"c:\apps\example-editor.exe":{"preset":"strict","delivery":"preview"}}})
            host = MainWindow(settings, store, lambda: [])
            host.resize(1050, 688)
            host.navigate("Input workspace")
            host.manual_text.setPlainText("Встреча в четверг. Проверить микрофон и подготовить короткую повестку.")
            capture(host, "sources")
            for cls, name in ((ActionDialog,"actions"), (ProfileDialog,"profiles"), (ShortcutDialog,"shortcuts")):
                dialog = cls(host)
                if isinstance(dialog, ProfileDialog):
                    dialog.list.setCurrentIndex(1)
                capture(dialog, name)
                dialog.hide()
                dialog.deleteLater()
            host.hide()
        finally:
            store.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("output", type=Path)
    render(parser.parse_args().output)
