"""SubtitleStylePanel — khu kiểu chữ phía dưới: Tầng 1 | Tầng 2 | Mẫu nhanh + các tab Kiểu chữ / Hiệu ứng / Vị trí / Nền & viền.
Mọi thay đổi chỉ là "bản nháp" (hiện ngay trên khung xem trước) cho tới khi bấm Áp dụng — khi đó mới ghi vào dự án (1 bước Hoàn tác).
Lưu ý: KLACUT dùng MỘT kiểu phụ đề cho cả dự án, nên Áp dụng = áp cho toàn bộ phụ đề."""
from __future__ import annotations

from PySide6.QtCore import QSize, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (QButtonGroup, QCheckBox, QColorDialog, QComboBox, QDoubleSpinBox, QFrame, QGridLayout,
                               QHBoxLayout,
                               QLabel, QPushButton, QSlider, QSpinBox, QStackedWidget, QVBoxLayout, QWidget)

from ... import caption_cards as CC
from ... import subtitle_tiers as ST
from ...fonts import available as fonts_available
from ..icons import icon

NARROW = 880


class ColorButton(QPushButton):
    colorChanged = Signal(str)

    def __init__(self, color: str = "#FFFFFF", title: str = "Chọn màu", parent=None):
        super().__init__(parent)
        self._title = title
        self.setMinimumWidth(104)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.set_color(color, emit=False)
        self.clicked.connect(self._pick)

    def color(self) -> str:
        return self._c

    def set_color(self, color: str, emit: bool = False) -> None:
        c = QColor(color)
        if not c.isValid():
            return
        self._c = c.name().upper()
        fg = "#000000" if c.lightness() > 140 else "#FFFFFF"
        self.setText(self._c)
        self.setStyleSheet(f"background:{self._c}; color:{fg}; font-weight:600; border:1px solid #303A48; border-radius:6px;")
        if emit:
            self.colorChanged.emit(self._c)

    def _pick(self) -> None:
        c = QColorDialog.getColor(QColor(self._c), self.window(), self._title)
        if c.isValid():
            self.set_color(c.name(), emit=True)


class _PresetButton(QPushButton):
    """Ô "Aa" của mẫu nhanh: chữ Aa tô màu mẫu + nhãn bên dưới."""

    def __init__(self, name: str, style: dict, parent=None):
        super().__init__(parent)
        self.name, self.style_ = name, style
        self.setCheckable(True)
        self.setObjectName("presetBtn")
        self.setMinimumSize(86, 78)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip(f"Mẫu nhanh: {name}")

    def paintEvent(self, e):
        super().paintEvent(e)
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = QRectF(self.rect())
        f = QFont(self.font())
        f.setPixelSize(30)
        f.setBold(True)
        path = QPainterPath()
        path.addText(r.center().x() - 20, r.top() + 40, f, "Aa")
        col = QColor(self.style_["highlight"])
        gl = float(self.style_.get("glow", 0))
        if gl > 0:
            for k, a in ((3, 30), (2, 55), (1, 90)):
                c = QColor(self.style_.get("glow_color") or col)
                c.setAlpha(a)
                p.strokePath(path, QPen(c, 2.2 * k * min(1.2, gl + 0.2)))
        if float(self.style_.get("outline", 0)) > 0:
            p.strokePath(path, QPen(QColor(self.style_.get("outline_color", "#000000")), 3.2))
        p.fillPath(path, col)
        f2 = QFont(self.font())
        f2.setPixelSize(11)
        p.setFont(f2)
        p.setPen(QColor("#F2F5FA" if self.isChecked() else "#98A3B3"))
        p.drawText(QRectF(r.left(), r.bottom() - 24, r.width(), 20), Qt.AlignmentFlag.AlignCenter, self.name)


def _fnt_combo() -> QComboBox:
    c = QComboBox()
    for k, lab, ok in fonts_available():
        c.addItem(lab + ("" if ok else " (chưa cài)"), k)
    c.setMinimumWidth(130)
    return c


def _toggle(text: str, tip: str, bold=False, italic=False) -> QPushButton:
    b = QPushButton(text)
    b.setCheckable(True)
    b.setFixedSize(30, 28)
    b.setToolTip(tip)
    f = b.font()
    f.setBold(bold)
    f.setItalic(italic)
    b.setFont(f)
    return b


def _spin(lo, hi, val, step=1, suffix="", dec=0):
    w = QDoubleSpinBox() if dec else QSpinBox()
    if dec:
        w.setDecimals(dec)
    w.setRange(lo, hi)
    w.setSingleStep(step)
    w.setValue(val)
    if suffix:
        w.setSuffix(suffix)
    return w


class SubtitleStylePanel(QWidget):
    styleChanged = Signal()
    applyClicked = Signal()
    defaultClicked = Signal()
    syncToggled = Signal(bool)

    TABS = [("Kiểu chữ", "text"), ("Hiệu ứng", "sparkle"), ("Vị trí", "fit"), ("Nền & viền", "image")]

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("subtitleStyle")
        self._loading = False
        self._base: dict = {}
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(8)
        # ---- tab phụ
        tabs = QHBoxLayout()
        tabs.setSpacing(6)
        self._tabgrp = QButtonGroup(self)
        self.stack = QStackedWidget()
        for i, (lab, ic) in enumerate(self.TABS):
            b = QPushButton(" " + lab)
            b.setIcon(icon(ic))
            b.setCheckable(True)
            b.setObjectName("subTab")
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            self._tabgrp.addButton(b, i)
            b.clicked.connect(lambda _=False, k=i: self.stack.setCurrentIndex(k))
            tabs.addWidget(b)
        tabs.addStretch(1)
        self._tabgrp.button(0).setChecked(True)
        root.addLayout(tabs)
        root.addWidget(self.stack)
        self._build_font_page()
        self._build_effect_page()
        self._build_pos_page()
        self._build_bg_page()
        # ---- chân
        foot = QHBoxLayout()
        self.sync = QCheckBox("Đồng bộ tự động với timeline")
        self.sync.setChecked(True)
        self.sync.setToolTip("Bật: bảng danh sách cuộn theo đầu phát và bấm dòng sẽ nhảy tới giờ đó trên timeline")
        self.sync.toggled.connect(self.syncToggled)
        self.b_default = QPushButton("Đặt làm mặc định")
        self.b_default.setToolTip("Lưu kiểu chữ này làm mẫu mặc định (file ~/.klacut/caption_default_style.json)")
        self.b_default.clicked.connect(self.defaultClicked)
        self.b_apply = QPushButton("Áp dụng")
        self.b_apply.setObjectName("primary")
        self.b_apply.setMinimumWidth(130)
        self.b_apply.setToolTip("Ghi kiểu chữ đang chỉnh vào dự án (áp cho toàn bộ phụ đề, 1 bước Hoàn tác)")
        self.b_apply.clicked.connect(self.applyClicked)
        foot.addWidget(self.sync)
        foot.addStretch(1)
        foot.addWidget(self.b_default)
        foot.addWidget(self.b_apply)
        root.addLayout(foot)

    # ------------------------------------------------------------------ các trang
    def _box(self, title: str, tier: int | None = None) -> tuple[QFrame, QGridLayout]:
        f = QFrame()
        f.setObjectName("tierBox2" if tier == 2 else "tierBox")
        g = QGridLayout(f)
        g.setContentsMargins(12, 10, 12, 12)
        g.setHorizontalSpacing(8)
        g.setVerticalSpacing(8)
        lab = QLabel(title)
        lab.setStyleSheet("font-weight:700; background:transparent;" + ("color:#FFD400;" if tier == 2 else ""))
        g.addWidget(lab, 0, 0, 1, 4)
        return f, g

    def _build_font_page(self) -> None:
        page = QWidget()
        self._font_grid = QGridLayout(page)
        self._font_grid.setContentsMargins(0, 0, 0, 0)
        self._font_grid.setSpacing(10)
        # Tầng 1
        self.box1, g1 = self._box("Tầng 1 – Chữ nhỏ (nội dung)")
        self.t1_font = _fnt_combo()
        self.t1_size = _spin(10, 200, 79)
        self.t1_bold = _toggle("B", "In đậm", bold=True)
        self.t1_italic = _toggle("I", "In nghiêng", italic=True)
        self.t1_color = ColorButton("#FFFFFF", "Màu chữ Tầng 1")
        self.t1_outline = _spin(0, 20, 2.5, 0.5, " px", 1)
        self.t1_shadow = QCheckBox("Bóng")
        for r, (lab, w) in enumerate((("Font", self.t1_font),), 1):
            g1.addWidget(QLabel(lab), r, 0)
            g1.addWidget(w, r, 1, 1, 3)
        g1.addWidget(QLabel("Cỡ chữ"), 2, 0)
        g1.addWidget(self.t1_size, 2, 1)
        g1.addWidget(self.t1_bold, 2, 2)
        g1.addWidget(self.t1_italic, 2, 3)
        g1.addWidget(QLabel("Màu chữ"), 3, 0)
        g1.addWidget(self.t1_color, 3, 1, 1, 3)
        g1.addWidget(QLabel("Viền"), 4, 0)
        g1.addWidget(self.t1_outline, 4, 1)
        g1.addWidget(self.t1_shadow, 5, 0, 1, 2)
        # Tầng 2
        self.box2, g2 = self._box("Tầng 2 – Chữ lớn (nhấn mạnh)", 2)
        self.t2_font = _fnt_combo()
        self.t2_size = _spin(20, 300, 118)
        self.t2_bold = _toggle("B", "In đậm", bold=True)
        self.t2_italic = _toggle("I", "In nghiêng", italic=True)
        self.t2_color = ColorButton("#FFE600", "Màu chữ Tầng 2")
        self.t2_outline = _spin(0, 20, 0, 0.5, " px", 1)
        self.t2_glow_on = QCheckBox("Phát sáng (Glow)")
        self.t2_glow_color = ColorButton("#FFE600", "Màu phát sáng")
        self.t2_glow = QSlider(Qt.Orientation.Horizontal)
        self.t2_glow.setRange(0, 200)
        self.t2_glow.setValue(100)
        self.t2_glow_pct = QLabel("100 %")
        self.t2_glow_pct.setMinimumWidth(44)
        g2.addWidget(QLabel("Font"), 1, 0)
        g2.addWidget(self.t2_font, 1, 1, 1, 3)
        g2.addWidget(QLabel("Cỡ chữ"), 2, 0)
        g2.addWidget(self.t2_size, 2, 1)
        g2.addWidget(self.t2_bold, 2, 2)
        g2.addWidget(self.t2_italic, 2, 3)
        g2.addWidget(QLabel("Màu chữ"), 3, 0)
        g2.addWidget(self.t2_color, 3, 1, 1, 3)
        g2.addWidget(QLabel("Viền"), 4, 0)
        g2.addWidget(self.t2_outline, 4, 1)
        g2.addWidget(self.t2_glow_on, 5, 0, 1, 2)
        g2.addWidget(self.t2_glow_color, 5, 2, 1, 2)
        g2.addWidget(self.t2_glow, 6, 0, 1, 3)
        g2.addWidget(self.t2_glow_pct, 6, 3)
        # Mẫu nhanh
        self.box3 = QFrame()
        self.box3.setObjectName("tierBox")
        g3 = QGridLayout(self.box3)
        g3.setContentsMargins(12, 10, 12, 12)
        g3.setSpacing(8)
        lab = QLabel("Mẫu nhanh")
        lab.setStyleSheet("font-weight:700; color:#4DA6FF; background:transparent;")
        g3.addWidget(lab, 0, 0, 1, 4)
        self._presets: dict[str, _PresetButton] = {}
        grp = QButtonGroup(self)
        grp.setExclusive(True)
        self._pgrp = grp
        for i, (name, st) in enumerate(ST.QUICK_STYLES.items()):
            b = _PresetButton(name, st)
            grp.addButton(b)
            self._presets[name] = b
            b.clicked.connect(lambda _=False, n=name: self.apply_preset(n))
            g3.addWidget(b, 1 + i // 4, i % 4)
        self._reflow_fonts(False)
        self.stack.addWidget(page)
        for w in (self.t1_font, self.t2_font):
            w.currentIndexChanged.connect(self._changed)
        for w in (self.t1_size, self.t1_outline, self.t2_size, self.t2_outline):
            w.valueChanged.connect(self._changed)
        for w in (self.t1_bold, self.t1_italic, self.t1_shadow, self.t2_bold, self.t2_italic, self.t2_glow_on):
            w.toggled.connect(self._changed)
        for w in (self.t1_color, self.t2_color, self.t2_glow_color):
            w.colorChanged.connect(self._changed)
        self.t2_glow.valueChanged.connect(self._glow_moved)

    def _reflow_fonts(self, narrow: bool) -> None:
        g = self._font_grid
        for w in (self.box1, self.box2, self.box3):
            g.removeWidget(w)
        if narrow:
            for i, w in enumerate((self.box1, self.box2, self.box3)):
                g.addWidget(w, i, 0)
        else:
            for i, w in enumerate((self.box1, self.box2, self.box3)):
                g.addWidget(w, 0, i)
            for c, s in ((0, 10), (1, 10), (2, 11)):
                g.setColumnStretch(c, s)

    def _build_effect_page(self) -> None:
        page = QFrame()
        page.setObjectName("tierBox")
        g = QGridLayout(page)
        g.setContentsMargins(14, 12, 14, 12)
        g.setVerticalSpacing(10)
        self.anim = QComboBox()
        for k, lab in CC.ANIMS.items():
            self.anim.addItem(lab, k)
        self.main_words = _spin(1, 8, 3)
        self.main_upper = QCheckBox("Viết HOA chữ Tầng 2")
        self.sub_upper = QCheckBox("Viết HOA chữ Tầng 1")
        self.emph_nums = QCheckBox("Tự nhấn số / giá (299k, 50 %…) khi AI / tự chia thẻ")
        g.addWidget(QLabel("Hiệu ứng chữ Tầng 2"), 0, 0)
        g.addWidget(self.anim, 0, 1)
        g.addWidget(QLabel("Số từ tối đa của chữ lớn (khi tự chia)"), 1, 0)
        g.addWidget(self.main_words, 1, 1)
        g.addWidget(self.main_upper, 2, 0, 1, 2)
        g.addWidget(self.sub_upper, 3, 0, 1, 2)
        g.addWidget(self.emph_nums, 4, 0, 1, 2)
        g.setColumnStretch(1, 1)
        g.setRowStretch(5, 1)
        self.stack.addWidget(page)
        self.anim.currentIndexChanged.connect(self._changed)
        self.main_words.valueChanged.connect(self._changed)
        for w in (self.main_upper, self.sub_upper, self.emph_nums):
            w.toggled.connect(self._changed)

    def _build_pos_page(self) -> None:
        page = QFrame()
        page.setObjectName("tierBox")
        g = QGridLayout(page)
        g.setContentsMargins(14, 12, 14, 12)
        g.setVerticalSpacing(10)
        self.pos_x = _spin(10, 90, 50, 1, " %")
        self.pos_y = _spin(5, 95, 70, 1, " %")
        self.max_w = _spin(40, 100, 86, 1, " %")
        self.pos_y.setToolTip("5 % = sát trên, 95 % = sát dưới (tránh nút TikTok: ≤ 80 %)")
        g.addWidget(QLabel("Vị trí ngang (50 % = giữa)"), 0, 0)
        g.addWidget(self.pos_x, 0, 1)
        g.addWidget(QLabel("Vị trí dọc (5 % trên … 95 % dưới)"), 1, 0)
        g.addWidget(self.pos_y, 1, 1)
        g.addWidget(QLabel("Độ rộng tối đa của chữ"), 2, 0)
        g.addWidget(self.max_w, 2, 1)
        g.setColumnStretch(2, 1)
        g.setRowStretch(3, 1)
        self.stack.addWidget(page)
        for w in (self.pos_x, self.pos_y, self.max_w):
            w.valueChanged.connect(self._changed)

    def _build_bg_page(self) -> None:
        page = QFrame()
        page.setObjectName("tierBox")
        g = QGridLayout(page)
        g.setContentsMargins(14, 12, 14, 12)
        g.setVerticalSpacing(10)
        self.out_color = ColorButton("#0A0A0A", "Màu viền chữ Tầng 2")
        self.t2_shadow = _spin(0, 20, 0, 0.5, " px", 1)
        self.box_on = QCheckBox("Nền hộp màu sau chữ Tầng 2 (kiểu bút dạ, thay phát sáng)")
        self.box_color = ColorButton("#FFD400", "Màu nền hộp")
        g.addWidget(QLabel("Màu viền chữ Tầng 2"), 0, 0)
        g.addWidget(self.out_color, 0, 1)
        g.addWidget(QLabel("Bóng đổ chữ Tầng 2"), 1, 0)
        g.addWidget(self.t2_shadow, 1, 1)
        g.addWidget(self.box_on, 2, 0, 1, 2)
        g.addWidget(QLabel("Màu nền hộp"), 3, 0)
        g.addWidget(self.box_color, 3, 1)
        g.setColumnStretch(2, 1)
        g.setRowStretch(4, 1)
        self.stack.addWidget(page)
        self.out_color.colorChanged.connect(self._changed)
        self.box_color.colorChanged.connect(self._changed)
        self.t2_shadow.valueChanged.connect(self._changed)
        self.box_on.toggled.connect(self._changed)

    # ------------------------------------------------------------------ dữ liệu
    def _glow_moved(self, v: int) -> None:
        self.t2_glow_pct.setText(f"{v} %")
        self._changed()

    def _changed(self, *_a) -> None:
        if self._loading:
            return
        self._sync_preset_check()
        self.styleChanged.emit()

    def _set_combo(self, combo: QComboBox, key: str | None) -> None:
        i = combo.findData(key)
        if i >= 0:
            combo.setCurrentIndex(i)

    def load_style(self, cs: dict) -> None:
        """Hiện kiểu đang dùng của dự án lên các ô (không phát tín hiệu)."""
        self._base = dict(cs)
        f = ST.style_to_fields(cs)
        self._loading = True
        try:
            self._set_combo(self.t1_font, f["t1_font"])
            self._set_combo(self.t2_font, f["t2_font"])
            self.t1_size.setValue(f["t1_size"])
            self.t2_size.setValue(f["t2_size"])
            self.t1_bold.setChecked(f["t1_bold"])
            self.t1_italic.setChecked(f["t1_italic"])
            self.t2_bold.setChecked(f["t2_bold"])
            self.t2_italic.setChecked(f["t2_italic"])
            self.t1_color.set_color(f["t1_color"])
            self.t2_color.set_color(f["t2_color"])
            self.t1_outline.setValue(f["t1_outline"])
            self.t2_outline.setValue(f["t2_outline"])
            self.t1_shadow.setChecked(f["t1_shadow"])
            self.t2_glow_on.setChecked(f["t2_glow_on"])
            self.t2_glow_color.set_color(f["t2_glow_color"])
            self.t2_glow.setValue(f["t2_glow_pct"])
            self.t2_glow_pct.setText(f"{f['t2_glow_pct']} %")
            self._set_combo(self.anim, cs.get("anim") if cs.get("anim") in CC.ANIMS else "pop")
            self.main_words.setValue(int(cs.get("main_words", 3)))
            self.main_upper.setChecked(bool(cs.get("main_upper", True)))
            self.sub_upper.setChecked(bool(cs.get("sub_upper", True)))
            self.emph_nums.setChecked(bool(cs.get("emphasis_numbers", True)))
            self.pos_x.setValue(int(round(float(cs.get("pos_x", 0.5)) * 100)))
            self.pos_y.setValue(int(round(float(cs.get("pos_y", 0.70)) * 100)))
            self.max_w.setValue(int(round(float(cs.get("max_width", 0.86)) * 100)))
            self.out_color.set_color(cs.get("outline_color") or "#0A0A0A")
            self.t2_shadow.setValue(float(cs.get("shadow", 0)))
            self.box_on.setChecked(bool(cs.get("box", False)))
            self.box_color.set_color(cs.get("box_color") or "#FFD400")
        finally:
            self._loading = False
        self._sync_preset_check()

    def fields(self) -> dict:
        return {"t1_font": self.t1_font.currentData(), "t1_size": self.t1_size.value(), "t1_bold": self.t1_bold.isChecked(),
                "t1_italic": self.t1_italic.isChecked(), "t1_color": self.t1_color.color(),
                "t1_outline": self.t1_outline.value(), "t1_shadow": self.t1_shadow.isChecked(),
                "t2_font": self.t2_font.currentData(), "t2_size": self.t2_size.value(), "t2_bold": self.t2_bold.isChecked(),
                "t2_italic": self.t2_italic.isChecked(), "t2_color": self.t2_color.color(),
                "t2_outline": self.t2_outline.value(), "t2_glow_on": self.t2_glow_on.isChecked(),
                "t2_glow_color": self.t2_glow_color.color(), "t2_glow_pct": self.t2_glow.value()}

    def full_patch(self) -> dict:
        p = ST.fields_to_style(self.fields())
        p.update(anim=self.anim.currentData(), main_words=self.main_words.value(), main_upper=self.main_upper.isChecked(),
                 sub_upper=self.sub_upper.isChecked(), emphasis_numbers=self.emph_nums.isChecked(),
                 pos_x=round(self.pos_x.value() / 100.0, 4), pos_y=round(self.pos_y.value() / 100.0, 4),
                 max_width=round(self.max_w.value() / 100.0, 4), outline_color=self.out_color.color(),
                 shadow=float(self.t2_shadow.value()), box=self.box_on.isChecked(), box_color=self.box_color.color())
        return p

    def pending_style(self) -> dict:
        """Kiểu của dự án + phần đang chỉnh (để vẽ xem trước ngay)."""
        return dict(self._base, **self.full_patch())

    def diff_patch(self) -> dict:
        """Chỉ các khóa khác với kiểu hiện tại của dự án (không đánh dấu vị trí tự chỉnh nếu không đổi vị trí)."""
        out = {}
        defaults = {"sub_bold": False, "sub_italic": False, "main_bold": False, "main_italic": False, "sub_outline": 2.5,
                    "sub_shadow": True, "shadow": 0.0, "box": False, "max_width": 0.86, "sub_upper": True,
                    "main_upper": True, "emphasis_numbers": True, "main_words": 3, "pos_x": 0.5, "pos_y": 0.70}
        for k, v in self.full_patch().items():
            cur = self._base.get(k, defaults.get(k))
            same = (abs(float(v) - float(cur)) < 1e-6) if isinstance(v, (int, float)) and not isinstance(v, bool) \
                and isinstance(cur, (int, float)) and not isinstance(cur, bool) else (v == cur)
            if not same:
                out[k] = v
        return out

    # ------------------------------------------------------------------ mẫu nhanh
    def apply_preset(self, name: str) -> None:
        st = ST.QUICK_STYLES.get(name)
        if not st:
            return
        self._loading = True
        try:
            self.t2_color.set_color(st["highlight"])
            self.t2_glow_color.set_color(st["glow_color"])
            g = float(st["glow"])
            self.t2_glow_on.setChecked(g > 0)
            self.t2_glow.setValue(int(round(g * 100)) if g > 0 else self.t2_glow.value())
            self.t2_glow_pct.setText(f"{self.t2_glow.value()} %")
            self.t2_outline.setValue(float(st["outline"]))
            self.out_color.set_color(st["outline_color"])
        finally:
            self._loading = False
        self.styleChanged.emit()
        b = self._presets.get(name)
        if b is not None:
            b.setChecked(True)

    def _sync_preset_check(self) -> None:
        cur = (self.t2_color.color(), self.t2_glow_color.color(), self.t2_glow_on.isChecked(),
               self.t2_glow.value() if self.t2_glow_on.isChecked() else 0, round(self.t2_outline.value(), 1))
        hit = None
        for name, st in ST.QUICK_STYLES.items():
            g = float(st["glow"])
            if (st["highlight"].upper(), st["glow_color"].upper(), g > 0, int(round(g * 100)) if g > 0 else 0,
                    round(float(st["outline"]), 1)) == cur:
                hit = name
                break
        self._pgrp.setExclusive(False)
        for n, b in self._presets.items():
            b.setChecked(n == hit)
        self._pgrp.setExclusive(True)

    # ------------------------------------------------------------------ bố cục co giãn
    def minimumSizeHint(self):
        h = super().minimumSizeHint()
        return QSize(min(h.width(), 360), h.height())          # cho phép co hẹp: tự xếp dọc khi < NARROW

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._reflow_fonts(self.width() < NARROW)
