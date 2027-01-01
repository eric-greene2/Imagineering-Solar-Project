"""Small shared widgets."""
from __future__ import annotations

from typing import Optional

from PySide6.QtCore import QPropertyAnimation, Qt, QTimer, Signal
from PySide6.QtWidgets import (QFrame, QGraphicsOpacityEffect, QHBoxLayout, QLabel, QMessageBox,
                               QPushButton, QToolButton, QVBoxLayout, QWidget)


def make_card(parent: Optional[QWidget] = None) -> QFrame:
    f = QFrame(parent)
    f.setObjectName("card")
    return f


def title_label(text: str) -> QLabel:
    lab = QLabel(text)
    lab.setObjectName("title")
    return lab


def subtle_label(text: str = "") -> QLabel:
    lab = QLabel(text)
    lab.setObjectName("subtle")
    lab.setWordWrap(True)
    return lab


def info_button(tooltip: str = "More information") -> QToolButton:
    b = QToolButton()
    b.setObjectName("info")
    b.setText("i")
    b.setToolTip(tooltip)
    b.setCursor(Qt.CursorShape.PointingHandCursor)
    return b


def show_info(parent: QWidget, title: str, text: str) -> None:
    box = QMessageBox(parent)
    box.setWindowTitle(title)
    box.setIcon(QMessageBox.Icon.Information)
    box.setText(text)
    box.setStandardButtons(QMessageBox.StandardButton.Ok)
    box.exec()


class Toast(QLabel):
    """A short confirmation pop-up that fades out by itself (bottom centre of its parent window)."""

    COLORS = {"success": "#2E9A5B", "info": "#3A7CA5", "warning": "#D98A00", "error": "#D9534F"}
    ICONS = {"success": "\u2714", "info": "\u2139", "warning": "\u26A0", "error": "\u2716"}

    def __init__(self, parent: QWidget):
        super().__init__(parent)
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setWordWrap(False)
        self.hide()
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self._effect = QGraphicsOpacityEffect(self)
        self.setGraphicsEffect(self._effect)
        self._anim = QPropertyAnimation(self._effect, b"opacity", self)
        self._anim.setDuration(500)
        self._anim.setStartValue(1.0)
        self._anim.setEndValue(0.0)
        self._anim.finished.connect(self.hide)
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self._anim.start)
        self.bottom_margin = 46

    def show_message(self, text: str, kind: str = "success", ms: int = 2600) -> None:
        color = self.COLORS.get(kind, self.COLORS["info"])
        self.setStyleSheet("QLabel { background: %s; color: #FFFFFF; font-weight: 600; font-size: 11pt; "
                           "border-radius: 16px; padding: 9px 20px; }" % color)
        self.setText("%s  %s" % (self.ICONS.get(kind, ""), text))
        self.adjustSize()
        self._anim.stop()
        self._effect.setOpacity(1.0)
        self.reposition()
        self.show()
        self.raise_()
        self._timer.start(ms)

    def reposition(self) -> None:
        p = self.parentWidget()
        if p is None:
            return
        self.move(max(0, (p.width() - self.width()) // 2), max(0, p.height() - self.height() - self.bottom_margin))


class Banner(QFrame):
    """A coloured message bar with up to three action buttons."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("banner")
        lay = QHBoxLayout(self)
        lay.setContentsMargins(14, 8, 14, 8)
        self.label = QLabel()
        self.label.setWordWrap(True)
        self.label.setStyleSheet("background: transparent; color: #FFFFFF; font-weight: 600;")
        lay.addWidget(self.label, 1)
        self.buttons = []
        for _ in range(3):
            b = QPushButton()
            b.setVisible(False)
            b.setStyleSheet("QPushButton { background: rgba(255,255,255,0.92); color: #202020; "
                            "border: none; border-radius: 8px; padding: 5px 12px; font-weight: 600; }"
                            "QPushButton:hover { background: #FFFFFF; }")
            lay.addWidget(b)
            self.buttons.append(b)
        self.setVisible(False)

    def show_message(self, text: str, color: str, actions=()) -> None:
        self.setStyleSheet("QFrame#banner { background: %s; }" % color)
        self.label.setText(text)
        for i, b in enumerate(self.buttons):
            if b.property("wired"):
                b.clicked.disconnect()
                b.setProperty("wired", False)
            if i < len(actions):
                b.setProperty("wired", True)
                label, fn = actions[i]
                b.setText(label)
                b.clicked.connect(lambda _=False, f=fn: f())
                b.setVisible(True)
            else:
                b.setVisible(False)
        self.setVisible(True)

    def clear(self) -> None:
        self.setVisible(False)
