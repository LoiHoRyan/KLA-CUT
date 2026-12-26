"""Thanh kéo đổi chiều cao một ô (vd. ô NỘI DUNG SRT): kéo lên/xuống, nhấp đúp để về mặc định."""
from __future__ import annotations

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPalette
from PySide6.QtWidgets import QWidget


class HeightGrip(QWidget):
    def __init__(self, target: QWidget, default: int = 200, min_h: int = 70, max_h: int = 1400, parent=None):
        super().__init__(parent)
        self.target, self.default, self.min_h, self.max_h = target, default, min_h, max_h
        self._y0 = 0
        self._h0 = default
        self.setObjectName("heightGrip")
        self.setFixedHeight(14)
        self.setCursor(Qt.SizeVerCursor)
        self.setToolTip("Kéo lên / xuống để đổi chiều cao ô nội dung · nhấp đúp để về mặc định")
        self.set_height(default)

    def set_height(self, h: int) -> int:
        h = max(self.min_h, min(self.max_h, int(h)))
        self.target.setFixedHeight(h)
        return h

    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton:
            self._y0 = int(e.globalPosition().y())
            self._h0 = self.target.height()
            e.accept()

    def mouseMoveEvent(self, e):
        if e.buttons() & Qt.LeftButton:
            self.set_height(self._h0 + int(e.globalPosition().y()) - self._y0)
            e.accept()

    def mouseDoubleClickEvent(self, e):
        self.set_height(self.default)
        e.accept()

    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        c = QColor(self.palette().color(QPalette.Mid))
        c.setAlpha(200)
        p.setPen(Qt.NoPen)
        p.setBrush(c)
        w, h = self.width(), self.height()
        p.drawRoundedRect(QRectF(w / 2 - 28, h / 2 - 3, 56, 2), 1, 1)
        p.drawRoundedRect(QRectF(w / 2 - 28, h / 2 + 1, 56, 2), 1, 1)
