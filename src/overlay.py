"""Passive Qt tool window. Audio publishes a scalar, the GUI samples it."""

from collections import deque
from PySide6.QtCore import QPoint, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QCursor, QGuiApplication, QPainter
from PySide6.QtWidgets import QHBoxLayout, QLabel, QWidget
from design import colors
from i18n import tr


def anchor(area, size, corner):
    margin = 18
    x = area.center().x() - size.width() // 2
    y = area.top() + margin if corner == "top" else area.bottom() - size.height() - margin
    if corner == "left":
        x = area.left() + margin
    elif corner == "right":
        x = area.right() - size.width() - margin
    return QPoint(
        max(area.left(), min(x, area.right() - size.width() + 1)),
        max(area.top(), min(y, area.bottom() - size.height() + 1)),
    )


class Wave(QWidget):
    def __init__(self):
        super().__init__()
        self.setFixedSize(52, 24)
        self.samples = deque([0.0] * 12, maxlen=12)
        self.color = QColor()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(Qt.NoPen)
        painter.setBrush(self.color)
        for i, level in enumerate(self.samples):
            height = max(2, min(23, level * 23))
            painter.drawRoundedRect(QRectF(2 + 4 * i, (24 - height) / 2, 2.5, height), 1.2, 1.2)


class Indicator(QWidget):
    def __init__(self, settings, level):
        super().__init__(
            None,
            Qt.Tool
            | Qt.FramelessWindowHint
            | Qt.WindowStaysOnTopHint
            | Qt.WindowDoesNotAcceptFocus
            | Qt.WindowTransparentForInput,
        )
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setFocusPolicy(Qt.NoFocus)
        self.settings = settings
        self.level = level
        self.active = {}
        self.terminal = None
        self.state = None
        self.screen_name = ""
        row = QHBoxLayout(self)
        row.setContentsMargins(16, 9, 16, 9)
        row.setSpacing(12)
        self.wave = Wave()
        self.label = QLabel()
        row.addWidget(self.wave)
        row.addWidget(self.label)
        self.sample = QTimer(self, interval=50)
        self.sample.timeout.connect(self._sample)
        self.dismiss = QTimer(self, interval=1600, singleShot=True)
        self.dismiss.timeout.connect(self.clear_terminal)
        app = QGuiApplication.instance()
        app.screenRemoved.connect(self.reposition)
        app.screenAdded.connect(self._watch_screen)
        for screen in app.screens():
            self._watch_screen(screen)

    def _watch_screen(self, screen):
        screen.availableGeometryChanged.connect(self.reposition)
        screen.logicalDotsPerInchChanged.connect(self.reposition)

    def reposition(self, *_):
        screens = QGuiApplication.screens()
        selected = self.settings.get("overlay_screen") or self.screen_name
        screen = next((s for s in screens if s.name() == selected), None)
        screen = screen or QGuiApplication.screenAt(QCursor.pos()) or QGuiApplication.primaryScreen()
        if screen:
            self.move(
                anchor(
                    screen.availableGeometry(), self.size(), self.settings.get("overlay_corner", "bottom")
                )
            )

    def event_state(self, job, state):
        if state == "Ended":
            if job in self.active:
                self.active.pop(job)
                self.refresh()
            return
        if state in ("Listening", "Queued", "Transcribing", "Processing"):
            if state == "Listening" or not self.active:
                screen = QGuiApplication.screenAt(QCursor.pos())
                self.screen_name = screen.name() if screen else ""
            self.active[job] = state
            self.terminal = None
        else:
            self.active.pop(job, None)
            self.terminal = None if state == "Idle" else state
            self.dismiss.start()
        self.refresh()

    def clear_terminal(self):
        self.terminal = None
        self.refresh()

    def refresh(self):
        state = next(
            (s for s in ("Listening", "Queued", "Processing", "Transcribing") if s in self.active.values()),
            self.terminal,
        )
        if not state or not self.settings.get("overlay_enabled", True):
            self.state = None
            self.hide()
            self.sample.stop()
            return
        if self.state != state:
            self.wave.samples = deque([0.0] * 12, maxlen=12)
        self.state = state
        p = colors(self.settings.get("theme", "system"))
        self.wave.color = QColor(p.accent)
        self.wave.setVisible(state == "Listening")
        self.label.setText(tr(state))
        self.label.setStyleSheet(f"background:transparent;color:{p.ink};font:600 10pt 'Segoe UI';")
        self.adjustSize()
        self.reposition()
        self.show()
        if state == "Listening":
            self.sample.start()
        else:
            self.sample.stop()
        self.update()

    def _sample(self):
        self.wave.samples.append(self.level())
        self.wave.update()

    def paintEvent(self, event):
        p = colors(self.settings.get("theme", "system"))
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setBrush(QColor(p.surface))
        painter.setPen(QColor(p.error if self.state == "Error" else p.accent))
        painter.drawRoundedRect(QRectF(self.rect()).adjusted(1, 1, -1, -1), 12, 12)
