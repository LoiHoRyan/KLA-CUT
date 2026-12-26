"""Khung giao diện KLACUT (chỉ phần trình bày): header, ô tìm lệnh, khung panel bo góc, vùng kéo thả media,
bố cục làm việc (workspace). Mọi nút ở đây gọi lại đúng hàm/QAction đã có trong MainWindow — không có logic nghiệp vụ mới."""
from __future__ import annotations

import unicodedata

from PySide6.QtCore import QSize, Qt, QTimer, Signal
from PySide6.QtGui import QBrush, QColor, QFont, QLinearGradient, QPainter, QPen
from PySide6.QtWidgets import (QFrame, QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem, QSizePolicy,
                               QVBoxLayout, QWidget)

from . import theme as T
from .icons import icon, logo_pixmap


def fold(s: str) -> str:
    """Bỏ dấu tiếng Việt để tìm 'xuat video' vẫn ra 'Xuất video…'."""
    s = (s or "").replace("đ", "d").replace("Đ", "D").replace("&&", "&")
    s = unicodedata.normalize("NFD", s)
    return "".join(ch for ch in s if unicodedata.category(ch) != "Mn").lower()


def card(inner: QWidget, margins=(0, 0, 0, 0)) -> QFrame:
    """Khung panel bo góc (nền panel, viền mảnh) bọc một widget có sẵn."""
    f = QFrame()
    f.setObjectName("card")
    v = QVBoxLayout(f)
    v.setContentsMargins(*margins)
    v.setSpacing(0)
    v.addWidget(inner)
    return f


def elastic_bar(items: list, name: str = "elasticBar"):
    """Hàng nút CO GIÃN (24/11/2026): thiếu chỗ thì các mục cuối hàng tự gom vào nút » (bấm để mở), không đè
    lên nhau, không ép chiều rộng tối thiểu của panel. items: widget | "|" (vạch ngăn) | "~" (khoảng giãn).
    Thứ tự = độ ưu tiên: mục quan trọng đặt trước (bị gom sau cùng)."""
    from PySide6.QtCore import QSize
    from PySide6.QtWidgets import QSizePolicy, QToolBar, QWidget
    tb = QToolBar()
    tb.setObjectName(name)
    tb.setMovable(False)
    tb.setFloatable(False)
    tb.setIconSize(QSize(18, 18))
    tb.setStyleSheet("QToolBar { border: none; background: transparent; spacing: 2px; padding: 0px; }")
    tb.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
    for it in items:
        if it == "|":
            tb.addSeparator()
        elif it == "~":
            sp = QWidget()
            sp.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
            sp.setMinimumWidth(0)
            tb.addWidget(sp)
        elif it is not None:
            tb.addWidget(it)
    from PySide6.QtWidgets import QToolButton
    ext = tb.findChild(QToolButton, "qt_toolbar_ext_button")
    if ext is not None:                          # nút » mặc định vẽ màu tối trên nền tối -> không thấy; đổi icon sáng
        ext.setIcon(icon("more", T.C["text"]))
        ext.setToolTip("Các nút còn lại (khung hẹp)")
    return tb


def vsep() -> QFrame:
    s = QFrame()
    s.setObjectName("vsep")
    s.setFixedWidth(1)
    return s


class LogoMark(QLabel):
    """Logo KLACUT (vector, đúng hình file gốc) — vẽ lại theo DPI màn hình."""

    def __init__(self, height: int = 24):
        super().__init__()
        self._h = height
        self.setToolTip("KLACUT")
        self._render()

    def _render(self):
        try:
            ratio = float(self.devicePixelRatioF())
        except Exception:
            ratio = 1.0
        self.setPixmap(logo_pixmap(self._h, ratio=max(1.0, ratio)))

    def showEvent(self, e):
        self._render()
        super().showEvent(e)


class Wordmark(QWidget):
    """Chữ KLACUT nghiêng đậm, chuyển sắc trắng -> xanh nhạt (giống chữ trong khung xem trước ảnh mẫu)."""

    def __init__(self, text: str = "KLACUT", pt: float = 15.0):
        super().__init__()
        self.text = text
        f = QFont()
        f.setFamilies(T.WORDMARK_FONTS)
        f.setPointSizeF(pt)
        f.setWeight(QFont.Weight.Black)
        f.setItalic(True)
        f.setLetterSpacing(QFont.SpacingType.PercentageSpacing, 104)
        self.f = f
        self.setFont(f)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Preferred)

    def sizeHint(self):
        from PySide6.QtGui import QFontMetrics
        fm = QFontMetrics(self.f)
        # chữ nghiêng + giãn chữ: cộng phần nhô của nét nghiêng để không bị cắt chữ cuối
        w = max(fm.horizontalAdvance(self.text), fm.boundingRect(self.text).width())
        return QSize(int(w * 1.06) + fm.height() // 2 + 8, fm.height() + 4)

    def minimumSizeHint(self):
        return self.sizeHint()

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setRenderHint(QPainter.RenderHint.TextAntialiasing)
        p.setFont(self.f)
        g = QLinearGradient(0, 0, 0, self.height())
        g.setColorAt(0.0, QColor("#FFFFFF"))
        g.setColorAt(0.55, QColor("#E4ECF7"))
        g.setColorAt(1.0, QColor("#9DBBE0"))
        p.setPen(QPen(QBrush(g), 1))
        p.drawText(self.rect().adjusted(2, 0, 0, 0), int(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft), self.text)
        p.end()


class SearchBox(QLineEdit):
    """Ô 'Tìm công cụ, chức năng…' (Ctrl+F): lọc các lệnh CÓ SẴN (menu, thanh công cụ, tab) rồi chạy đúng lệnh đó.
    Gõ không dấu vẫn tìm được. Lên/xuống chọn, Enter chạy, Esc thoát."""

    def __init__(self, provider, parent=None):
        super().__init__(parent)
        self.provider = provider              # () -> list[(nhãn, gợi ý phụ, hàm)]
        self.setObjectName("search")
        self.setPlaceholderText("Tìm công cụ, chức năng…   Ctrl+F")
        self.setClearButtonEnabled(True)
        self.addAction(icon("search"), QLineEdit.ActionPosition.LeadingPosition)
        self.setToolTip("Tìm và chạy nhanh một lệnh có sẵn (gõ có dấu hoặc không dấu) — Ctrl+F")
        self.pop = QListWidget()
        self.pop.setObjectName("searchPop")
        self.pop.setWindowFlags(Qt.WindowType.ToolTip | Qt.WindowType.FramelessWindowHint)
        self.pop.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.pop.setUniformItemSizes(True)
        self.pop.itemClicked.connect(self._run_item)
        self._entries: list = []
        self.textEdited.connect(self._filter)

    def _filter(self, text: str):
        q = fold(text).strip()
        self.pop.clear()
        self._entries = []
        if not q:
            self.pop.hide()
            return
        words = q.split()
        seen = set()
        for label, extra, fn in self.provider():
            key = fold(label + " " + extra)
            if all(w in key for w in words) and label not in seen:
                seen.add(label)
                self._entries.append(fn)
                it = QListWidgetItem(label.replace("&&", "&") + (f"     {extra}" if extra else ""))
                self.pop.addItem(it)
            if len(self._entries) >= 14:
                break
        if not self._entries:
            it = QListWidgetItem("Không có lệnh phù hợp")
            it.setFlags(Qt.ItemFlag.NoItemFlags)
            self.pop.addItem(it)
        self.pop.setCurrentRow(0)
        w = max(self.width(), 460)
        rows = min(self.pop.count(), 10)
        h = rows * (self.pop.sizeHintForRow(0) if self.pop.count() else 28) + 12
        pos = self.mapToGlobal(self.rect().bottomLeft())
        self.pop.setGeometry(pos.x() + self.width() - w, pos.y() + 4, w, h)
        self.pop.show()
        self.pop.raise_()

    def _run_item(self, item):
        row = self.pop.row(item)
        if 0 <= row < len(self._entries):
            fn = self._entries[row]
            self.pop.hide()
            self.clear()
            self.clearFocus()
            QTimer.singleShot(0, fn)

    def keyPressEvent(self, e):
        k = e.key()
        if self.pop.isVisible():
            if k in (Qt.Key.Key_Down, Qt.Key.Key_Up):
                r = self.pop.currentRow() + (1 if k == Qt.Key.Key_Down else -1)
                self.pop.setCurrentRow(max(0, min(self.pop.count() - 1, r)))
                return
            if k in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                it = self.pop.currentItem()
                if it is not None:
                    self._run_item(it)
                return
        if k == Qt.Key.Key_Escape:
            self.pop.hide()
            self.clear()
            self.clearFocus()
            return
        super().keyPressEvent(e)

    def focusOutEvent(self, e):
        QTimer.singleShot(150, self.pop.hide)       # cho phép bấm chuột vào danh sách trước khi ẩn
        super().focusOutEvent(e)


class MediaDrop(QWidget):
    """Khung Media nhận kéo-thả file từ Explorer -> gọi đúng luồng 'Nhập media' có sẵn."""
    dropped = Signal(list)
    resized = Signal(int)

    def __init__(self):
        super().__init__()
        self.setAcceptDrops(True)
        self.zone = None                     # QFrame#dropZone để đổi viền khi kéo vào

    def _hot(self, on: bool):
        if self.zone is not None:
            self.zone.setProperty("hot", "true" if on else "false")
            self.zone.style().unpolish(self.zone)
            self.zone.style().polish(self.zone)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self.resized.emit(int(self.width()))

    def dragEnterEvent(self, e):
        if e.mimeData().hasUrls():
            e.acceptProposedAction()
            self._hot(True)

    def dragLeaveEvent(self, e):
        self._hot(False)

    def dropEvent(self, e):
        self._hot(False)
        paths = [u.toLocalFile() for u in e.mimeData().urls() if u.isLocalFile()]
        if paths:
            e.acceptProposedAction()
            self.dropped.emit(paths)


# Bố cục làm việc: (tỉ lệ trái, giữa, phải), (tỉ lệ trên, timeline), tab phải muốn mở (None = giữ nguyên)
WORKSPACES = {
    "Dựng nhanh": ((0.20, 0.49, 0.31), (0.60, 0.40), None),
    "Timeline lớn": ((0.20, 0.52, 0.28), (0.45, 0.55), None),
    "Xem trước lớn": ((0.15, 0.65, 0.20), (0.68, 0.32), None),
    "Phụ đề & giọng": ((0.18, 0.44, 0.38), (0.60, 0.40), "captions"),
    "Tìm tư liệu & sản phẩm": ((0.16, 0.36, 0.48), (0.62, 0.38), "hunter"),
}


def apply_workspace(win, name: str) -> None:
    spec = WORKSPACES.get(name)
    if not spec:
        return
    (l, m, r), (top, bot), tab = spec
    ts = win.top_split
    tw = max(300, ts.width() - ts.handleWidth() * (ts.count() - 1))
    if tw >= 290 + 520 + 340:
        left, right = max(int(tw * l), 290), max(int(tw * r), 340)   # màn nhỏ (1366): giữ panel trái/phải đủ đọc
        mid = max(520, tw - left - right)
    else:
        # 24/11/2026: cửa sổ hẹp (màn hình dọc 1080, laptop DPI 125–150%): KHÔNG ép tối thiểu cũ (tổng vượt chỗ ->
        # panel chồng nhau); chia theo tỉ lệ nhưng không nhỏ hơn tối thiểu thật của từng panel.
        lmin, mmin, rmin = (max(1, w.minimumWidth()) for w in (win.left_card, win.mon_card, win.right_card))
        left, right = max(lmin, int(tw * l)), max(rmin, int(tw * r))
        mid = tw - left - right
        if mid < mmin:                                          # thiếu chỗ: bớt phải rồi bớt trái, không dưới tối thiểu
            need = mmin - mid
            cut = min(need, right - rmin)
            right -= cut
            need -= cut
            left -= min(need, left - lmin)
            mid = max(mmin, tw - left - right)
    ts.setSizes([left, mid, right])
    vh = max(400, win.main_split.height())
    win.main_split.setSizes([int(vh * top), int(vh * bot)])
    hid = getattr(win, "_ui_hidden", None)
    if hid is not None:
        hid.clear()                                             # chọn lại không gian làm việc = hiện đủ panel
    for w in (win.left_card, win.right_card, win.tl_card):
        w.setVisible(True)
    if hasattr(win, "_sync_layout_menu"):
        win._sync_layout_menu()
    if tab == "captions":
        win.tabs.setCurrentIndex(1)
    elif tab == "hunter" and getattr(win, "hunter_panel", None) is not None:
        win.tabs.setCurrentWidget(win.hunter_panel)
