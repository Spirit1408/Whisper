"""Shared Qt Widgets palette, type scale and compact navigation icons."""

from dataclasses import dataclass
from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QGuiApplication, QIcon, QPainter, QPen, QPixmap, QPolygonF


CONTROL_RADIUS = 6
PANEL_RADIUS = 8
ROW_GAP = 7
BODY_PT = 10
CAPTION_PT = 9


@dataclass(frozen=True)
class Colors:
    canvas: str
    sidebar: str
    surface: str
    hover: str
    line: str
    ink: str
    secondary: str
    selected: str
    accent: str
    primary: str
    on_primary: str
    error: str


DARK = Colors(
    "#181c21",
    "#14181c",
    "#20262c",
    "#293137",
    "#394249",
    "#edf1ef",
    "#a4b2b1",
    "#223c36",
    "#8ad8b6",
    "#96dfc0",
    "#142820",
    "#ffaaa8",
)
LIGHT = Colors(
    "#fafbf9",
    "#f1f4f1",
    "#ffffff",
    "#e8eeea",
    "#d1dad4",
    "#182621",
    "#51665c",
    "#dceee3",
    "#176247",
    "#235d47",
    "#ffffff",
    "#a32d32",
)


def colors(theme):
    dark = QGuiApplication.styleHints().colorScheme() == Qt.ColorScheme.Dark
    return DARK if theme == "dark" or (theme == "system" and dark) else LIGHT


def stylesheet(p):
    return f"""
    QWidget {{background:{p.canvas};color:{p.ink};font-family:'Segoe UI';font-size:{BODY_PT}pt;}}
    QWidget#sidebar, QWidget#sidebar QLabel {{background:{p.sidebar};}}
    QLabel, QCheckBox, QStatusBar, QFrame#card QLabel {{background:transparent;}}
    QLabel#brand {{font-size:14pt;font-weight:650;}}
    QLabel#heading {{font-size:20pt;font-weight:650;}}
    QLabel#subheading {{font-size:13pt;font-weight:600;}}
    QLabel#caption, QLabel#cardTime, QStatusBar {{color:{p.secondary};font-size:{CAPTION_PT}pt;}}
    QLabel#section {{font-size:{CAPTION_PT}pt;color:{p.secondary};font-weight:600;}}
    QLabel#notice {{background:{p.selected};padding:8px 12px;border-radius:{CONTROL_RADIUS}px;}}
    QLabel#notice[severity="error"] {{color:{p.error};background:{p.surface};border:1px solid {p.error};}}
    QPushButton, QComboBox, QSpinBox, QLineEdit {{background:{p.surface};border:1px solid {p.line};
        border-radius:{CONTROL_RADIUS}px;padding:5px 9px;min-height:18px;}}
    QPushButton:hover, QComboBox:hover {{background:{p.hover};}}
    QPushButton:pressed, QPushButton:checked {{background:{p.selected};color:{p.accent};}}
    QPushButton#primary {{background:{p.primary};color:{p.on_primary};font-weight:600;}}
    QPushButton#primary:hover {{background:{p.accent};}}
    QPushButton#nav {{text-align:left;background:transparent;border:1px solid transparent;
        padding:7px 10px;}}
    QPushButton#nav:hover {{background:{p.hover};}}
    QPushButton#nav:checked {{background:{p.selected};color:{p.accent};font-weight:600;}}
    QPushButton:disabled, QComboBox:disabled {{color:{p.secondary};background:{p.sidebar};}}
    QLineEdit:focus, QPlainTextEdit:focus, QPushButton:focus, QComboBox:focus, QCheckBox:focus,
        QSpinBox:focus, QListWidget:focus, QFrame#card:focus {{border:1px solid {p.accent};}}
    QPlainTextEdit, QListWidget {{border:1px solid {p.line};border-radius:{PANEL_RADIUS}px;background:{p.surface};
        padding:9px;selection-background-color:{p.primary};selection-color:{p.on_primary};}}
    QPlainTextEdit#editor {{font-size:12pt;padding:14px;}}
    QComboBox QAbstractItemView, QListWidget::item:selected {{background:{p.surface};
        selection-background-color:{p.selected};selection-color:{p.accent};}}
    QListWidget::item {{padding:7px;}} QListWidget::item:selected {{background:{p.selected};color:{p.accent};}}
    QFrame#card {{background:{p.surface};border:1px solid {p.line};border-radius:7px;}}
    QFrame#card:hover {{border-color:{p.secondary};}}
    QFrame#card[selected="true"] {{border-color:{p.accent};background:{p.selected};}}
    QTabWidget::pane {{border:1px solid {p.line};border-radius:{PANEL_RADIUS}px;}}
    QTabBar::tab {{background:{p.sidebar};color:{p.secondary};padding:6px 12px;}}
    QTabBar::tab:hover {{background:{p.hover};}}
    QTabBar::tab:selected {{color:{p.accent};border-bottom:2px solid {p.accent};}}
    QFrame#rule, QSplitter::handle {{background:{p.line};}}
    QScrollArea, QStatusBar::item {{border:0;}}
    QScrollBar:vertical {{background:transparent;width:8px;}}
    QScrollBar::handle:vertical {{background:{p.line};min-height:24px;border-radius:3px;}}
    QScrollBar::add-line:vertical,QScrollBar::sub-line:vertical {{height:0;}}
    QToolTip {{background:{p.surface};color:{p.ink};border:1px solid {p.line};padding:4px;}}
    """


def icon(name, color):
    pix = QPixmap(48, 48)
    pix.fill(Qt.transparent)
    painter = QPainter(pix)
    painter.setRenderHint(QPainter.Antialiasing)
    painter.scale(2, 2)
    pen = QPen(QColor(color), 1.6, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)
    painter.setPen(pen)

    def line(*points):
        painter.drawPolyline(QPolygonF([QPointF(x, y) for x, y in points]))

    if name == "Artifacts":
        painter.drawRoundedRect(QRectF(5, 3, 14, 18), 2, 2)
        line((8, 9), (16, 9))
        line((8, 13), (14, 13))
    elif name == "Favorites":
        line(
            (12, 3),
            (15, 9),
            (21, 10),
            (16.5, 15),
            (17.5, 21),
            (12, 18),
            (6.5, 21),
            (7.5, 15),
            (3, 10),
            (9, 9),
            (12, 3),
        )
    elif name == "Trash":
        line((4, 7), (20, 7))
        line((7, 8), (8, 20), (16, 20), (17, 8))
        line((10, 4), (14, 4))
    elif name == "Presets":
        for y, x in ((6, 9), (12, 15), (18, 10)):
            line((4, y), (x - 3, y))
            painter.drawEllipse(QPointF(x, y), 2, 2)
            line((x + 3, y), (20, y))
    elif name == "Models":
        line((12, 3), (21, 8), (12, 13), (3, 8), (12, 3))
        line((3, 12), (12, 17), (21, 12))
        line((3, 16), (12, 21), (21, 16))
    elif name == "Diagnostics":
        line((2, 13), (7, 13), (10, 5), (14, 19), (17, 11), (22, 11))
    elif name == "Input workspace":
        painter.drawRoundedRect(QRectF(3, 6, 18, 12), 2, 2)
        line((6, 10), (18, 10))
        line((8, 14), (16, 14))
    elif name == "Settings":
        for radius in (8, 3):
            painter.drawEllipse(QPointF(12, 12), radius, radius)
    elif name == "Search":
        painter.drawEllipse(QRectF(4, 4, 11, 11))
        line((14, 14), (20, 20))
    elif name in ("Navigation", "Artifact list", "Editor"):
        painter.drawRoundedRect(QRectF(3, 5, 18, 14), 2, 2)
        x = 9 if name == "Navigation" else 15
        line((x, 5), (x, 19))
        if name == "Artifact list":
            line((9, 5), (9, 19))
    else:
        for x, h in ((4, 4), (8, 10), (12, 17), (16, 12), (20, 6)):
            line((x, 12 - h / 2), (x, 12 + h / 2))
    painter.end()
    pix.setDevicePixelRatio(2)
    return QIcon(pix)
