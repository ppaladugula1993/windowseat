"""Small windows: floating bar, action marker, approval cards, tray icons."""

import time

from PySide6.QtCore import QPoint, QPointF, QRect, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QGuiApplication, QIcon, QPainter, QPen, QPixmap
from PySide6.QtWidgets import (QDialog, QHBoxLayout, QLabel, QLineEdit, QPlainTextEdit, QPushButton, QVBoxLayout,
                               QWidget)

from ..safety import Card

STATE_COLOURS = {"idle": "#7a8794", "listening": "#2f7de1", "working": "#1aa06d", "paused": "#e0a31a"}


def state_icon(state: str) -> QIcon:
    pix = QPixmap(64, 64)
    pix.fill(Qt.transparent)
    p = QPainter(pix)
    p.setRenderHint(QPainter.Antialiasing)
    p.setBrush(QColor(STATE_COLOURS.get(state, "#7a8794")))
    p.setPen(Qt.NoPen)
    p.drawEllipse(6, 6, 52, 52)
    p.setBrush(QColor("white"))
    p.drawRoundedRect(18, 22, 28, 18, 6, 6)  # a small window
    p.end()
    return QIcon(pix)


def to_logical(x: int, y: int) -> QPoint:
    """Windows-MCP gives physical pixels. Map them to Qt's logical pixels on the right monitor."""
    for screen in QGuiApplication.screens():
        g, dpr = screen.geometry(), screen.devicePixelRatio()
        native = QRect(g.topLeft(), g.size() * dpr)
        if native.contains(x, y):
            return QPoint(g.x() + round((x - g.x()) / dpr), g.y() + round((y - g.y()) / dpr))
    return QPoint(x, y)


class FloatingBar(QWidget):
    """Opens with the hotkey: what it heard, the live token meter, a text box and Stop."""
    submitted = Signal(str)
    stop_pressed = Signal()
    meter_clicked = Signal()

    def __init__(self):
        super().__init__(None, Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint)
        self.setAttribute(Qt.WA_ShowWithoutActivating, False)
        self.setObjectName("bar")
        self.setStyleSheet("#bar{background:palette(window);border:1px solid palette(mid);border-radius:12px}")
        self.heard = QLabel("Hold the hotkey and talk, or type below.")
        self.heard.setWordWrap(True)
        self.meter = QPushButton("0 in · 0 out")
        self.meter.setFlat(True)
        self.meter.setToolTip("Click for the breakdown")
        self.meter.clicked.connect(self.meter_clicked)
        self.box = QLineEdit()
        self.box.setPlaceholderText("What do you need?")
        self.box.returnPressed.connect(self._submit)
        self.stop = QPushButton("Stop")
        self.stop.setToolTip("Pull the cord (Esc twice)")
        self.stop.clicked.connect(self.stop_pressed)
        top = QHBoxLayout()
        top.addWidget(self.heard, 1)
        top.addWidget(self.meter)
        row = QHBoxLayout()
        row.addWidget(self.box, 1)
        row.addWidget(self.stop)
        layout = QVBoxLayout(self)
        layout.addLayout(top)
        layout.addLayout(row)
        self.resize(620, 96)

    def _submit(self):
        text = self.box.text().strip()
        if text:
            self.box.clear()
            self.submitted.emit(text)

    def place(self):
        screen = QGuiApplication.primaryScreen().availableGeometry()
        self.move(screen.center().x() - self.width() // 2, screen.bottom() - self.height() - 40)

    def popup(self):
        self.place()
        self.show()
        self.raise_()
        self.activateWindow()
        self.box.setFocus()

    def set_meter(self, text: str, level: str = "ok"):
        colour = {"ok": "", "warn": "color:#c77700;", "stop": "color:#c0392b;"}[level]
        self.meter.setStyleSheet(colour)
        self.meter.setText(text)


class Marker(QWidget):
    """Highlights the spot it is about to click, so you can follow along and stop it."""

    def __init__(self):
        super().__init__(None, Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint |
                         Qt.WindowTransparentForInput)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.resize(72, 72)
        self._hide = QTimer(self, singleShot=True, timeout=self.hide)

    def point(self, x: int, y: int, ms: int = 1400):
        centre = to_logical(x, y)
        self.move(centre.x() - 36, centre.y() - 36)
        self.show()
        self.raise_()
        self._hide.start(ms)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(QPen(QColor(255, 140, 0, 230), 4))
        p.drawEllipse(QPointF(36, 36), 26, 26)
        p.setPen(QPen(QColor(255, 140, 0, 160), 2))
        p.drawEllipse(QPointF(36, 36), 6, 6)


class CardDialog(QDialog):
    """Yes/No card. Plain words. Only the user's own mouse or keyboard can answer it."""

    def __init__(self, card: Card, real_input=None):
        super().__init__(None, Qt.Dialog | Qt.WindowStaysOnTopHint)
        self.card, self.real_input = card, real_input
        self.setWindowTitle("Windowseat: " + ("Admin approval" if card.kind == "admin" else "Approval"))
        self.setMinimumWidth(560)
        title = QLabel(card.title)
        font = title.font()
        font.setPointSize(font.pointSize() + 3)
        font.setBold(True)
        title.setFont(font)
        title.setWordWrap(True)
        layout = QVBoxLayout(self)
        layout.addWidget(title)
        if card.body:
            body = QLabel(card.body)
            body.setWordWrap(True)
            body.setTextInteractionFlags(Qt.TextSelectableByMouse)
            if card.kind == "admin":
                body.setFont(QFont("Consolas"))
            layout.addWidget(body)
        if card.code:
            code = QPlainTextEdit(card.code)
            code.setReadOnly(True)
            code.setFont(QFont("Consolas"))
            code.setMinimumHeight(220)
            layout.addWidget(code)
        if card.warning:
            warning = QLabel("⚠ " + card.warning)
            warning.setWordWrap(True)
            warning.setStyleSheet("color:#c77700")
            layout.addWidget(warning)
        self.note = QLabel("")
        self.note.setStyleSheet("color:#c0392b")
        layout.addWidget(self.note)
        row = QHBoxLayout()
        row.addStretch(1)
        self.no = QPushButton(card.buttons[1])
        self.yes = QPushButton(card.buttons[0])
        self.no.setDefault(True)  # Enter never approves by accident
        self.no.setAutoDefault(True)
        self.yes.setAutoDefault(False)
        self.no.clicked.connect(self.reject)
        self.yes.clicked.connect(self._yes)
        row.addWidget(self.no)
        row.addWidget(self.yes)
        layout.addLayout(row)
        self.left = card.expires
        if card.expires:
            self.timer = QTimer(self, interval=1000, timeout=self._tick)
            self.timer.start()
            self._tick(first=True)

    def _tick(self, first=False):
        if not first:
            self.left -= 1
        if self.left <= 0:
            self.reject()  # no answer means no
        else:
            self.note.setText(f"Cancels itself in {int(self.left)} s if not answered.")

    def _yes(self):
        if self.real_input and not self.real_input():
            self.note.setText("Use your own mouse or keyboard to approve.")
            return
        self.accept()

    @staticmethod
    def ask(card: Card, real_input=None) -> bool:
        dialog = CardDialog(card, real_input)
        dialog.raise_()
        dialog.activateWindow()
        return dialog.exec() == QDialog.Accepted


class Prompt(QDialog):
    """A question from the agent, or 'your turn' for a password or code."""

    def __init__(self, text: str, answer: bool = True, ok: str = "Send", cancel: str = "Stop"):
        super().__init__(None, Qt.Dialog | Qt.WindowStaysOnTopHint)
        self.setWindowTitle("Windowseat")
        self.setMinimumWidth(460)
        layout = QVBoxLayout(self)
        label = QLabel(text)
        label.setWordWrap(True)
        layout.addWidget(label)
        self.box = QLineEdit() if answer else None
        if self.box:
            layout.addWidget(self.box)
        row = QHBoxLayout()
        row.addStretch(1)
        stop, go = QPushButton(cancel), QPushButton(ok)
        stop.clicked.connect(self.reject)
        go.clicked.connect(self.accept)
        row.addWidget(stop)
        row.addWidget(go)
        layout.addLayout(row)

    @staticmethod
    def question(text: str) -> str | None:
        d = Prompt(text)
        return d.box.text().strip() or None if d.exec() == QDialog.Accepted else None

    @staticmethod
    def your_turn(text: str, ok="Done, continue") -> bool:
        return Prompt(text, answer=False, ok=ok).exec() == QDialog.Accepted


def stamp() -> str:
    return time.strftime("%H:%M")
