"""The floating overlay: a small pill that sits over every app, and a panel that opens from it.

While a job runs the panel folds back into the pill, so it never covers what the agent clicks.
"""

import ctypes
import json
import os
import sys
from pathlib import Path

from PySide6.QtCore import QPoint, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFontMetrics, QGuiApplication, QPainter, QPainterPath
from PySide6.QtWidgets import (QFrame, QGraphicsDropShadowEffect, QHBoxLayout, QLabel, QLineEdit, QPushButton,
                               QScrollArea, QSizePolicy, QToolButton, QVBoxLayout, QWidget)

PLACE = Path.home() / ".windowseat" / "overlay.json"

INK = "#eef1f6"
MUTED = "#9aa3b2"
GLASS = QColor(22, 24, 31, 238)
EDGE = QColor(255, 255, 255, 28)
ACCENT = {"idle": "#8b95a7", "listening": "#4c9bff", "working": "#2fd18a", "paused": "#f2b134",
          "attention": "#ff7a59"}

# (label on the chip, what gets asked)
CHIPS = [("Summarize", "Summarize this"), ("Explain", "Explain this"), ("Draft a reply", "Draft a reply to this"),
         ("Find", "Find ")]

FONT = "Segoe UI Variable Text" if sys.platform == "win32" else "Sans Serif"

STYLE = f"""
QWidget {{ color: {INK}; font-family: '{FONT}'; font-size: 10pt; }}
QLineEdit {{ background: rgba(255,255,255,0.07); border: 1px solid rgba(255,255,255,0.12);
             border-radius: 12px; padding: 9px 12px; selection-background-color: #4c9bff; }}
QLineEdit:focus {{ border: 1px solid rgba(76,155,255,0.8); }}
QPushButton#chip {{ background: rgba(255,255,255,0.06); border: 1px solid rgba(255,255,255,0.10);
                    border-radius: 13px; padding: 5px 11px; color: {INK}; }}
QPushButton#chip:hover {{ background: rgba(255,255,255,0.13); }}
QToolButton {{ background: transparent; border: none; color: {MUTED}; font-size: 12pt; padding: 2px 6px; }}
QToolButton:hover {{ color: {INK}; }}
QPushButton#meter {{ background: transparent; border: none; color: {MUTED}; font-size: 8.5pt; text-align: left; }}
QLabel#context {{ color: {MUTED}; font-size: 8.5pt; }}
QLabel#you {{ background: rgba(76,155,255,0.16); border-radius: 12px; padding: 8px 11px; }}
QLabel#them {{ background: rgba(255,255,255,0.06); border-radius: 12px; padding: 8px 11px; }}
QLabel#step {{ color: {MUTED}; font-size: 8.5pt; padding: 0 4px; }}
QScrollArea, QScrollArea > QWidget > QWidget {{ background: transparent; border: none; }}
QScrollBar:vertical {{ width: 6px; background: transparent; }}
QScrollBar::handle:vertical {{ background: rgba(255,255,255,0.18); border-radius: 3px; }}
QScrollBar::add-line, QScrollBar::sub-line {{ height: 0; }}
"""


# --- what the user is looking at ---------------------------------------------------------------

def foreground_title() -> str:
    """Title of the window in front, unless it is one of ours. Windows only; '' elsewhere."""
    if sys.platform != "win32":
        return ""
    user32 = ctypes.windll.user32
    hwnd = user32.GetForegroundWindow()
    if not hwnd:
        return ""
    pid = ctypes.c_ulong()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    if pid.value == os.getpid():
        return ""
    length = user32.GetWindowTextLengthW(hwnd)
    buf = ctypes.create_unicode_buffer(length + 1)
    user32.GetWindowTextW(hwnd, buf, length + 1)
    title = buf.value.strip()
    return "" if title in ("", "Program Manager", "Task Switching", "Search") else title


def with_context(text: str, title: str) -> str:
    """Tell the agent which window "this" means."""
    if not title:
        return text
    return (f"{text}\n\n(When asking, the user was looking at the window \"{title}\". "
            "\"This\" or \"here\" means that window; switch to it first if needed.)")


def _load_place() -> dict:
    try:
        return json.loads(PLACE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _save_place(pos: QPoint) -> None:
    try:
        PLACE.parent.mkdir(parents=True, exist_ok=True)
        PLACE.write_text(json.dumps({"x": pos.x(), "y": pos.y()}), encoding="utf-8")
    except OSError:
        pass


def _glass(widget: QWidget, radius: float, accent: str | None = None):
    p = QPainter(widget)
    p.setRenderHint(QPainter.Antialiasing)
    r = QRectF(widget.rect()).adjusted(8.5, 8.5, -8.5, -8.5)  # room for the shadow
    path = QPainterPath()
    path.addRoundedRect(r, radius, radius)
    p.fillPath(path, GLASS)
    p.setPen(QColor(accent) if accent else EDGE)
    p.drawPath(path)
    p.end()


def _shadow(widget: QWidget):
    fx = QGraphicsDropShadowEffect(widget)
    fx.setBlurRadius(24)
    fx.setOffset(0, 4)
    fx.setColor(QColor(0, 0, 0, 140))
    widget.setGraphicsEffect(fx)


# --- the pill ------------------------------------------------------------------------------------

class Pill(QWidget):
    """Always on top, never takes focus. Click to open; drag to move; Stop while working."""
    clicked = Signal()
    stop_pressed = Signal()

    WIDTH, HEIGHT = 260, 60

    def __init__(self):
        super().__init__(None, Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint |
                         Qt.WindowDoesNotAcceptFocus)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setStyleSheet(STYLE)
        self.setFixedSize(self.WIDTH, self.HEIGHT)
        self.state = "idle"
        self._press = None
        self._moved = False
        self.dot = QLabel()
        self.dot.setFixedSize(10, 10)
        self.text = QLabel("Ask Windowseat")
        self.text.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.stop = QToolButton(text="■")
        self.stop.setToolTip("Stop (or press Esc twice)")
        self.stop.clicked.connect(self.stop_pressed)
        self.stop.hide()
        row = QHBoxLayout(self)
        row.setContentsMargins(24, 8, 16, 8)
        row.setSpacing(10)
        row.addWidget(self.dot)
        row.addWidget(self.text, 1)
        row.addWidget(self.stop)
        self.set_state("idle")
        _shadow(self)

    def place(self):
        saved = _load_place()
        screen = QGuiApplication.primaryScreen().availableGeometry()
        pos = QPoint(saved.get("x", screen.right() - self.WIDTH - 16), saved.get("y", screen.center().y()))
        if not any(s.availableGeometry().contains(pos) for s in QGuiApplication.screens()):
            pos = QPoint(screen.right() - self.WIDTH - 16, screen.center().y())
        self.move(pos)

    def set_state(self, state: str, text: str | None = None):
        self.state = state
        colour = ACCENT.get(state, ACCENT["idle"])
        self.dot.setStyleSheet(f"background:{colour};border-radius:5px;")
        self.stop.setVisible(state in ("working", "paused"))
        default = {"idle": "Ask Windowseat", "listening": "Listening…", "working": "Working…",
                   "paused": "Paused: you took over", "attention": "Needs you"}.get(state, "")
        self.set_text(text or default)
        self.update()

    def set_text(self, text: str):
        line = " ".join(text.split())
        metrics = QFontMetrics(self.text.font())
        self.text.setText(metrics.elidedText(line, Qt.ElideRight, self.WIDTH - 90))
        self.setToolTip(text)

    def paintEvent(self, event):
        _glass(self, (self.HEIGHT - 17) / 2, ACCENT[self.state] if self.state != "idle" else None)

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self._press = event.globalPosition().toPoint() - self.pos()
            self._moved = False

    def mouseMoveEvent(self, event):
        if self._press is not None:
            target = event.globalPosition().toPoint() - self._press
            if (target - self.pos()).manhattanLength() > 3:
                self._moved = True
                self.move(target)

    def mouseReleaseEvent(self, event):
        if self._press is not None and event.button() == Qt.LeftButton:
            if self._moved:
                _save_place(self.pos())
            else:
                self.clicked.emit()
        self._press = None


# --- the panel -----------------------------------------------------------------------------------

class Panel(QWidget):
    """Opens from the pill: what you're looking at, a box to ask, quick actions, results."""
    submitted = Signal(str, str)        # text, window title it is about
    settings_pressed = Signal()
    meter_clicked = Signal()

    WIDTH, MAX_HEIGHT = 460, 560

    def __init__(self, hotkey: str = "ctrl+alt+space"):
        super().__init__(None, Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setStyleSheet(STYLE)
        self.setFixedWidth(self.WIDTH)
        self.title = ""
        self.busy = False

        self.context = QLabel()
        self.context.setObjectName("context")
        gear = QToolButton(text="⚙")
        gear.setToolTip("Settings, history, usage, routines")
        gear.clicked.connect(self.settings_pressed)
        close = QToolButton(text="✕")
        close.setToolTip("Close (Esc)")
        close.clicked.connect(self.hide)
        head = QHBoxLayout()
        head.addWidget(self.context, 1)
        head.addWidget(gear)
        head.addWidget(close)

        self.feed = QVBoxLayout()
        self.feed.setSpacing(6)
        self.feed.addStretch(1)
        holder = QWidget()
        holder.setLayout(self.feed)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setWidget(holder)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.scroll.setFrameShape(QFrame.NoFrame)
        self.scroll.hide()

        chips = QHBoxLayout()
        chips.setSpacing(6)
        for label, ask in CHIPS:
            chip = QPushButton(label)
            chip.setObjectName("chip")
            chip.setCursor(Qt.PointingHandCursor)
            chip.clicked.connect(lambda _=False, t=ask: self._chip(t))
            chips.addWidget(chip)
        chips.addStretch(1)
        self.chips = chips

        self.box = QLineEdit()
        self.box.setPlaceholderText(f"Ask anything, or hold {hotkey} and talk")
        self.box.returnPressed.connect(lambda: self._send(self.box.text()))

        self.meter = QPushButton("")
        self.meter.setObjectName("meter")
        self.meter.setCursor(Qt.PointingHandCursor)
        self.meter.clicked.connect(self.meter_clicked)
        self.meter.hide()

        layout = QVBoxLayout(self)
        layout.setContentsMargins(22, 18, 22, 16)
        layout.setSpacing(10)
        layout.addLayout(head)
        layout.addWidget(self.scroll, 1)
        layout.addLayout(chips)
        layout.addWidget(self.box)
        layout.addWidget(self.meter)
        _shadow(self)
        self._fit()

    # content

    def _send(self, text: str):
        text = text.strip()
        if text and not self.busy:
            self.box.clear()
            self.submitted.emit(text, self.title)

    def _chip(self, ask: str):
        if ask.endswith(" "):  # needs the user to finish the sentence
            self.box.setText(ask)
            self.box.setFocus()
        else:
            self._send(ask)

    def add(self, who: str, text: str):
        """who: 'you', 'them' or 'step'."""
        label = QLabel(text)
        label.setObjectName(who)
        label.setWordWrap(True)
        label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        if who == "you":
            row = QHBoxLayout()
            row.addStretch(1)
            row.addWidget(label, 0)
            label.setMaximumWidth(self.WIDTH - 110)
            self.feed.insertLayout(self.feed.count(), row)
        else:
            self.feed.insertWidget(self.feed.count(), label)
        while self.feed.count() > 61:  # stretch + last 60 entries
            item = self.feed.takeAt(1)
            for w in ([item.widget()] if item.widget() else
                      [item.layout().itemAt(i).widget() for i in range(item.layout().count())]):
                if w:
                    w.deleteLater()
        self.scroll.show()
        self._fit()
        QTimer.singleShot(0, lambda: self.scroll.verticalScrollBar().setValue(
            self.scroll.verticalScrollBar().maximum()))

    def set_meter(self, text: str, level: str = "ok"):
        colour = {"ok": MUTED, "warn": "#f2b134", "stop": "#ff6b6b"}[level]
        self.meter.setStyleSheet(f"color:{colour};")
        self.meter.setText(text)
        if not self.meter.isVisible() and text:
            self.meter.show()
            self._fit()

    def set_title(self, title: str):
        self.title = title
        shown = QFontMetrics(self.context.font()).elidedText(title, Qt.ElideMiddle, self.WIDTH - 170)
        self.context.setText(f"Looking at · {shown}" if title else "Windowseat")
        self.context.setToolTip(title)

    def _fit(self):
        if self.scroll.isVisible():
            self.setFixedHeight(self.MAX_HEIGHT)
        else:
            self.setFixedHeight(self.sizeHint().height())

    # showing

    def open_near(self, pill: QWidget, title: str):
        self.set_title(title)
        self._fit()
        screen = (pill.screen() or QGuiApplication.primaryScreen()).availableGeometry()
        x = pill.x() + pill.width() - self.width()
        x = max(screen.left() + 8, min(x, screen.right() - self.width() - 8))
        above = pill.y() - self.height() + 8
        y = above if above >= screen.top() + 8 else pill.y() + pill.height() - 8
        y = min(y, screen.bottom() - self.height() - 8)
        self.move(x, y)
        self.show()
        self.raise_()
        self.activateWindow()
        self.box.setFocus()

    def paintEvent(self, event):
        _glass(self, 20)

    def keyPressEvent(self, event):
        if event.key() == Qt.Key_Escape:
            self.hide()
        else:
            super().keyPressEvent(event)

    def changeEvent(self, event):
        # Click elsewhere: fold away, like a menu. Not while a job runs (cards come and go).
        if event.type() == event.Type.ActivationChange and not self.isActiveWindow() and not self.busy:
            QTimer.singleShot(150, lambda: (not self.isActiveWindow() and not QGuiApplication.modalWindow()
                                            and self.hide()))
        super().changeEvent(event)
