"""SubtitleListView — bảng phụ đề từng dòng: # | Bắt đầu | Kết thúc | Nội dung (chữ Tầng 2 tô vàng) | Tầng (T1/T2)."""
from __future__ import annotations

from PySide6.QtCore import QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPen, QTextDocument
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QHeaderView, QLineEdit, QStyle, QStyledItemDelegate,
                               QStyleOptionViewItem, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)

from ... import subtitle_tiers as ST
from .. import theme as T

HTML_ROLE = Qt.ItemDataRole.UserRole + 1
TIER_ROLE = Qt.ItemDataRole.UserRole + 2
NOW_ROLE = Qt.ItemDataRole.UserRole + 3
COL_NO, COL_START, COL_END, COL_TEXT, COL_TIER = range(5)
T2_COLOR = "#FFE600"


class _ContentDelegate(QStyledItemDelegate):
    selectionCaptured = Signal(int, int, int)         # (dòng, ký tự đầu, ký tự cuối) — nhớ vùng bôi đen khi ô sửa đóng lại
    cursorCaptured = Signal(int, int)                 # (dòng, vị trí con trỏ) — để "Tách câu" biết cắt ở đâu

    def createEditor(self, parent, option, index):
        ed = QLineEdit(parent)
        ed.setProperty("noTelex", False)
        row = index.row()
        ed.selectionChanged.connect(lambda e=ed, r=row: self._cap(e, r))
        ed.cursorPositionChanged.connect(lambda _old, new, r=row: self.cursorCaptured.emit(r, int(new)))
        return ed

    def _cap(self, ed: QLineEdit, row: int) -> None:
        t = ed.selectedText()
        if t:
            a = ed.selectionStart()
            self.selectionCaptured.emit(row, a, a + len(t))

    def setEditorData(self, editor, index):
        editor.setText(str(index.data(Qt.ItemDataRole.EditRole) or ""))

    def setModelData(self, editor, model, index):
        model.setData(index, editor.text(), Qt.ItemDataRole.EditRole)

    def sizeHint(self, option, index):
        return QSize(200, 34)

    def paint(self, painter, option, index):
        opt = QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)
        html = index.data(HTML_ROLE)
        opt.text = ""
        widget = opt.widget
        style = widget.style() if widget is not None else QApplication.style()
        style.drawControl(QStyle.ControlElement.CE_ItemViewItem, opt, painter, widget)
        if not html:
            return
        doc = QTextDocument()
        doc.setDefaultFont(opt.font)
        fg = opt.palette.color(opt.palette.ColorRole.HighlightedText if opt.state & QStyle.StateFlag.State_Selected
                               else opt.palette.ColorRole.Text).name()
        doc.setHtml(f'<span style="color:{fg}; white-space:nowrap">{html}</span>')
        doc.setTextWidth(max(10, opt.rect.width() - 14))
        painter.save()
        painter.setClipRect(opt.rect)
        painter.translate(opt.rect.left() + 7, opt.rect.top() + max(0.0, (opt.rect.height() - doc.size().height()) / 2))
        doc.drawContents(painter)
        painter.restore()


class _TierDelegate(QStyledItemDelegate):
    def paint(self, painter, option, index):
        opt = QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)
        opt.text = ""
        widget = opt.widget
        style = widget.style() if widget is not None else QApplication.style()
        style.drawControl(QStyle.ControlElement.CE_ItemViewItem, opt, painter, widget)
        tier = int(index.data(TIER_ROLE) or 1)
        r = QRectF(opt.rect.center().x() - 19, opt.rect.center().y() - 11, 38, 22)
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        col = QColor(T2_COLOR if tier == 2 else T.C["dim"])
        painter.setPen(QPen(col, 1.6 if tier == 2 else 1.0))
        painter.setBrush(QColor(255, 230, 0, 28) if tier == 2 else Qt.BrushStyle.NoBrush)
        painter.drawRoundedRect(r, 6, 6)
        f = QFont(opt.font)
        f.setBold(True)
        painter.setFont(f)
        painter.drawText(r, Qt.AlignmentFlag.AlignCenter, f"T{tier}")
        painter.restore()


class _NowDelegate(QStyledItemDelegate):
    """Dòng đang ở đầu phát: thanh xanh bên trái."""

    def paint(self, painter, option, index):
        super().paint(painter, option, index)
        if index.column() == COL_NO and index.data(NOW_ROLE):
            painter.save()
            painter.fillRect(option.rect.left(), option.rect.top(), 3, option.rect.height(), QColor(T.C["accent2"]))
            painter.restore()


class SubtitleListView(QWidget):
    rowClicked = Signal(int)                 # người dùng chọn dòng -> nhảy tới giờ của dòng
    rowsSelected = Signal(list)              # các dòng đang chọn (chỉ số trong danh sách phụ đề)
    contentEdited = Signal(int, str)
    timeEdited = Signal(int, float, float)
    invalidInput = Signal(str)
    textSelectionChanged = Signal()          # vùng bôi đen trong ô nội dung thay đổi

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("subtitleList")
        self._items: list[dict] = []
        self._cs: dict = {}
        self._loading = False
        self._programmatic = False
        self._now = -1
        self._sel: tuple[int, int, int] | None = None
        self._cursor: tuple[int, int] | None = None
        self._dirty = False
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        self.tbl = QTableWidget(0, 5)
        self.tbl.setObjectName("subtitleTable")
        self.tbl.setHorizontalHeaderLabels(["#", "Bắt đầu", "Kết thúc", "Nội dung phụ đề (nhấn đúp để sửa)", "Tầng"])
        self.tbl.verticalHeader().setVisible(False)
        self.tbl.verticalHeader().setDefaultSectionSize(34)
        self.tbl.setShowGrid(True)
        self.tbl.setWordWrap(False)
        self.tbl.setAlternatingRowColors(False)
        self.tbl.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.tbl.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.tbl.setEditTriggers(QAbstractItemView.EditTrigger.DoubleClicked | QAbstractItemView.EditTrigger.EditKeyPressed)
        self.tbl.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        hh = self.tbl.horizontalHeader()
        hh.setSectionResizeMode(COL_NO, QHeaderView.ResizeMode.Fixed)
        hh.setSectionResizeMode(COL_START, QHeaderView.ResizeMode.Interactive)
        hh.setSectionResizeMode(COL_END, QHeaderView.ResizeMode.Interactive)
        hh.setSectionResizeMode(COL_TEXT, QHeaderView.ResizeMode.Stretch)
        hh.setSectionResizeMode(COL_TIER, QHeaderView.ResizeMode.Fixed)
        self.tbl.setColumnWidth(COL_NO, 38)
        self.tbl.setColumnWidth(COL_START, 112)
        self.tbl.setColumnWidth(COL_END, 112)
        self.tbl.setColumnWidth(COL_TIER, 64)
        self._cd = _ContentDelegate(self.tbl)
        self._cd.selectionCaptured.connect(self._on_text_sel)
        self._cd.cursorCaptured.connect(self._on_cursor)
        self.tbl.setItemDelegateForColumn(COL_TEXT, self._cd)
        self.tbl.setItemDelegateForColumn(COL_TIER, _TierDelegate(self.tbl))
        self.tbl.setItemDelegateForColumn(COL_NO, _NowDelegate(self.tbl))
        self.tbl.itemChanged.connect(self._on_item_changed)
        self.tbl.itemSelectionChanged.connect(self._on_sel_changed)
        self.tbl.currentCellChanged.connect(self._on_current_changed)
        lay.addWidget(self.tbl)

    # ------------------------------------------------------------------ dữ liệu
    def is_editing(self) -> bool:
        return self.tbl.state() == QAbstractItemView.State.EditingState

    def set_items(self, items: list[dict], cs: dict, keep_selection: bool = True) -> None:
        if self.is_editing():
            self._dirty = True                         # đang gõ trong ô: không dựng lại (mất chữ đang gõ); làm sau
            return
        rows = self.selected_rows() if keep_selection else []
        cur = self.tbl.currentRow()
        vs = self.tbl.verticalScrollBar().value()
        self._items, self._cs = items, cs
        self._loading = True
        self._programmatic = True
        try:
            self.tbl.setRowCount(len(items))
            for r, it in enumerate(items):
                self._fill_row(r, it)
            self.tbl.clearSelection()
            for r in rows:
                if r < len(items):
                    self.tbl.selectRow(r) if len(rows) == 1 else self.tbl.item(r, COL_NO).setSelected(True)
            if len(rows) > 1:
                for r in rows:
                    if r < len(items):
                        for c in range(5):
                            self.tbl.item(r, c).setSelected(True)
            if 0 <= cur < len(items):
                self.tbl.setCurrentCell(cur, COL_TEXT)
            self.tbl.verticalScrollBar().setValue(vs)
        finally:
            self._loading = False
            self._programmatic = False
        self._dirty = False
        self._now = -1

    def _fill_row(self, r: int, it: dict) -> None:
        tier = ST.row_tier(it, self._cs) if (it.get("text") or "").strip() else 1
        vals = [str(r + 1), ST.fmt_time(it["start"]), ST.fmt_time(it["end"]), it.get("text", ""), f"T{tier}"]
        for c, v in enumerate(vals):
            item = self.tbl.item(r, c)
            if item is None:
                item = QTableWidgetItem()
                self.tbl.setItem(r, c, item)
            item.setText(v)
            flags = Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable
            if c in (COL_START, COL_END, COL_TEXT):
                flags |= Qt.ItemFlag.ItemIsEditable
            item.setFlags(flags)
            if c in (COL_NO, COL_START, COL_END):
                item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
        self.tbl.item(r, COL_TEXT).setData(HTML_ROLE, ST.rich_html(it, self._cs, T2_COLOR))
        self.tbl.item(r, COL_TIER).setData(TIER_ROLE, tier)
        self.tbl.item(r, COL_NO).setData(NOW_ROLE, r == self._now)

    def refresh_row(self, r: int) -> None:
        if 0 <= r < len(self._items):
            self._loading = True
            try:
                self._fill_row(r, self._items[r])
            finally:
                self._loading = False

    # ------------------------------------------------------------------ chọn
    def selected_rows(self) -> list[int]:
        return sorted({i.row() for i in self.tbl.selectedIndexes()})

    def select_row(self, r: int, jump: bool = False) -> None:
        if not (0 <= r < self.tbl.rowCount()):
            return
        self._programmatic = not jump
        try:
            self.tbl.selectRow(r)
            self.tbl.setCurrentCell(r, COL_TEXT)
            self.tbl.scrollToItem(self.tbl.item(r, COL_TEXT), QAbstractItemView.ScrollHint.PositionAtCenter)
        finally:
            self._programmatic = False

    def text_selection(self) -> tuple[int, int, int] | None:
        """(dòng, ký tự đầu, ký tự cuối) vùng vừa bôi đen trong ô nội dung — còn nhớ sau khi ô sửa đóng."""
        return self._sel

    def clear_text_selection(self) -> None:
        self._sel = None

    def cursor_position(self) -> tuple[int, int] | None:
        """(dòng, vị trí con trỏ) lần cuối trong ô nội dung — dùng cho Tách câu."""
        return self._cursor

    def _on_cursor(self, row: int, pos: int) -> None:
        self._cursor = (row, pos)

    def _on_text_sel(self, row: int, a: int, b: int) -> None:
        self._sel = (row, a, b)
        self.textSelectionChanged.emit()

    def _on_sel_changed(self) -> None:
        if self._loading:
            return
        rows = self.selected_rows()
        if self._sel and (len(rows) != 1 or rows[0] != self._sel[0]):
            self._sel = None                           # chọn dòng khác -> bỏ vùng bôi đen cũ
        if self._cursor and (len(rows) != 1 or rows[0] != self._cursor[0]):
            self._cursor = None
        self.rowsSelected.emit(rows)

    def _on_current_changed(self, cr: int, _cc: int, pr: int, _pc: int) -> None:
        if self._loading or self._programmatic or cr == pr or cr < 0:
            return
        self.rowClicked.emit(cr)

    # ------------------------------------------------------------------ sửa trực tiếp
    def _on_item_changed(self, item: QTableWidgetItem) -> None:
        if self._loading:
            return
        r, c = item.row(), item.column()
        if r >= len(self._items):
            return
        if c == COL_TEXT:
            txt = " ".join(item.text().split())
            if txt != (self._items[r].get("text") or ""):
                self.contentEdited.emit(r, txt)
        elif c in (COL_START, COL_END):
            s = ST.parse_time(self.tbl.item(r, COL_START).text())
            e = ST.parse_time(self.tbl.item(r, COL_END).text())
            it = self._items[r]
            if s is None or e is None or e - s < 0.05:
                self.invalidInput.emit("Giờ không hợp lệ (dạng 00:00:03,563) hoặc kết thúc không sau bắt đầu.")
                self.refresh_row(r)
                return
            if abs(s - float(it["start"])) > 5e-4 or abs(e - float(it["end"])) > 5e-4:
                self.timeEdited.emit(r, s, e)
            else:
                self.refresh_row(r)
        if self._dirty and not self.is_editing():
            self._dirty = False

    def flush_deferred(self) -> bool:
        """True nếu có lần dựng lại bị hoãn khi đang gõ -> bên ngoài nên gọi set_items lại."""
        d = self._dirty and not self.is_editing()
        if d:
            self._dirty = False
        return d

    # ------------------------------------------------------------------ lọc / theo đầu phát
    def apply_filter(self, rows: set[int] | None) -> None:
        for r in range(self.tbl.rowCount()):
            self.tbl.setRowHidden(r, rows is not None and r not in rows)

    def row_at(self, t: float) -> int:
        for r, it in enumerate(self._items):
            if float(it["start"]) - 1e-3 <= t < float(it["end"]):
                return r
        return -1

    def set_playhead(self, t: float, follow: bool = True) -> int:
        r = self.row_at(t)
        if r == self._now:
            return r
        old, self._now = self._now, r
        for x in (old, r):
            if 0 <= x < self.tbl.rowCount():
                it = self.tbl.item(x, COL_NO)
                if it is not None:
                    it.setData(NOW_ROLE, x == r)
        self.tbl.viewport().update()
        if follow and r >= 0 and not self.is_editing() and not self.tbl.isRowHidden(r) and not self.tbl.hasFocus():
            self.tbl.scrollToItem(self.tbl.item(r, COL_TEXT), QAbstractItemView.ScrollHint.EnsureVisible)
        return r
