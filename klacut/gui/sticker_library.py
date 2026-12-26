"""Thư viện STICKER: 50 sticker, lọc theo nhóm (Cảm xúc / Hoạt hình / Meme / Đồ vật / Chữ – Biểu tượng), tìm kiếm.
Nhấp = chọn rồi nhấp / kéo vùng trên khung Chương trình để đặt (Esc hủy) • kéo thả vào khung / timeline •
nhấp đúp = thêm giữa khung tại đầu phát. Sticker đặt xong kéo / co giãn / xoay trực tiếp trên khung."""
from __future__ import annotations

from PySide6.QtCore import QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QIcon, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import (QButtonGroup, QLabel, QLineEdit, QListWidget, QListWidgetItem, QPushButton, QVBoxLayout,
                               QWidget)

from .. import stickers as SK
from . import theme as T
from .library import _LibList
from .text3d_library import QSS

CAT = "stk"
TILE = 96
DPR = 2


def tile_icon(sid: str) -> QIcon:
    W = TILE * DPR
    pm = QPixmap(W, W)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
    path = QPainterPath()
    path.addRoundedRect(QRectF(1, 1, W - 2, W - 2), 12 * DPR, 12 * DPR)
    p.fillPath(path, QColor(22, 28, 40))
    p.setPen(QPen(QColor(48, 58, 76), 1))
    p.drawPath(path)
    src = QPixmap(str(SK.path(sid)))
    if not src.isNull():
        m = W - 16 * DPR
        s = src.scaled(m, m, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
        p.drawPixmap((W - s.width()) // 2, (W - s.height()) // 2, s)
    p.end()
    pm.setDevicePixelRatio(DPR)
    return QIcon(pm)


class StickerLibrary(QWidget):
    activated = Signal(str, str)
    clicked = Signal(str, str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setStyleSheet(QSS.format(**T.C))
        v = QVBoxLayout(self)
        v.setContentsMargins(8, 8, 8, 6)
        v.setSpacing(6)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Tìm sticker (ví dụ: cười, wow, mèo, sale…)")
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self._filter)
        v.addWidget(self.search)
        from .subtitle_panel.flow import FlowLayout
        chips = QWidget()
        fl = FlowLayout(chips, 0, 5, 5)
        self._grp = QButtonGroup(self)
        self.chips: dict[str, QPushButton] = {}
        for g in ["Tất cả"] + SK.GROUPS:
            n = len(SK.IDS) if g == "Tất cả" else len(SK.search("", g))
            b = QPushButton(f"{g} ({n})")
            b.setObjectName("t3dChip")
            b.setCheckable(True)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.clicked.connect(self._filter)
            self._grp.addButton(b)
            fl.addWidget(b)
            self.chips[g] = b
        self.chips["Tất cả"].setChecked(True)
        v.addWidget(chips)
        self.list = _LibList(CAT)
        self.list.setObjectName("t3dList")
        self.list.setViewMode(QListWidget.ViewMode.IconMode)
        self.list.setIconSize(QSize(TILE, TILE))
        self.list.setGridSize(QSize(TILE + 16, TILE + 34))
        self.list.setResizeMode(QListWidget.ResizeMode.Adjust)
        self.list.setMovement(QListWidget.Movement.Static)
        self.list.setUniformItemSizes(True)
        self.list.setWordWrap(True)
        self.list.setVerticalScrollMode(QListWidget.ScrollMode.ScrollPerPixel)
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.list.itemClicked.connect(lambda it: self.clicked.emit(CAT, it.data(Qt.ItemDataRole.UserRole)))
        self.list.itemDoubleClicked.connect(lambda it: self.activated.emit(CAT, it.data(Qt.ItemDataRole.UserRole)))
        v.addWidget(self.list, 1)
        hint = QLabel("Nhấp sticker rồi nhấp / kéo vùng trên khung Chương trình • kéo thả vào khung hoặc timeline • "
                      "nhấp đúp: thêm giữa khung • đặt xong kéo góc để co giãn, tay tròn để xoay")
        hint.setObjectName("hint")
        hint.setWordWrap(True)
        v.addWidget(hint)
        self._items: dict[str, QListWidgetItem] = {}
        for sid in SK.IDS:
            it = QListWidgetItem(tile_icon(sid), f"{sid[1:]}. {SK.name(sid)}")
            it.setData(Qt.ItemDataRole.UserRole, sid)
            it.setToolTip(f"{SK.name(sid)} · {SK.group(sid)}")
            it.setTextAlignment(Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop)
            self.list.addItem(it)
            self._items[sid] = it

    def _filter(self, *_a) -> None:
        grp = next((g for g, b in self.chips.items() if b.isChecked()), "Tất cả")
        ok = set(SK.search(self.search.text(), None if grp == "Tất cả" else grp))
        for sid, it in self._items.items():
            it.setHidden(sid not in ok)

    def visible_keys(self) -> list[str]:
        return [k for k, it in self._items.items() if not it.isHidden()]
