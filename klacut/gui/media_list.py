"""Lưới thư viện media có thể KÉO ra timeline (1 hoặc nhiều media đang chọn).
Dữ liệu kéo = danh sách id media dạng JSON theo MIME riêng của KLACUT, nên thả lại vào khung Media không nhập trùng.
File từ Explorer vẫn được khung Media (MediaDrop) nhận như cũ."""
from __future__ import annotations

import json

from PySide6.QtCore import QMimeData, Qt
from PySide6.QtGui import QDrag
from PySide6.QtWidgets import QAbstractItemView, QListWidget

from .timeline_widget import MEDIA_MIME


def media_mime(ids: list[str]) -> QMimeData:
    md = QMimeData()
    md.setData(MEDIA_MIME, json.dumps(list(ids)).encode("utf-8"))
    return md


class MediaList(QListWidget):
    def __init__(self):
        super().__init__()
        self.setDragEnabled(True)
        self.setDragDropMode(QAbstractItemView.DragDropMode.DragOnly)
        self.setAcceptDrops(False)           # file Explorer -> đi lên khung Media cha như trước

    def setMovement(self, movement):
        # QListView.setMovement(Static) tự TẮT kéo (setDragEnabled(False)) -> kéo media ra timeline không được.
        # Bật lại ngay sau đó (lỗi gặp 20/11/2026).
        base = getattr(super(), "setMovement", None)          # Qt giả lập trong kiểm thử có thể thiếu hàm này
        if base is not None:
            base(movement)
        self.setDragEnabled(True)
        self.setDragDropMode(QAbstractItemView.DragDropMode.DragOnly)

    def selected_ids(self) -> list[str]:
        # giữ thứ tự hiển thị trong lưới (không phải thứ tự bấm chọn) -> đặt lên timeline đúng thứ tự người dùng thấy
        items = sorted(self.selectedItems(), key=lambda it: self.row(it))
        return [it.data(Qt.ItemDataRole.UserRole) for it in items if not it.isHidden()]

    def startDrag(self, actions):
        ids = self.selected_ids()
        if not ids:
            return
        drag = QDrag(self)
        drag.setMimeData(media_mime(ids))
        it = self.currentItem()
        if it is not None and not it.icon().isNull():
            drag.setPixmap(it.icon().pixmap(96, 54))
        drag.exec(Qt.DropAction.CopyAction)
