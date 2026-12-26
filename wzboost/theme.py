"""Thème « Luna » inspiré de Windows XP : feuille de style Qt, icônes vectorielles dessinées
pour Vodka RDNA Boost, barre de titre personnalisée et cadre de fenêtre redimensionnable.

Purement visuel : aucune fonction de l'application ne dépend de ce module. Les icônes sont
des SVG originaux (pas de logos ni d'images de Microsoft).
"""
from __future__ import annotations

from PySide6.QtCore import QByteArray, QPoint, QRectF, Qt
from PySide6.QtGui import QColor, QIcon, QPainter, QPixmap
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import (
    QGraphicsDropShadowEffect, QHBoxLayout, QLabel, QPushButton, QToolButton, QVBoxLayout, QWidget,
)

from .store import APP_DIR

# ---------- Icônes (SVG maison, viewBox 40×40) ----------

ICONS: dict[str, str] = {
    "app": '<circle cx="20" cy="20" r="17" fill="#ffcf3f" stroke="#b07a00" stroke-width="2"/>'
           '<path d="M22 6 L12 22 H20 L17 34 L29 17 H21 Z" fill="#e0561b" stroke="#8a2f0a"/>',
    "profils": '<rect x="8" y="9" width="24" height="26" rx="2" fill="#dde6f5" stroke="#5a6f96" stroke-width="2"/>'
               '<rect x="13" y="5" width="14" height="7" rx="2" fill="#5a6f96"/>'
               '<path d="M13 20 L17 24 L27 15" stroke="#2f9a22" stroke-width="3" fill="none"/>',
    "ecran": '<rect x="3" y="6" width="34" height="23" rx="3" fill="#2a62c9" stroke="#0d3a8f" stroke-width="2"/>'
             '<rect x="7" y="10" width="26" height="15" fill="#8fd1ff"/>'
             '<circle cx="14" cy="17" r="4" fill="#e33"/><circle cx="20" cy="17" r="4" fill="#3b3"/>'
             '<circle cx="26" cy="17" r="4" fill="#33e"/><rect x="14" y="31" width="12" height="4" fill="#9a9a9a"/>',
    "audio": '<path d="M7 15 H13 L22 8 V32 L13 25 H7 Z" fill="#7aa7e8" stroke="#1e4fa8" stroke-width="2"/>'
             '<path d="M26 14 Q31 20 26 26 M29 10 Q37 20 29 30" stroke="#1e4fa8" stroke-width="3" fill="none"/>',
    "latency": '<rect x="3" y="7" width="34" height="25" rx="3" fill="#ffe27a" stroke="#b07a00" stroke-width="2"/>'
               '<path d="M7 26 L14 17 L20 22 L33 10" stroke="#d1451b" stroke-width="3.5" fill="none"/>',
    "ultra": '<circle cx="20" cy="20" r="17" fill="#ffcf3f" stroke="#b07a00" stroke-width="2"/>'
             '<path d="M22 6 L12 22 H20 L17 34 L29 17 H21 Z" fill="#e0561b" stroke="#8a2f0a"/>',
    "gpu": '<rect x="3" y="11" width="34" height="19" rx="2" fill="#4b4f57" stroke="#1b1d22" stroke-width="2"/>'
           '<circle cx="14" cy="20.5" r="6" fill="#9aa3b0" stroke="#1b1d22" stroke-width="1.5"/>'
           '<circle cx="27" cy="20.5" r="6" fill="#9aa3b0" stroke="#1b1d22" stroke-width="1.5"/>'
           '<rect x="6" y="30" width="9" height="5" fill="#d4a017"/>',
    "pc": '<rect x="10" y="3" width="20" height="34" rx="2" fill="#d9d9d9" stroke="#5a5a5a" stroke-width="2"/>'
          '<rect x="14" y="8" width="12" height="3" fill="#3aa13a"/><rect x="14" y="14" width="12" height="3" fill="#5a5a5a"/>'
          '<circle cx="20" cy="29" r="3" fill="#2a62c9"/>',
    "priorite": '<path d="M20 4 L34 12 V22 C34 30 27 35 20 37 C13 35 6 30 6 22 V12 Z" fill="#3aa13a" stroke="#1f6b1f" '
                'stroke-width="2"/><path d="M20 11 V27 M13 18 L20 11 L27 18" stroke="#fff" stroke-width="3.5" fill="none"/>',
    "freezes": '<circle cx="20" cy="20" r="16" fill="#cfe9ff" stroke="#2a62c9" stroke-width="2"/>'
               '<path d="M20 7 V33 M8.7 13.5 L31.3 26.5 M8.7 26.5 L31.3 13.5" stroke="#2a62c9" stroke-width="2.5"/>',
    "reseau": '<circle cx="20" cy="20" r="16" fill="#8fd1ff" stroke="#1e4fa8" stroke-width="2"/>'
              '<path d="M4 20 H36 M20 4 C11 12 11 28 20 36 M20 4 C29 12 29 28 20 36" stroke="#1e4fa8" '
              'stroke-width="2" fill="none"/>',
    "back": '<circle cx="20" cy="20" r="17" fill="#3aa13a" stroke="#1f6b1f" stroke-width="2"/>'
            '<path d="M23 11 L14 20 L23 29" stroke="#fff" stroke-width="4.5" fill="none"/>',
    "forward": '<circle cx="20" cy="20" r="17" fill="#3aa13a" stroke="#1f6b1f" stroke-width="2"/>'
               '<path d="M17 11 L26 20 L17 29" stroke="#fff" stroke-width="4.5" fill="none"/>',
    "analyze": '<circle cx="16" cy="16" r="11" fill="#cfe6ff" stroke="#2a62c9" stroke-width="3"/>'
               '<path d="M24 24 L36 36" stroke="#8a5a1c" stroke-width="5"/>',
    "measure": '<rect x="3" y="7" width="34" height="25" rx="3" fill="#ffe27a" stroke="#b07a00" stroke-width="2"/>'
               '<path d="M7 26 L14 17 L20 22 L33 10" stroke="#d1451b" stroke-width="3.5" fill="none"/>',
    "restore": '<circle cx="20" cy="20" r="17" fill="#2a62c9" stroke="#0d3a8f" stroke-width="2"/>'
               '<path d="M12 20 A8 8 0 1 0 20 12" stroke="#fff" stroke-width="3.5" fill="none"/>'
               '<path d="M20 6 V18 L28 12 Z" fill="#fff"/>',
    "log": '<rect x="8" y="4" width="24" height="32" rx="2" fill="#fff" stroke="#5a6f96" stroke-width="2"/>'
           '<path d="M13 12 H27 M13 18 H27 M13 24 H27 M13 30 H21" stroke="#5a6f96" stroke-width="2"/>',
    "folder": '<path d="M3 10 H15 L19 14 H37 V33 H3 Z" fill="#ffd862" stroke="#b07a00" stroke-width="2"/>',
}


def _svg(name: str) -> bytes:
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 40 40">{ICONS[name]}</svg>').encode()


def pixmap(name: str, size: int) -> QPixmap:
    pm = QPixmap(size, size)
    pm.fill(Qt.transparent)
    painter = QPainter(pm)
    QSvgRenderer(QByteArray(_svg(name))).render(painter, QRectF(0, 0, size, size))
    painter.end()
    return pm


def icon(name: str) -> QIcon:
    ic = QIcon()
    for s in (16, 20, 24, 32, 48):
        ic.addPixmap(pixmap(name, s))
    return ic


# ---------- Images des cases à cocher, boutons radio et listes (écrites une fois sur disque) ----------

_THEME_DIR = APP_DIR / "theme"
_INDICATORS = {
    "check.svg": '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 13 13"><path d="M3 6.5 L5.5 9 L10 3.5" '
                 'stroke="#21a121" stroke-width="2.2" fill="none"/></svg>',
    "radio.svg": '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 13 13"><circle cx="6.5" cy="6.5" r="3" '
                 'fill="#21a121"/></svg>',
    "arrow.svg": '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 9 6"><path d="M1 1 L4.5 5 L8 1" '
                 'stroke="#4d6185" stroke-width="1.6" fill="none"/></svg>',
}


def _indicator_paths() -> dict[str, str]:
    paths = {}
    try:
        _THEME_DIR.mkdir(parents=True, exist_ok=True)
        for name, content in _INDICATORS.items():
            p = _THEME_DIR / name
            if not p.exists() or p.read_text(encoding="utf-8") != content:
                p.write_text(content, encoding="utf-8")
            paths[name] = p.as_posix()
    except OSError:
        pass
    return paths


# ---------- Feuille de style Luna ----------

_QSS = """
* { font-family: Tahoma, Verdana, "Segoe UI"; font-size: 8pt; color: #000; }
QMainWindow { background: transparent; }
QWidget#xpFrame { background: #ece9d8; border: 3px solid #0831d9; border-top: none;
  border-top-left-radius: 8px; border-top-right-radius: 8px; }
QWidget#xpTitle { border-top-left-radius: 8px; border-top-right-radius: 8px;
  background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #0997ff, stop:0.09 #0053ee, stop:0.18 #0050ee,
  stop:0.45 #0066ff, stop:0.88 #0055eb, stop:1 #0040c6); }
QLabel#xpTitleText { color: #fff; font-family: "Trebuchet MS", Tahoma; font-size: 10pt; font-weight: bold;
  background: transparent; }
QToolButton#capMin, QToolButton#capMax { color: #fff; font-weight: bold; border: 1px solid #fff; border-radius: 3px;
  background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #3c8cff, stop:1 #1c5de6); }
QToolButton#capMin:hover, QToolButton#capMax:hover { background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
  stop:0 #6aa8ff, stop:1 #3a78f0); }
QToolButton#capClose { color: #fff; font-weight: bold; border: 1px solid #fff; border-radius: 3px;
  background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #e8836a, stop:1 #c9361a); }
QToolButton#capClose:hover { background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #f4a28c, stop:1 #e0502f); }

QMenuBar { background: #ece9d8; border-bottom: 1px solid #c8c3ac; padding: 1px 4px; }
QMenuBar::item { background: transparent; padding: 3px 8px; }
QMenuBar::item:selected { background: #316ac5; color: #fff; }
QMenu { background: #fff; border: 1px solid #aca899; padding: 2px; }
QMenu::item { padding: 4px 24px 4px 20px; }
QMenu::item:selected { background: #316ac5; color: #fff; }
QMenu::separator { height: 1px; background: #c5c2b2; margin: 3px 6px; }

QWidget#xpToolbar { background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #fbfbf8, stop:1 #e3dfca);
  border-bottom: 1px solid #c8c3ac; }
QWidget#xpToolbar QToolButton { background: transparent; border: 1px solid transparent; border-radius: 3px;
  padding: 2px 6px; }
QWidget#xpToolbar QToolButton:hover { border: 1px solid #cec9b5; background: #f8f7f2; }
QWidget#xpToolbar QToolButton:pressed { background: #e3e0d0; }
QLabel#profileBox { background: #fff; border: 1px solid #7f9db9; padding: 3px 8px; }

QWidget#taskPane { background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #7ba2e7, stop:1 #6375d6); }
QLabel#paneHeader { color: #215dc6; font-weight: bold; padding: 6px 10px;
  border-top-left-radius: 5px; border-top-right-radius: 5px;
  background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0.3 #fff, stop:1 #c6d3f7); }
QWidget#paneBody { background: #d6dff7; }
QWidget#paneBody QLabel { color: #00136b; background: transparent; }
QPushButton#paneLink { text-align: left; background: transparent; border: none; border-radius: 2px;
  color: #215dc6; padding: 3px 4px; min-height: 0; }
QPushButton#paneLink:hover { color: #428eff; text-decoration: underline; }
QPushButton#paneLink:checked { background: #fff; color: #0b3fa8; font-weight: bold; }
QLabel#gamelabel[state="fg"] { color: #1d7a12; font-weight: bold; }
QLabel#gamelabel[state="bg"] { color: #9a6200; font-weight: bold; }
QLabel#gamelabel[state="off"] { color: #3c4a75; }

QWidget#content { background: #fff; }
QWidget#pageHeader { background: #fff; border-bottom: 2px solid #ff9c00; }
QLabel#pageTitle { font-family: "Trebuchet MS", Tahoma; font-size: 14pt; font-weight: bold; color: #003399; }
QLabel#pageSub { color: #555; }
QLabel#note { color: #555; }
QLabel#score { font-family: "Trebuchet MS", Tahoma; font-size: 22pt; font-weight: bold; color: #003399; }
QLabel#sectionTitle { font-family: "Trebuchet MS", Tahoma; font-size: 10pt; font-weight: bold; color: #003399; }

QWidget#statusBar { background: #ece9d8; border-top: 1px solid #c8c3ac; }
QWidget#statusBar QLabel { padding: 2px 8px; border-right: 1px solid #c8c3ac; }

QPushButton { background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #fff, stop:0.85 #ece9d8, stop:1 #d6d0bd);
  border: 1px solid #003c74; border-radius: 3px; padding: 4px 14px; min-height: 15px; }
QPushButton:hover { border: 1px solid #e5a01a; background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
  stop:0 #fffdf6, stop:0.85 #f4efdc, stop:1 #e3d9b8); }
QPushButton:pressed { background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #e3e0d0, stop:1 #f2f1ea); }
QPushButton:disabled { color: #a5a28f; border-color: #c9c7ba; background: #f4f3ee; }
QPushButton:default { border: 2px solid #3d6fd6; }
QPushButton#danger { color: #8a1b0b; }
QPushButton:checked { color: #fff; font-weight: bold; border-color: #1f6b14;
  background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #7fd36b, stop:1 #3c9b2b); }

QTabWidget#mainTabs::pane { border: none; background: #fff; }
QTabWidget::pane { border: 1px solid #919b9c; background: #fff; top: -1px; }
QTabBar::tab { background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #fff, stop:1 #ece9d8);
  border: 1px solid #919b9c; border-bottom: none; border-top-left-radius: 3px; border-top-right-radius: 3px;
  padding: 4px 10px; margin-right: 1px; }
QTabBar::tab:selected { background: #fff; border-top: 3px solid #ff9c00; font-weight: bold; }
QTabBar::tab:hover:!selected { border-top: 2px solid #ffc83c; }

QGroupBox { background: #f7f6f0; border: 1px solid #d0d0bf; border-radius: 4px; margin-top: 12px;
  padding: 14px 8px 8px 8px; }
QGroupBox::title { subcontrol-origin: margin; left: 10px; padding: 0 4px; color: #0046d5; }
QFrame#tweakrow { background: #fff; border: 1px solid #d0d0bf; border-radius: 4px; }

QLineEdit, QPlainTextEdit, QSpinBox, QDoubleSpinBox, QComboBox, QTableWidget {
  background: #fff; border: 1px solid #7f9db9; selection-background-color: #316ac5; selection-color: #fff; }
QComboBox { padding: 2px 4px; min-height: 16px; }
QComboBox::drop-down { width: 16px; border: 1px solid #b9c9ef; border-radius: 2px; margin: 1px;
  background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #e6eeff, stop:1 #b7cbf5); }
QComboBox::down-arrow { image: url(@arrow.svg@); width: 9px; height: 6px; }
QComboBox QAbstractItemView { background: #fff; border: 1px solid #7f9db9; selection-background-color: #316ac5; }
QHeaderView::section { background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #fff, stop:1 #ebeadb);
  border: none; border-right: 1px solid #d0d0bf; border-bottom: 2px solid #d6d2c2; padding: 4px; }
QTableWidget { gridline-color: #ece9d8; }

QCheckBox, QRadioButton { spacing: 6px; background: transparent; }
QCheckBox::indicator { width: 13px; height: 13px; border: 1px solid #1c5180;
  background: qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 #dcdcd7, stop:1 #fff); }
QCheckBox::indicator:hover { border: 1px solid #f8b636; }
QCheckBox::indicator:checked { image: url(@check.svg@); }
QRadioButton::indicator { width: 13px; height: 13px; border: 1px solid #1c5180; border-radius: 7px;
  background: qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 #dcdcd7, stop:1 #fff); }
QRadioButton::indicator:hover { border: 1px solid #f8b636; }
QRadioButton::indicator:checked { image: url(@radio.svg@); }

QSlider::groove:horizontal { height: 4px; background: #e2e0d3; border: 1px solid #9d9c99; border-radius: 2px; }
QSlider::handle:horizontal { width: 11px; margin: -7px 0; border: 1px solid #3c9b2b; border-radius: 3px;
  background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #fff, stop:1 #c9e8c0); }
QSlider::groove:vertical { width: 4px; background: #e2e0d3; border: 1px solid #9d9c99; border-radius: 2px; }
QSlider::handle:vertical { height: 11px; margin: 0 -7px; border: 1px solid #3c9b2b; border-radius: 3px;
  background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #fff, stop:1 #c9e8c0); }

QScrollArea { border: none; background: transparent; }
QScrollArea > QWidget#qt_scrollarea_viewport, QScrollArea > QWidget > QWidget { background: transparent; }
QTabWidget#mainTabs > QStackedWidget > QWidget { background: #fff; }
QScrollBar:vertical { background: #f3f1ec; width: 16px; margin: 0; }
QScrollBar::handle:vertical { min-height: 24px; border: 1px solid #a0b5e8; border-radius: 3px;
  background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #d7e3fd, stop:1 #b6cafa); }
QScrollBar:horizontal { background: #f3f1ec; height: 16px; margin: 0; }
QScrollBar::handle:horizontal { min-width: 24px; border: 1px solid #a0b5e8; border-radius: 3px;
  background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #d7e3fd, stop:1 #b6cafa); }
QScrollBar::add-line, QScrollBar::sub-line { width: 0; height: 0; }
QScrollBar::add-page, QScrollBar::sub-page { background: none; }

QToolTip { background: #ffffe1; border: 1px solid #000; color: #000; padding: 3px; }
QMessageBox { background: #ece9d8; }
"""


def stylesheet() -> str:
    qss = _QSS
    for name, path in _indicator_paths().items():
        qss = qss.replace(f"@{name}@", path)
    return qss


# ---------- Barre de titre et cadre ----------

class XPTitleBar(QWidget):
    """Barre de titre bleue Luna : déplacement (avec l'ancrage Windows), double-clic pour agrandir."""

    def __init__(self, window, title: str) -> None:
        super().__init__()
        self.win = window
        self.setObjectName("xpTitle")
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.setFixedHeight(30)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(8, 0, 6, 0)
        lay.setSpacing(7)
        ic = QLabel()
        ic.setPixmap(pixmap("app", 18))
        ic.setStyleSheet("background: transparent;")
        lay.addWidget(ic)
        self.text = QLabel(title)
        self.text.setObjectName("xpTitleText")
        shadow = QGraphicsDropShadowEffect(self.text)
        shadow.setOffset(1, 1)
        shadow.setBlurRadius(0)
        shadow.setColor(QColor("#0f1089"))
        self.text.setGraphicsEffect(shadow)
        lay.addWidget(self.text, 1)
        for name, glyph, tip, slot in (("capMin", "_", "Réduire", window.showMinimized),
                                       ("capMax", "□", "Agrandir", self.toggle_max),
                                       ("capClose", "✕", "Fermer", window.close)):
            b = QToolButton()
            b.setObjectName(name)
            b.setText(glyph)
            b.setToolTip(tip)
            b.setAccessibleName(tip)
            b.setFixedSize(21, 21)
            b.clicked.connect(slot)
            lay.addWidget(b)

    def toggle_max(self) -> None:
        self.win.showNormal() if self.win.isMaximized() else self.win.showMaximized()

    def mousePressEvent(self, e) -> None:  # noqa: N802
        if e.button() == Qt.LeftButton and self.win.windowHandle():
            self.win.windowHandle().startSystemMove()

    def mouseDoubleClickEvent(self, e) -> None:  # noqa: N802
        if e.button() == Qt.LeftButton:
            self.toggle_max()


class XPFrame(QWidget):
    """Cadre de fenêtre : bordure bleue de 3 px, redimensionnement par les bords (système)."""

    MARGIN = 6

    def __init__(self, window) -> None:
        super().__init__()
        self.win = window
        self.setObjectName("xpFrame")
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.setMouseTracking(True)

    def _edges(self, pos: QPoint):
        m, r = self.MARGIN, self.rect()
        edges = Qt.Edges()
        if pos.x() <= m:
            edges |= Qt.LeftEdge
        if pos.x() >= r.width() - m:
            edges |= Qt.RightEdge
        if pos.y() >= r.height() - m:
            edges |= Qt.BottomEdge
        return edges

    def mouseMoveEvent(self, e) -> None:  # noqa: N802
        edges = self._edges(e.position().toPoint())
        if edges == (Qt.LeftEdge | Qt.BottomEdge):
            self.setCursor(Qt.SizeBDiagCursor)
        elif edges == (Qt.RightEdge | Qt.BottomEdge):
            self.setCursor(Qt.SizeFDiagCursor)
        elif edges & (Qt.LeftEdge | Qt.RightEdge):
            self.setCursor(Qt.SizeHorCursor)
        elif edges & Qt.BottomEdge:
            self.setCursor(Qt.SizeVerCursor)
        else:
            self.unsetCursor()

    def mousePressEvent(self, e) -> None:  # noqa: N802
        edges = self._edges(e.position().toPoint())
        if e.button() == Qt.LeftButton and edges and self.win.windowHandle() and not self.win.isMaximized():
            self.win.windowHandle().startSystemResize(edges)


# ---------- Panneau des tâches (groupes bleus à gauche) ----------

def pane_group(title: str) -> tuple[QWidget, QVBoxLayout]:
    """Un groupe du panneau gauche : en-tête dégradé + corps bleu clair. Retourne (widget, layout du corps)."""
    box = QWidget()
    box.setStyleSheet("background: transparent;")
    v = QVBoxLayout(box)
    v.setContentsMargins(0, 0, 0, 0)
    v.setSpacing(0)
    head = QLabel(title)
    head.setObjectName("paneHeader")
    v.addWidget(head)
    body = QWidget()
    body.setObjectName("paneBody")
    body.setAttribute(Qt.WA_StyledBackground, True)
    bl = QVBoxLayout(body)
    bl.setContentsMargins(8, 6, 8, 8)
    bl.setSpacing(1)
    v.addWidget(body)
    return box, bl


def pane_link(text: str, icon_name: str | None = None, checkable: bool = False) -> QPushButton:
    b = QPushButton(text)
    b.setObjectName("paneLink")
    b.setCursor(Qt.PointingHandCursor)
    b.setCheckable(checkable)
    if icon_name:
        b.setIcon(icon(icon_name))
    return b
