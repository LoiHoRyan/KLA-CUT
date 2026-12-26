"""Ô chọn font (Hộp chữ): gõ để LỌC danh sách font của máy (khớp mọi vị trí, không phân biệt hoa thường), bấm vào ô
hoặc mũi tên là xổ danh sách; CHỈ áp dụng khi chọn 1 font (nhấp / Enter). Đang gõ / xóa không gửi lệnh, nên dự án tải
lại không ghi đè chữ đang gõ. Esc hoặc bỏ dở -> trả về font đang dùng.

Danh sách là cửa sổ nổi KHÔNG nhận bàn phím (bàn phím luôn ở ô gõ): ↑ ↓ chọn dòng, Enter áp dụng. (Bản trước dùng
QCompleter: danh sách bật lên giành bàn phím nên chỉ gõ được 1 chữ cái.)"""
from __future__ import annotations

from PySide6.QtCore import QEvent, QPoint, Qt, QTimer, Signal
from PySide6.QtGui import QFont, QFontDatabase
from PySide6.QtWidgets import QHBoxLayout, QLineEdit, QListWidget, QToolButton, QWidget


def machine_families() -> list[str]:
    fams = [f for f in QFontDatabase.families() if not f.startswith("@") and not QFontDatabase.isPrivateFamily(f)]
    return sorted(dict.fromkeys(fams), key=str.casefold)


class FontPicker(QWidget):
    fontPicked = Signal(str)                 # chỉ phát khi người dùng CHỌN xong 1 font (font khác font đang dùng)
    MAX_ROWS = 16

    def __init__(self, parent=None):
        super().__init__(parent)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        self.edit = QLineEdit()
        self.edit.setProperty("noTelex", True)          # tên font gõ kiểu Latin, không đổi dấu Telex
        self.edit.setPlaceholderText("Gõ tên font…")
        self.arrow = QToolButton()
        self.arrow.setArrowType(Qt.ArrowType.DownArrow)
        self.arrow.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.arrow.setFixedWidth(20)
        lay.addWidget(self.edit, 1)
        lay.addWidget(self.arrow)
        self.list = QListWidget()
        self.list.setWindowFlags(Qt.WindowType.ToolTip | Qt.WindowType.FramelessWindowHint)   # nổi, không lấy phím
        self.list.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.list.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.list.setUniformItemSizes(True)
        self._current = ""
        self._fams: list[str] = []
        self.reload_fonts()
        self.edit.textEdited.connect(self._filter)
        self.edit.returnPressed.connect(self._enter)
        self.edit.installEventFilter(self)
        self.arrow.clicked.connect(self.toggle_list)
        self.list.itemPressed.connect(lambda it: self._pick(it.text()))   # nhận ngay lúc nhấn chuột
        self._hide_timer = QTimer(self)
        self._hide_timer.setSingleShot(True)
        self._hide_timer.setInterval(150)
        self._hide_timer.timeout.connect(self._focus_left)
        self.setToolTip("Font chữ: gõ để lọc font trên máy, bấm để xổ danh sách; chọn 1 font (nhấp / Enter) mới "
                        "áp dụng. Esc = giữ font cũ")

    # ------------------------------------------------ dữ liệu
    def reload_fonts(self) -> None:
        self._fams = machine_families()

    def current_family(self) -> str:
        return self._current

    def lineEdit(self) -> QLineEdit:
        return self.edit

    def popup_visible(self) -> bool:
        return self.list.isVisible()

    def shown_names(self) -> list[str]:
        return [self.list.item(i).text() for i in range(self.list.count())]

    def set_current_family(self, fam: str | None) -> None:
        """Đổ font đang dùng của clip lên ô. Đang gõ / đang xổ danh sách thì KHÔNG ghi đè (nhớ để trả về sau)."""
        self._current = fam or "Arial"
        if self.edit.hasFocus() or self.list.isVisible():
            return
        self._show_current()

    def _show_current(self) -> None:
        self.edit.setText(self._current)
        self.edit.setCursorPosition(0)

    # ------------------------------------------------ danh sách
    def _matches(self, text: str) -> list[str]:
        t = (text or "").strip().casefold()
        if not t:
            return list(self._fams)
        starts = [f for f in self._fams if f.casefold().startswith(t)]
        inner = [f for f in self._fams if t in f.casefold() and not f.casefold().startswith(t)]
        return starts + inner

    def _fill(self, names: list[str]) -> None:
        self.list.setUpdatesEnabled(False)
        self.list.clear()
        self.list.addItems(names)
        cur = next((i for i, n in enumerate(names) if n == self._current), 0 if names else -1)
        if cur >= 0:
            self.list.setCurrentRow(cur)
        self.list.setUpdatesEnabled(True)

    def show_list(self, text: str = "") -> None:
        names = self._matches(text)
        self._fill(names)
        if not names:
            self.list.hide()
            return
        rh = max(18, self.list.sizeHintForRow(0))
        h = min(self.MAX_ROWS, len(names)) * rh + 4
        p = self.mapToGlobal(QPoint(0, self.height()))
        self.list.setGeometry(p.x(), p.y(), max(self.width(), 220), h)
        self.list.show()
        self.list.raise_()
        if self.list.currentRow() >= 0:
            self.list.scrollToItem(self.list.currentItem())

    def hide_list(self) -> None:
        self.list.hide()

    def toggle_list(self) -> None:
        if self.list.isVisible():
            self.hide_list()
        else:
            self.edit.setFocus()
            self.show_list("")

    # ------------------------------------------------ gõ / chọn
    def _filter(self, text: str) -> None:
        self.show_list(text)

    def _match(self, text: str) -> str | None:
        t = (text or "").strip().casefold()
        if not t:
            return None
        exact = next((f for f in self._fams if f.casefold() == t), None)
        if exact:
            return exact
        hits = [f for f in self._fams if t in f.casefold()]
        return hits[0] if len(hits) == 1 else None

    def _pick(self, fam: str) -> None:
        if fam not in self._fams:
            return
        same = fam == self._current
        self._current = fam
        self.hide_list()
        self._show_current()
        if not same:
            self.fontPicked.emit(fam)

    def _enter(self) -> None:
        fam = None
        if self.list.isVisible() and self.list.currentItem() is not None:
            fam = self.list.currentItem().text()
        fam = fam or self._match(self.edit.text())
        if fam:
            self._pick(fam)
        else:
            self.hide_list()
            self._show_current()

    def _focus_left(self) -> None:
        if self.list.isVisible() and self.list.underMouse():
            return                                 # đang nhấp vào danh sách
        if not self.edit.hasFocus():
            self.hide_list()
            self._show_current()               # bỏ dở -> về font đang dùng

    def eventFilter(self, obj, ev):
        if obj is self.edit:
            t = ev.type()
            if t == QEvent.Type.MouseButtonPress and not self.list.isVisible():
                QTimer.singleShot(0, lambda: self.show_list(""))       # bấm vào ô: xổ toàn bộ danh sách
            elif t == QEvent.Type.KeyPress:
                k = ev.key()
                if k == Qt.Key.Key_Escape:
                    self.hide_list()
                    self._show_current()
                    return True
                if k in (Qt.Key.Key_Down, Qt.Key.Key_Up, Qt.Key.Key_PageDown, Qt.Key.Key_PageUp):
                    if not self.list.isVisible():
                        self.show_list(self.edit.text() if self.edit.text() != self._current else "")
                        return True
                    n = self.list.count()
                    if n:
                        step = {Qt.Key.Key_Down: 1, Qt.Key.Key_Up: -1, Qt.Key.Key_PageDown: self.MAX_ROWS,
                                Qt.Key.Key_PageUp: -self.MAX_ROWS}[k]
                        self.list.setCurrentRow(max(0, min(n - 1, self.list.currentRow() + step)))
                    return True
            elif t == QEvent.Type.FocusOut:
                self._hide_timer.start()                # để kịp nhận cú nhấp vào danh sách
        return super().eventFilter(obj, ev)

    def hideEvent(self, e):
        self.hide_list()
        super().hideEvent(e)
