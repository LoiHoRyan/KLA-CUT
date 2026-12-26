"""Chống MẤT HÌNH khi khung video đổi chỗ (27/11/2026, gặp trên máy phụ qua Remote Desktop):
khung Chương trình / Nguồn đã có video mà bị tách ra cửa sổ riêng, gắn lại, gộp tab… -> bộ phát vẫn chạy nhưng
khung đen. Theo dõi chính khung video: đổi cha, hoặc hiện lại sau khi bị ẩn -> gắn lại đầu ra hình (trễ một chút
để cửa sổ mới vẽ xong). Chỉ gắn lại khi đã có media (tránh đụng bộ phát rỗng)."""
from __future__ import annotations

from PySide6.QtCore import QEvent, QObject, QTimer


class VideoRebinder(QObject):
    DELAY_MS = 150

    def __init__(self, video, callback, has_media=lambda: True):
        super().__init__(video)
        self._cb = callback
        self._has_media = has_media
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(self.DELAY_MS)
        self._timer.timeout.connect(self._fire)
        self.count = 0                                   # số lần đã gắn lại (cho kiểm thử)
        video.installEventFilter(self)

    def eventFilter(self, obj, ev):
        if ev.type() in (QEvent.Type.ParentChange, QEvent.Type.Show):
            self._timer.start()
        return False

    def _fire(self):
        try:
            ok = bool(self._has_media())
        except RuntimeError:                             # widget/bộ phát đã bị hủy
            return
        if ok:
            self.count += 1
            self._cb()
