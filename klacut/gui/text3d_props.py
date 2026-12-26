"""Bảng THUỘC TÍNH chữ 3D (hiện khi chọn 1 chữ 3D). Mỗi lần chỉnh -> gộp ~0,3 s -> 1 lệnh text3d_set (1 bước Hoàn tác);
khung Chương trình vẽ lại ngay từ thông số gốc. Mỗi nhóm có nút "Khôi phục" về giá trị của mẫu đang dùng."""
from __future__ import annotations

import copy
from pathlib import Path

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDoubleSpinBox, QFormLayout, QFrame, QHBoxLayout, QInputDialog,
                               QLabel, QPlainTextEdit, QPushButton, QScrollArea, QSpinBox, QVBoxLayout, QWidget)

from .. import text3d as T3
from .. import text3d_clip as TC
from .. import text3d_presets as PR
from .subtitle_panel.style_panel import ColorButton

MATS = [("metal", "Kim loại"), ("chrome", "Chrome gương"), ("gloss", "Sơn bóng"), ("glass", "Kính trong"),
        ("crystal", "Pha lê"), ("diamond", "Kim cương"), ("carbon", "Carbon"), ("brushed", "Kim loại xước"),
        ("holo", "Hologram"), ("tube", "Neon ống"), ("wave", "Lớp sóng"), ("flat", "Tối giản")]
ALIGNS = [("left", "Trái"), ("center", "Giữa"), ("right", "Phải")]

# (nhóm, đường dẫn khóa, nhãn, kiểu, min, max, hệ số hiển thị, hậu tố)
NUM = [
    ("text", "weight", "Độ đậm", 100, 900, 1, ""),
    ("text", "italic", "In nghiêng / góc nghiêng", 0, 40, 100, " %"),
    ("text", "letter_spacing", "Khoảng cách ký tự", -10, 60, 100, " %"),
    ("text", "line_spacing", "Khoảng cách dòng", 70, 220, 100, " %"),
    ("mat", "face_angle", "Góc gradient", 0, 360, 1, "°"),
    ("mat", "depth", "Độ sâu 3D", 0, 40, 100, " %"),
    ("mat", "extrude_angle", "Hướng đùn khối", 0, 360, 1, "°"),
    ("mat", "bevel", "Độ vát cạnh", 0, 12, 100, " %"),
    ("mat", "gloss", "Độ bóng bề mặt", 0, 100, 100, " %"),
    ("mat", "reflect", "Độ phản chiếu", 0, 100, 100, " %"),
    ("mat", "rough", "Độ nhám", 0, 100, 100, " %"),
    ("mat", "light", "Cường độ ánh sáng", 0, 200, 100, " %"),
    ("mat", "light_angle", "Hướng ánh sáng", 0, 360, 1, "°"),
    ("mat", "mat_alpha", "Độ trong suốt vật liệu (đục)", 0, 100, 100, " %"),
    ("edge", "outline.width", "Độ dày viền", 0, 10, 1000, " ‰"),
    ("edge", "shadow.dist", "Khoảng cách bóng", 0, 40, 100, " %"),
    ("edge", "shadow.angle", "Góc bóng", 0, 360, 1, "°"),
    ("edge", "shadow.blur", "Độ mờ bóng", 0, 30, 100, " %"),
    ("edge", "shadow.alpha", "Độ đậm bóng", 0, 100, 100, " %"),
    ("edge", "glow.amount", "Cường độ phát sáng", 0, 150, 100, " %"),
    ("edge", "glow.radius", "Bán kính phát sáng", 1, 40, 100, " %"),
]
COLORS = [("mat", "light_color", "Màu ánh sáng"), ("edge", "outline.color", "Màu viền"),
          ("edge", "shadow.color", "Màu bóng"), ("edge", "glow.color", "Màu phát sáng")]
BOOLS = [("edge", "outline.on", "Bật viền"), ("edge", "shadow.on", "Bật bóng đổ")]
GROUP_KEYS = {
    "text": ["font", "weight", "italic", "letter_spacing", "line_spacing", "align"],
    "mat": ["mat", "face", "env", "face_angle", "side", "depth", "extrude_angle", "bevel", "gloss", "reflect", "rough",
            "light", "light_angle", "light_color", "mat_alpha", "side_alpha", "tube", "rim", "sparkle", "sweep", "swoosh"],
    "edge": ["outline", "shadow", "glow"],
}


def _get(d: dict, path: str):
    for k in path.split("."):
        d = (d or {}).get(k) if isinstance(d, dict) else None
    return d


def _put(d: dict, path: str, v) -> None:
    ks = path.split(".")
    for k in ks[:-1]:
        d = d.setdefault(k, {})
    d[ks[-1]] = v


def font_files() -> list[tuple[str, str]]:
    """(nhãn, đường dẫn): Montserrat đóng gói + font .ttf/.otf của Windows."""
    out = [("Montserrat (mặc định, đủ tiếng Việt)", "")]
    seen = set()
    for d in (T3.FONT_DIR, Path(r"C:\Windows\Fonts")):
        if not d.is_dir():
            continue
        for f in sorted(d.iterdir()):
            if f.suffix.lower() in (".ttf", ".otf") and f.name.lower() not in seen and "montserrat" not in f.name.lower():
                seen.add(f.name.lower())
                out.append((f.stem, str(f)))
    return out[:400]


class _Swatch(ColorButton):
    """Ô màu gọn (bảng Thuộc tính hẹp): chỉ hiện màu, mã màu ở chú thích."""

    def __init__(self, color: str, title: str):
        super().__init__(color, title)
        self.setMinimumWidth(34)
        self.setFixedHeight(24)

    def set_color(self, color: str, emit: bool = False) -> None:
        super().set_color(color, emit)
        self.setText("")
        self.setToolTip(f"{getattr(self, '_c', color)} — nhấp để đổi màu")


class Text3DProps(QWidget):
    changed = Signal(dict)              # tham số text3d_set (không có "clip")
    presetChosen = Signal(str)          # đổi mẫu (giữ nội dung / vị trí / kích thước / xoay / thời lượng)
    savePreset = Signal(str)            # lưu vào Mẫu của tôi
    kfAction = Signal(dict)             # tham số text3d_kf (không có "clip")
    seekTo = Signal(float)              # nhảy đầu phát tới keyframe (giây trên timeline)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.c: dict | None = None
        self.t_rel = 0.0                # đầu phát, giây tính từ đầu clip
        self.W, self.H = 1080, 1920
        self._loading = False
        self._pending: dict = {}
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(300)
        self._timer.timeout.connect(self._flush)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        sa = QScrollArea()
        sa.setWidgetResizable(True)
        sa.setFrameShape(QFrame.Shape.NoFrame)
        sa.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)   # cột Thuộc tính hẹp: xuống dòng, không tràn ngang
        body = QWidget()
        self.body = body
        self.v = QVBoxLayout(body)
        self.v.setContentsMargins(8, 6, 8, 10)
        self.v.setSpacing(8)
        sa.setWidget(body)
        outer.addWidget(sa)
        self.nums: dict[str, tuple] = {}
        self.colors: dict[str, ColorButton] = {}
        self.bools: dict[str, QCheckBox] = {}
        self._build()

    # ------------------------------------------------------------------ dựng
    def _group(self, title: str, gid: str | None) -> QFormLayout:
        box = QFrame()
        box.setObjectName("card")
        lay = QVBoxLayout(box)
        lay.setContentsMargins(10, 6, 10, 8)
        head = QHBoxLayout()
        lab = QLabel(title)
        lab.setObjectName("section")
        head.addWidget(lab)
        head.addStretch(1)
        if gid:
            b = QPushButton("↺")
            b.setToolTip("Khôi phục: đưa nhóm này về giá trị của mẫu đang dùng")
            b.setFixedWidth(30)
            b.clicked.connect(lambda _=False, g=gid: self.reset_group(g))
            head.addWidget(b)
        lay.addLayout(head)
        f = QFormLayout()
        f.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        f.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)           # hẹp: nhãn nằm trên ô
        lay.addLayout(f)
        self.v.addWidget(box)
        return f

    def _spin(self, lo, hi, suffix="", dec=0, step=1.0):
        s = QDoubleSpinBox() if dec else QSpinBox()
        s.setRange(lo, hi)
        if dec:
            s.setDecimals(dec)
            s.setSingleStep(step)
        s.setSuffix(suffix)
        s.setKeyboardTracking(False)
        s.setMinimumWidth(70)
        return s

    def _build(self) -> None:
        # ---- mẫu
        f = self._group("Mẫu chữ 3D", None)
        self.preset = QComboBox()
        for pid in PR.ORDER:
            self.preset.addItem(f"{pid[1:]}. {PR.name(pid)}", pid)
        self.preset.activated.connect(lambda _i: self.presetChosen.emit(self.preset.currentData()))
        self.preset.setToolTip("Đổi mẫu: giữ nguyên nội dung, vị trí, kích thước, góc xoay, thời lượng")
        b_save = QPushButton("Lưu vào Mẫu của tôi…")
        b_save.clicked.connect(self._ask_save)
        f.addRow("Mẫu", self.preset)
        f.addRow("", b_save)
        self.anim = QComboBox()
        for k, lab in TC.ANIMS.items():
            self.anim.addItem(lab, k)
        self.anim.activated.connect(lambda _i: self._emit_top("anim", self.anim.currentData()))
        f.addRow("Xuất hiện", self.anim)
        from .. import text3d_anim as TA
        self.fx_boxes: dict[str, QCheckBox] = {}
        for k, lab in TA.FX.items():
            cb = QCheckBox(lab)
            cb.setToolTip("Hiệu ứng chạy suốt clip, bật / tắt độc lập, không bắt buộc khi chọn mẫu")
            cb.toggled.connect(lambda _on: self._emit_top("fx", [k2 for k2, b in self.fx_boxes.items() if b.isChecked()]))
            self.fx_boxes[k] = cb
            f.addRow("", cb)
        # ---- keyframe
        f = self._group("Keyframe (chuyển động theo thời gian)", None)
        self.kf_prop = QComboBox()
        for k, lab in TA.PROP_LABELS.items():
            self.kf_prop.addItem(lab, k)
        self.kf_prop.currentIndexChanged.connect(lambda _i: self._show_keys())
        f.addRow("Thuộc tính", self.kf_prop)
        self.kf_ease = QComboBox()
        self.kf_ease.addItem("Đều (tuyến tính)", "linear")
        self.kf_ease.addItem("Mượt (chậm–nhanh–chậm)", "ease")
        f.addRow("Kiểu chuyển", self.kf_ease)
        b_add = QPushButton("◆ Đặt keyframe tại đầu phát")
        b_add.setObjectName("primary")
        b_add.clicked.connect(lambda: self.kfAction.emit({"prop": self.kf_prop.currentData(), "at": self.t_rel,
                                                          "ease": self.kf_ease.currentData()}))
        f.addRow("", b_add)
        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        b_prev, b_next = QPushButton("◀ Trước"), QPushButton("Sau ▶")
        b_prev.clicked.connect(lambda: self._jump(-1))
        b_next.clicked.connect(lambda: self._jump(1))
        row.addWidget(b_prev)
        row.addWidget(b_next)
        rw = QWidget()
        rw.setLayout(row)
        f.addRow("Tới keyframe", rw)
        b_del = QPushButton("Xóa keyframe tại đầu phát")
        b_del.clicked.connect(lambda: self.kfAction.emit({"prop": self.kf_prop.currentData(), "at": self.t_rel,
                                                          "remove": True}))
        b_all = QPushButton("Xóa mọi keyframe")
        b_all.clicked.connect(lambda: self.kfAction.emit({"prop": "all", "remove": True}))
        f.addRow("", b_del)
        f.addRow("", b_all)
        self.kf_info = QLabel("Chưa có keyframe")
        self.kf_info.setObjectName("hint")
        f.addRow("", self.kf_info)
        # ---- nội dung
        f = self._group("Nội dung văn bản", "text")
        self.text = QPlainTextEdit()
        self.text.setFixedHeight(54)
        self.text.setPlaceholderText("Nội dung (Enter xuống dòng)")
        self._text_timer = QTimer(self)
        self._text_timer.setSingleShot(True)
        self._text_timer.setInterval(600)
        self._text_timer.timeout.connect(self._text_done)
        self.text.textChanged.connect(lambda: None if self._loading else self._text_timer.start())
        f.addRow("Nội dung", self.text)
        self.font = QComboBox()
        self.font.setMaxVisibleItems(18)
        for lab, path in font_files():
            self.font.addItem(lab, path)
        self.font.activated.connect(lambda _i: self._emit_param("font", self.font.currentData() or None))
        f.addRow("Font chữ", self.font)
        self.size = self._spin(0.5, 80, " %", 2, 0.25)
        self.size.setToolTip("Cỡ chữ = % chiều cao khung hình")
        self.size.valueChanged.connect(lambda v: self._emit_tf("h", v / 100.0))
        f.addRow("Cỡ chữ", self.size)
        self._num_rows(f, "text")
        self.align = QComboBox()
        for k, lab in ALIGNS:
            self.align.addItem(lab, k)
        self.align.activated.connect(lambda _i: self._emit_param("align", self.align.currentData()))
        f.addRow("Căn lề", self.align)
        # ---- biến đổi
        f = self._group("Biến đổi", "tf")
        self.tx = self._spin(-50, 150, " %", 2, 0.5)
        self.ty = self._spin(-50, 150, " %", 2, 0.5)
        self.tx.valueChanged.connect(lambda v: self._emit_tf("x", v / 100.0))
        self.ty.valueChanged.connect(lambda v: self._emit_tf("y", v / 100.0))
        f.addRow("Vị trí X", self.tx)
        f.addRow("Vị trí Y", self.ty)
        self.scale = self._spin(5, 2000, " %")
        self.scale.valueChanged.connect(self._scale_all)
        f.addRow("Scale tổng thể", self.scale)
        self.sx = self._spin(5, 2000, " %")
        self.sy = self._spin(5, 2000, " %")
        self.lock = QCheckBox("Khóa tỷ lệ")
        self.lock.setChecked(True)
        self.sx.valueChanged.connect(lambda v: self._scale_axis("sx", v))
        self.sy.valueChanged.connect(lambda v: self._scale_axis("sy", v))
        f.addRow("Scale X", self.sx)
        f.addRow("Scale Y", self.sy)
        f.addRow("", self.lock)
        self.size_lbl = QLabel("—")
        self.size_lbl.setObjectName("hint")
        f.addRow("Rộng × cao", self.size_lbl)
        self.rot = self._spin(-360, 360, "°", 1, 1.0)
        self.rot.valueChanged.connect(lambda v: self._emit_tf("rot", v))
        f.addRow("Góc xoay", self.rot)
        anchor = QLabel("Tâm chữ")
        anchor.setObjectName("hint")
        anchor.setToolTip("Chữ 3D xoay và co giãn quanh tâm (Alt khi kéo góc = co giãn từ tâm)")
        f.addRow("Điểm neo", anchor)
        self.op = self._spin(0, 100, " %")
        self.op.valueChanged.connect(lambda v: self._emit_tf("opacity", v / 100.0))
        f.addRow("Độ trong suốt", self.op)
        # ---- chất liệu
        f = self._group("Chất liệu 3D", "mat")
        self.mat = QComboBox()
        for k, lab in MATS:
            self.mat.addItem(lab, k)
        self.mat.activated.connect(lambda _i: self._emit_param("mat", self.mat.currentData()))
        f.addRow("Chất liệu", self.mat)
        self.face_btns = [_Swatch("#FFFFFF", "Màu mặt chữ") for _ in range(4)]
        fr = QHBoxLayout()
        for b in self.face_btns:
            b.colorChanged.connect(lambda _c: self._face_changed())
            fr.addWidget(b)
        fw = QWidget()
        fw.setLayout(fr)
        fr.setContentsMargins(0, 0, 0, 0)
        f.addRow("Màu mặt / gradient", fw)
        self.side_btns = [_Swatch("#555555", "Màu cạnh chữ") for _ in range(2)]
        sr = QHBoxLayout()
        sr.setContentsMargins(0, 0, 0, 0)
        for b in self.side_btns:
            b.colorChanged.connect(lambda _c: self._emit_param("side", [x.color() for x in self.side_btns]))
            sr.addWidget(b)
        sw = QWidget()
        sw.setLayout(sr)
        f.addRow("Màu cạnh chữ", sw)
        self._num_rows(f, "mat")
        self._color_rows(f, "mat")
        # ---- viền & bóng
        f = self._group("Viền và bóng đổ", "edge")
        for g, path, lab in BOOLS:
            cb = QCheckBox(lab)
            cb.toggled.connect(lambda on, pth=path: self._emit_param(pth, bool(on)))
            self.bools[path] = cb
            f.addRow("", cb)
        self._num_rows(f, "edge")
        self._color_rows(f, "edge")
        self.v.addStretch(1)
        from PySide6.QtWidgets import QSizePolicy
        for cb in self.findChildren(QComboBox):          # ô chọn không tự nới theo tên dài nhất (vd. ~400 font Windows)
            cb.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
            cb.setMinimumContentsLength(8)
            cb.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.body.setMinimumWidth(1)                     # cột hẹp: bảng co theo cột, nhãn tự xuống dòng
        for lab in self.findChildren(QLabel):
            lab.setWordWrap(True)

    def _num_rows(self, f: QFormLayout, grp: str) -> None:
        for g, path, lab, lo, hi, k, suf in NUM:
            if g != grp:
                continue
            s = self._spin(lo, hi, suf, 1 if k > 1 else 0, 1.0)
            s.valueChanged.connect(lambda val, pth=path, kk=k: self._emit_param(
                pth, int(val) if pth == "weight" else float(val) / kk))
            self.nums[path] = (s, k)
            f.addRow(lab, s)

    def _color_rows(self, f: QFormLayout, grp: str) -> None:
        for g, path, lab in COLORS:
            if g != grp:
                continue
            b = _Swatch("#FFFFFF", lab)
            b.colorChanged.connect(lambda col, pth=path: self._emit_param(pth, col))
            self.colors[path] = b
            f.addRow(lab, b)

    # ------------------------------------------------------------------ nạp
    def load(self, c: dict, W: int, H: int, t_rel: float | None = None) -> None:
        from .. import text3d_anim as TA
        self.c, self.W, self.H = copy.deepcopy(c), int(W), int(H)
        if t_rel is not None:
            self.t_rel = max(0.0, float(t_rel))
        self._loading = True
        try:
            eff = TA.state_at(c, self.t_rel, with_fx=False) if c.get("kf") else c    # giá trị TẠI ĐẦU PHÁT
            p = T3.merge(T3.DEFAULTS, eff.get("t3d") or {})
            tf = TC.tf_of(eff)
            for k, cb in self.fx_boxes.items():
                cb.setChecked(k in (c.get("fx") or []))
            i = self.preset.findData(p.get("preset"))
            self.preset.setCurrentIndex(max(0, i))
            self.anim.setCurrentIndex(max(0, self.anim.findData(c.get("anim") or "none")))
            if not self.text.hasFocus():
                self.text.setPlainText(p.get("text") or "")
            fi = self.font.findData(p.get("font") or "")
            self.font.setCurrentIndex(max(0, fi))
            self.size.setValue(float(tf["h"]) * 100)
            self.align.setCurrentIndex(max(0, self.align.findData(p.get("align") or "center")))
            self.tx.setValue(float(tf["x"]) * 100)
            self.ty.setValue(float(tf["y"]) * 100)
            self.sx.setValue(round(float(tf["sx"]) * 100))
            self.sy.setValue(round(float(tf["sy"]) * 100))
            self.scale.setValue(round(max(float(tf["sx"]), float(tf["sy"])) * 100))
            self.rot.setValue(float(tf["rot"]))
            self.op.setValue(round(float(tf["opacity"]) * 100))
            try:
                b = TC.box(c, self.W, self.H)
                self.size_lbl.setText(f"{b['w']:.0f} × {b['h']:.0f} px")
            except Exception:  # noqa: BLE001
                self.size_lbl.setText("—")
            self.mat.setCurrentIndex(max(0, self.mat.findData(p.get("mat"))))
            faces = self._face_colors(p)
            for k, b in enumerate(self.face_btns):
                b.setVisible(k < len(faces) or k < 2)
                b.set_color(faces[k] if k < len(faces) else faces[-1])
            side = list(p.get("side") or ["#555555", "#222222"])
            for k, b in enumerate(self.side_btns):
                b.set_color(side[min(k, len(side) - 1)])
            for path, (s, k) in self.nums.items():
                v = _get(p, path)
                if v is not None:
                    s.setValue(float(v) * k if k != 1 else float(v))
            for path, b in self.colors.items():
                v = _get(p, path) or (_get(p, "side") or ["#000000"])[-1]
                b.set_color(v)
            for path, cb in self.bools.items():
                cb.setChecked(bool(_get(p, path)))
            self._show_keys()
        finally:
            self._loading = False

    def _show_keys(self) -> None:
        from .. import text3d_anim as TA
        if self.c is None:
            return
        allk = TA.key_times(self.c)
        prop = self.kf_prop.currentData()
        keys = (self.c.get("kf") or {}).get(prop) or []
        for i in range(self.kf_prop.count()):
            pk = self.kf_prop.itemData(i)
            n = len((self.c.get("kf") or {}).get(pk) or [])
            self.kf_prop.setItemText(i, TA.PROP_LABELS[pk] + (f"  ◆{n}" if n else ""))
        if not allk:
            self.kf_info.setText("Chưa có keyframe. Đặt keyframe ở 2 thời điểm với giá trị khác nhau để chữ chuyển động.")
            return
        here = [k for k in keys if abs(k[0] - self.t_rel) <= 1.0 / 60]
        self.kf_info.setText(f"{TA.PROP_LABELS[prop]}: " + (", ".join(f"{k[0]:.2f}s" for k in keys) or "không có")
                             + ("  ·  ◆ có keyframe tại đầu phát" if here else "")
                             + f"\nTổng: {sum(len(v) for v in (self.c.get('kf') or {}).values())} keyframe")

    def _jump(self, direction: int) -> None:
        from .. import text3d_anim as TA
        if self.c is None:
            return
        ts = TA.key_times(self.c)
        cand = [t for t in ts if (t > self.t_rel + 1e-3 if direction > 0 else t < self.t_rel - 1e-3)]
        if cand:
            t = min(cand) if direction > 0 else max(cand)
            self.seekTo.emit(float(self.c["start"]) + t)

    @staticmethod
    def _face_colors(p: dict) -> list[str]:
        if p.get("env") and p.get("mat") in ("metal", "chrome", "brushed", "crystal", "diamond"):
            e = p["env"]
            return [e[1], e[2], e[5]]                     # sáng / giữa / tối của dải môi trường
        return list(p.get("face") or ["#FFFFFF"])[:4]

    # ------------------------------------------------------------------ phát lệnh (gộp ~0,3 s)
    def _queue(self, args: dict) -> None:
        if self._loading or self.c is None:
            return
        for k, v in args.items():
            if k == "params":
                pp = self._pending.setdefault("params", {})
                for pk, pv in v.items():
                    if isinstance(pv, dict) and isinstance(pp.get(pk), dict):
                        pp[pk].update(pv)
                    else:
                        pp[pk] = pv
            else:
                self._pending[k] = v
        self._timer.start()

    def _emit_param(self, path: str, value) -> None:
        d: dict = {}
        _put(d, path, value)
        self._queue({"params": d})

    def _emit_tf(self, key: str, value: float) -> None:
        self._queue({key: float(value)})

    def _emit_top(self, key: str, value) -> None:
        self._queue({key: value})

    def _flush(self) -> None:
        if self._pending and self.c is not None:
            args, self._pending = self._pending, {}
            self.changed.emit(args)

    def flush_now(self) -> None:
        self._timer.stop()
        self._text_timer.stop()
        if not self._loading and self.c is not None:
            t = self.text.toPlainText()
            if t.strip() and t != (self.c.get("t3d") or {}).get("text"):
                self._pending["text"] = t
        self._flush()

    def _text_done(self) -> None:
        t = self.text.toPlainText()
        if self.c is not None and t.strip() and t != (self.c.get("t3d") or {}).get("text"):
            self._queue({"text": t})

    def _scale_all(self, v: int) -> None:
        if self._loading:
            return
        sx, sy = self.sx.value(), self.sy.value()
        m = max(sx, sy, 1)
        self._loading = True
        self.sx.setValue(round(sx * v / m))
        self.sy.setValue(round(sy * v / m))
        self._loading = False
        self._queue({"sx": self.sx.value() / 100.0, "sy": self.sy.value() / 100.0})

    def _scale_axis(self, key: str, v: int) -> None:
        if self._loading:
            return
        if self.lock.isChecked():
            other = self.sy if key == "sx" else self.sx
            cur = (self.sx if key == "sx" else self.sy)
            tf = TC.tf_of(self.c or {})
            old = float(tf[key]) * 100 or 100
            self._loading = True
            other.setValue(round(other.value() * v / old))
            self.scale.setValue(max(self.sx.value(), self.sy.value()))
            self._loading = False
            self._queue({"sx": self.sx.value() / 100.0, "sy": self.sy.value() / 100.0})
            return
        self._queue({key: v / 100.0})

    def _face_changed(self) -> None:
        if self._loading or self.c is None:
            return
        cols = [b.color() for b in self.face_btns if b.isVisible()]
        p = T3.merge(T3.DEFAULTS, self.c.get("t3d") or {})
        if p.get("env") and p.get("mat") in ("metal", "chrome", "brushed", "crystal", "diamond"):
            self._queue({"params": {"env": T3.metal_env(cols[0], cols[1], cols[-1]), "face": cols}})
        else:
            self._queue({"params": {"face": cols}})

    # ------------------------------------------------------------------ khôi phục / lưu mẫu
    def reset_group(self, gid: str) -> None:
        if self.c is None:
            return
        if gid == "tf":
            self._queue({"sx": 1.0, "sy": 1.0, "rot": 0.0, "opacity": 1.0})
            return
        pid = (self.c.get("t3d") or {}).get("preset") or "t01"
        base = PR.resolve(pid) if pid in PR.PRESETS else T3.merge(T3.DEFAULTS, {})
        self._queue({"params": {k: copy.deepcopy(base.get(k)) for k in GROUP_KEYS[gid]}})

    def _ask_save(self) -> None:
        if self.c is None:
            return
        name, ok = QInputDialog.getText(self, "Mẫu của tôi", "Tên mẫu:", text=f"{(self.c.get('t3d') or {}).get('text', '')} 3D")
        if ok and name.strip():
            self.flush_now()
            self.savePreset.emit(name.strip())
