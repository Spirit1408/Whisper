"""One Qt translation context for Workspace and its presentation components."""

from pathlib import Path
from PySide6.QtCore import QCoreApplication, QTranslator


class WorkspaceTranslator(QTranslator):
    def __init__(self, language, parent):
        super().__init__(parent)
        self.catalog = {}
        if language != "en":
            column = {"ru": 1, "uk": 2, "pt_BR": 3}[language]
            for line in Path(__file__).with_name("workspace.tsv").read_text(encoding="utf-8").splitlines():
                fields = line.split("\t")
                self.catalog[fields[0]] = fields[column]

    def isEmpty(self):
        return not self.catalog

    def translate(self, context, source, disambiguation=None, n=-1):
        if context in ("Workspace", "QPlatformTheme", "QDialogButtonBox", "QMessageBox"):
            return self.catalog.get(source)
        return None


def set_language(language):
    app = QCoreApplication.instance()
    previous = getattr(app, "_workspace_translator", None)
    if previous:
        app.removeTranslator(previous)
        previous.deleteLater()
    app._workspace_translator = WorkspaceTranslator(language, app)
    if language != "en":
        app.installTranslator(app._workspace_translator)


def preset_label(preset, *, include_language=True):
    if preset.custom:
        return tr("Custom") + " · " + preset.name if include_language else preset.name
    name = tr(preset.name)
    return f"{name} → {preset.language}" if include_language and preset.language else name


def tr(source):
    return QCoreApplication.translate("Workspace", source)
