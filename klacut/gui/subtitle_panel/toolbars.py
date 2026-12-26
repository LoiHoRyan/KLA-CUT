"""SubtitleToolbar (hàng công cụ trên danh sách) và SubtitleLayerToolbar (thanh gán Tầng 1 / Tầng 2)."""
from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (QButtonGroup, QFrame, QHBoxLayout, QLabel, QLineEdit, QPushButton, QSizePolicy,
                               QWidget)

from ..icons import icon
from .flow import FlowLayout


def _btn(text: str, tip: str = "", icon_name: str | None = None, obj: str | None = None) -> QPushButton:
    b = QPushButton(text)
    if icon_name:
        b.setIcon(icon(icon_name))
    if tip:
        b.setToolTip(tip)
    if obj:
        b.setObjectName(obj)
    b.setCursor(Qt.CursorShape.PointingHandCursor)
    return b


class SubtitleToolbar(QWidget):
    viewModeChanged = Signal(str)            # "list" | "srt"
    searchChanged = Signal(str)
    undoClicked = Signal()
    redoClicked = Signal()
    splitClicked = Signal()
    mergeClicked = Signal()
    replaceClicked = Signal()
    spellClicked = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("subtitleToolbar")
        lay = FlowLayout(self, 0, 6, 6)
        title = QLabel("Chỉnh sửa phụ đề")
        title.setObjectName("panelTitle")
        title.setStyleSheet("font-size:11pt; font-weight:700;")
        lay.addWidget(title)
        self.b_list = QPushButton("Danh sách")
        self.b_srt = QPushButton("Dạng SRT")
        grp = QButtonGroup(self)
        grp.setExclusive(True)
        for b, key in ((self.b_list, "list"), (self.b_srt, "srt")):
            b.setCheckable(True)
            b.setObjectName("segBtn")
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            grp.addButton(b)
            b.clicked.connect(lambda _=False, k=key: self.viewModeChanged.emit(k))
            lay.addWidget(b)
        self.b_list.setChecked(True)
        self.b_list.setToolTip("Bảng từng dòng phụ đề: bấm chọn, nhấn đúp để sửa chữ / giờ")
        self.b_srt.setToolTip("Sửa văn bản SRT thô (có thể gõ * và / như trước)")
        self.search = QLineEdit()
        self.search.setObjectName("subSearch")
        self.search.setPlaceholderText("Tìm trong phụ đề…")
        self.search.setClearButtonEnabled(True)
        self.search.addAction(icon("search"), QLineEdit.ActionPosition.LeadingPosition)
        self.search.setFixedWidth(170)
        self.search.textChanged.connect(self.searchChanged)
        lay.addWidget(self.search)
        self.b_undo = _btn("", "Hoàn tác (Ctrl+Z)", "undo")
        self.b_redo = _btn("", "Làm lại (Ctrl+Y)", "redo")
        self.b_split = _btn("Tách câu", "Tách dòng đang chọn thành 2 tại vị trí con trỏ (đặt con trỏ trong ô nội dung)", "cut")
        self.b_merge = _btn("Gộp câu", "Gộp dòng đang chọn với dòng kế tiếp", "plus")
        self.b_replace = _btn("Tìm & thay thế", "Tìm một chữ và thay bằng chữ khác trong toàn bộ phụ đề", "search")
        self.b_spell = _btn("Sửa chính tả AI", "AI soát lỗi chính tả, không đổi giờ, không đổi số từ", "sparkle", "aiBtn")
        self.b_undo.clicked.connect(self.undoClicked)
        self.b_redo.clicked.connect(self.redoClicked)
        self.b_split.clicked.connect(self.splitClicked)
        self.b_merge.clicked.connect(self.mergeClicked)
        self.b_replace.clicked.connect(self.replaceClicked)
        self.b_spell.clicked.connect(self.spellClicked)
        for b in (self.b_undo, self.b_redo, self.b_split, self.b_merge, self.b_replace, self.b_spell):
            lay.addWidget(b)

    def view_mode(self) -> str:
        return "srt" if self.b_srt.isChecked() else "list"

    def set_view_mode(self, mode: str) -> None:
        (self.b_srt if mode == "srt" else self.b_list).setChecked(True)
        self.viewModeChanged.emit("srt" if mode == "srt" else "list")

    def set_list_actions_enabled(self, on: bool) -> None:
        for b in (self.b_split, self.b_merge, self.b_replace, self.search):
            b.setEnabled(on)


class SubtitleLayerToolbar(QFrame):
    tier1Clicked = Signal()
    tier2Clicked = Signal()
    autoClicked = Signal()
    previewClicked = Signal()
    applyAllClicked = Signal()
    aiCardsClicked = Signal()
    keywordsClicked = Signal()
    rowsClicked = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("layerBar")
        lay = FlowLayout(self, 10, 8, 8)
        lab = QLabel("Chọn nội dung và đặt tầng hiển thị:")
        lab.setObjectName("headDim")
        lay.addWidget(lab)
        self.b_t1 = _btn("T1  Chữ nhỏ (nội dung)", "Bôi đen cụm từ (hoặc chọn dòng) rồi bấm: cụm đó thành chữ nhỏ Tầng 1", None, "tier1Btn")
        self.b_t2 = _btn("T2  Chữ lớn (nhấn mạnh)", "Bôi đen cụm từ (hoặc chọn dòng) rồi bấm: cụm đó thành chữ LỚN Tầng 2, phần còn lại là Tầng 1", None, "tier2Btn")
        self.b_auto = _btn("Tự động phân tầng", "Bỏ phân tầng tay của các dòng đang chọn: KLACUT tự chia thẻ và chọn chữ nhấn", "sparkle", "aiBtn")
        self.b_prev = _btn("Xem trước style", "Hiện dòng đang chọn trên khung xem trước với kiểu chữ đang chỉnh (chưa áp dụng)", "eye")
        self.b_all = _btn("Áp dụng cho tất cả", "Cụm đang bôi đen (hoặc cả dòng) được gán cùng tầng ở MỌI chỗ xuất hiện trong phụ đề", "captions")
        self.b_ai = _btn("AI chia thẻ", "AI hiểu nghĩa câu: ngắt thẻ đúng chỗ, chọn cụm trọng tâm làm chữ to (không sửa chữ)", "sparkle", "aiBtn")
        self.b_kw = _btn("Phân tầng theo từ khóa", "Nhập danh sách từ khóa: chữ trong danh sách thành chữ TO (Tầng 2). Chạy trên máy, không dùng AI", None, None)
        self.b_rows = _btn("Sửa 2 dòng (bảng)", "Bảng từng thẻ: dòng trên (chữ nhỏ) | dòng dưới (chữ TO)", None, None)
        self.b_ai.clicked.connect(self.aiCardsClicked)
        self.b_kw.clicked.connect(self.keywordsClicked)
        self.b_rows.clicked.connect(self.rowsClicked)
        self.b_t1.clicked.connect(self.tier1Clicked)
        self.b_t2.clicked.connect(self.tier2Clicked)
        self.b_auto.clicked.connect(self.autoClicked)
        self.b_prev.clicked.connect(self.previewClicked)
        self.b_all.clicked.connect(self.applyAllClicked)
        for b in (self.b_t1, self.b_t2):
            lay.addWidget(b)
        for b in (self.b_auto, self.b_prev, self.b_all, self.b_ai, self.b_kw, self.b_rows):
            lay.addWidget(b)

    def set_enabled_for(self, rows_selected: bool) -> None:
        for b in (self.b_t1, self.b_t2, self.b_auto, self.b_prev, self.b_all):
            b.setEnabled(rows_selected)
        for b in (self.b_ai, self.b_kw, self.b_rows):
            b.setEnabled(True)
