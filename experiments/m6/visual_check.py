"""Exercise native packaged Qt layouts on a disposable data set at one scale per process."""
import argparse
from contextlib import closing
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from unittest.mock import patch

bundle = Path(sys.executable).resolve().parent
if not (bundle / "LocalAIInput.exe").is_file():
    raise SystemExit("Run using the release runtime")
os.environ["QT_PLUGIN_PATH"] = str(bundle / "packages/PySide6/plugins")
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QPushButton
from command_palette import CommandPalette
from gui import MainWindow
from history import HistoryStore
from i18n import tr
from settings import SettingsStore
from workspace import SECTIONS


def check(out):
    app = QApplication([])
    out.mkdir(parents=True, exist_ok=True)
    tested = 0
    clipped = set()
    with TemporaryDirectory(prefix="rc-ui-") as name, closing(HistoryStore(Path(name)/"ui.sqlite3", name)) as store, \
            patch("gui.list_input_devices", return_value=[]), patch("autostart.is_enabled", return_value=False):
        store.original("sample", "Preparar a pauta da reunião de quinta-feira.", False)
        window = MainWindow(SettingsStore(store), store, lambda: [])
        window.setAttribute(Qt.WA_DontShowOnScreen)
        window.resize(1120, 720)
        window.show()
        for lang in ("en", "ru", "uk", "pt_BR"):
            window.locale_combo.setCurrentIndex(window.locale_combo.findData(lang))
            for theme in ("system", "light", "dark"):
                window.theme_combo.setCurrentIndex(window.theme_combo.findData(theme))
                for section in SECTIONS:
                    window.navigate(section)
                    app.processEvents()
                    assert window.section == section and window._nav[section].text() == tr(section)
                    for button in window.findChildren(QPushButton):
                        if not button.isVisibleTo(window) or not button.text():
                            continue
                        if button.fontMetrics().horizontalAdvance(button.text()) > button.width():
                            clipped.add((lang, section, button.property("source") or button.objectName()))
                    tested += 1
                if (lang, theme) in (("ru", "light"), ("pt_BR", "dark"), ("uk", "system")):
                    section = {"ru": "Input workspace", "pt_BR": "Artifacts", "uk": "Models"}[lang]
                    window.navigate(section)
                    if section == "Artifacts":
                        window._open_entry("sample")
                    if section == "Input workspace":
                        window.manual_text.setPlainText("Проверить программу встречи в четверг.")
                    app.processEvents()
                    assert window.grab().save(str(out / f"{lang}-{theme}.png"))
        window.navigate("Artifacts")
        dialog = CommandPalette(window)
        dialog.setAttribute(Qt.WA_DontShowOnScreen)
        dialog.show()
        app.processEvents()
        assert dialog.query.accessibleName() == tr("Command palette")
        dialog.hide()
        window.hide()
    print(f"{tested} layouts; Qt DPR {app.primaryScreen().devicePixelRatio()}; clipped labels: {sorted(clipped)}")
    if clipped:
        raise RuntimeError("Visible button text exceeds its width")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("output", type=Path)
    check(cli.parse_args().output)
