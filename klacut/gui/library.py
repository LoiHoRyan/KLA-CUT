"""Thư viện hiệu ứng dạng ô bấm: chữ & đồ họa, chữ 3D, hiệu ứng hạt, sticker, kiểu phụ đề, âm thanh."""
from __future__ import annotations

import json

from PySide6.QtCore import QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFont, QIcon, QLinearGradient, QPainter, QPen, QPixmap
from PySide6.QtWidgets import QLabel, QListWidget, QListWidgetItem, QTabWidget, QVBoxLayout, QWidget

from . import theme as T

MG_LABELS = {
    "lower_third": ("Thanh tên", "▬ Tên"), "title_pop": ("Tiêu đề nảy", "TITLE"), "callout": ("Chú thích", "◉—"),
    "price_tag": ("Thẻ giá", "299K"), "rating": ("Chấm sao", "★★★★"), "bullets": ("Ưu / nhược", "✓ ✓ ✓"),
    "badge": ("Huy hiệu", "-30%"), "highlight_box": ("Khung nhấn", "[ ]"), "arrow": ("Mũi tên", "➜"),
    "progress_bar": ("Tiến trình", "━━━─"), "flash": ("Chớp sáng", "⚡"), "kinetic": ("Chữ động", "A B C"),
    "glitch": ("Glitch", "GL1TCH"), "typewriter": ("Gõ chữ", "Aa▌"), "logo_reveal": ("Logo kết", "LOGO"),
    "hud_frame": ("Khung REC", "● REC"), "chapter": ("Chương", "01 |"), "scribble": ("Nét vẽ tay", "✎ ◯"),
    "counter": ("Bộ đếm", "2.3M"),
    "editorial": ("Chữ tạp chí", "Aa/aa"), "explainer": ("Slide nền tối", "▦ Aa"), "bignum": ("Số khổng lồ", "-7%"),
    "data_table": ("Bảng số liệu", "▤ +1.5%"), "icon": ("Icon nét", "⊘ ▢ $"),
}
FX_LABELS = {"sparkle": "Lấp lánh", "dust": "Bụi sáng", "bokeh": "Bokeh", "rays": "Tia nắng", "petals": "Cánh hoa",
             "snow": "Tuyết", "rain": "Mưa", "confetti": "Giấy màu", "lightleak": "Light leak"}
FX_GLYPH = {"sparkle": "✦ ✧", "dust": "· ∙ ·", "bokeh": "◯ ◌", "rays": "⟋⟋", "petals": "❀", "snow": "❄", "rain": "╱╱╱",
            "confetti": "▪ ▫ ▪", "lightleak": "☀"}
TEXTART = {"gold": ("Vàng 3D", ["#FFF4C2", "#E8B53A", "#9A6508"]), "silver": ("Bạc", ["#FFFFFF", "#B8C2CC", "#5F6A75"]),
           "red": ("Đỏ", ["#FFB3A8", "#E8261B", "#8A0B0B"]), "neon": ("Neon", ["#E9FFFF", "#00D9FF", "#0077B6"]),
           "green": ("Xanh lá", ["#E8FFE9", "#25C53A", "#0B6E1B"])}
STICKERS = [("sốc", "🤯"), ("lửa", "🔥"), ("tiền", "💰"), ("like", "👍"), ("mê", "😍"), ("cười", "😂"), ("wow", "😮"),
            ("tiệc", "🎉"), ("quà", "🎁"), ("mắt", "👀"), ("sao", "⭐"), ("lấp_lánh", "✨"), ("100", "💯"), ("tên_lửa", "🚀"),
            ("vỗ_tay", "👏"), ("suy_nghĩ", "🤔"), ("ngầu", "😎"), ("khóc", "😭"), ("chỉ_xuống", "👇"), ("đúng", "✅"),
            ("sai", "❌"), ("giỏ_hàng", "🛒"), ("cúp", "🏆"), ("cầu_lông", "🏸")]

CAT_COLORS = {"mg": ("#3A2B4F", "#5E3E86"), "textart": ("#3D3018", "#7A5A1E"), "fx": ("#1F2E4A", "#2F4F86"),
              "sticker": ("#2A2E35", "#3A404A"), "captions": ("#2B2340", "#4A3A7A"), "sfx": ("#1D3A2E", "#2E6B4E")}


_QFAM: dict[str, str] = {}


def preset_qfont(key: str | None, size: float, black: bool = True) -> QFont:
    """QFont đúng font của mẫu phụ đề (vd. SVN-Gilroy Black) để ô xem trước giống chữ trong video; chưa cài thì
    dùng font giao diện nét Black."""
    fam = None
    if key:
        if key not in _QFAM:
            _QFAM[key] = ""
            try:
                from ..fonts import resolve
                r = resolve(key)
                if r.get("path"):
                    from PySide6.QtGui import QFontDatabase
                    fid = QFontDatabase.addApplicationFont(r["path"])
                    fams = QFontDatabase.applicationFontFamilies(fid) if fid >= 0 else []
                    _QFAM[key] = fams[0] if fams else ""
            except (ImportError, OSError) as e:
                print(f"[KLACUT] Không nạp được font {key} cho ô xem trước: {e}")
        fam = _QFAM[key] or None
    f = QFont(fam or T.FONT_UI)
    f.setPointSizeF(size)
    if not fam and black:
        f.setWeight(QFont.Weight.Black)
    return f


def _tile(cat: str, glyph: str, colors: list[str] | None = None, emoji: bool = False, sample: str | None = None,
          font_key: str | None = None) -> QIcon:
    pm = QPixmap(176, 120)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setRenderHint(QPainter.RenderHint.TextAntialiasing)
    c0, c1 = CAT_COLORS.get(cat, ("#24262B", "#33363C"))
    g = QLinearGradient(0, 0, 176, 120)
    g.setColorAt(0, QColor(c1)); g.setColorAt(1, QColor(c0))
    p.setBrush(g); p.setPen(QPen(QColor("#3A3D44"), 2))
    p.drawRoundedRect(QRectF(2, 2, 172, 116), 14, 14)
    if emoji:
        f = QFont("Segoe UI Emoji"); f.setPointSize(40)
        p.setFont(f); p.setPen(QColor("white"))
        p.drawText(QRectF(0, 0, 176, 120), Qt.AlignmentFlag.AlignCenter, glyph)
    elif colors:            # chữ 3D: gradient + viền + khối
        f = QFont("Arial Black"); f.setPointSize(30); f.setBold(True)
        p.setFont(f)
        from PySide6.QtGui import QPainterPath
        path = QPainterPath()
        fm = p.fontMetrics()
        w = fm.horizontalAdvance(glyph)
        path.addText((176 - w) / 2, 76, f, glyph)
        p.translate(0, 6); p.fillPath(path, QColor(colors[2]).darker(160)); p.translate(0, -6)
        gr = QLinearGradient(0, 40, 0, 80)
        for k, c in enumerate(colors):
            gr.setColorAt(k / (len(colors) - 1), QColor(c))
        p.setPen(QPen(QColor(colors[2]).darker(220), 4)); p.drawPath(path)
        p.fillPath(path, gr)
    else:
        f = QFont(T.FONT_UI); f.setPointSize(22 if len(glyph) <= 5 else 17); f.setBold(True)
        p.setFont(f)
        if sample:      # kiểu phụ đề: chữ trắng + từ nhấn màu — vẽ bằng đúng font của mẫu
            if font_key:
                p.setFont(preset_qfont(font_key, 20))
            p.setPen(QColor("white"))
            p.drawText(QRectF(0, 18, 176, 40), Qt.AlignmentFlag.AlignCenter, "phụ đề")
            p.setPen(QColor(sample))
            if font_key:
                p.setFont(preset_qfont(font_key, 23))
            else:
                f.setPointSize(24); p.setFont(f)
            p.drawText(QRectF(0, 52, 176, 50), Qt.AlignmentFlag.AlignCenter, glyph)
        else:
            p.setPen(QColor("#F2F4F8"))
            p.drawText(QRectF(0, 0, 176, 120), Qt.AlignmentFlag.AlignCenter, glyph)
    p.end()
    return QIcon(pm)


def _card_tile(pr: dict) -> QIcon:
    """Ô mẫu phụ đề "chữ 2 tầng": chữ phụ nhỏ + chữ chính IN HOA màu, có quầng sáng hoặc nền khối."""
    pm = QPixmap(176, 120)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setRenderHint(QPainter.RenderHint.TextAntialiasing)
    g = QLinearGradient(0, 0, 176, 120)
    g.setColorAt(0, QColor("#1B2333")); g.setColorAt(1, QColor("#0B0F17"))
    p.setBrush(g); p.setPen(QPen(QColor("#3A3D44"), 2))
    p.drawRoundedRect(QRectF(2, 2, 172, 116), 14, 14)
    main = "NỔI BẬT" if pr.get("main_upper", True) else "Nổi bật"
    f = QFont(T.FONT_UI); f.setPointSize(10)
    p.setFont(f); p.setPen(QColor(pr.get("color") or "#FFFFFF"))
    p.drawText(QRectF(0, 22, 176, 26), Qt.AlignmentFlag.AlignCenter, "phụ đề kiểu mới")
    p.setFont(preset_qfont(pr.get("font"), 21))
    r = QRectF(0, 50, 176, 50)
    if pr.get("box"):
        w = p.fontMetrics().horizontalAdvance(main) + 18
        p.setPen(Qt.PenStyle.NoPen); p.setBrush(QColor(pr.get("box_color") or "#FFD400"))
        p.drawRoundedRect(QRectF((176 - w) / 2, 56, w, 38), 6, 6)
    elif float(pr.get("glow", 1)) > 0:
        gc = QColor(pr.get("glow_color") or pr.get("highlight") or "#3FD0FF"); gc.setAlpha(70)
        p.setPen(gc)
        for dx, dy in ((-2, 0), (2, 0), (0, -2), (0, 2), (-3, -3), (3, 3), (-3, 3), (3, -3)):
            p.drawText(r.translated(dx, dy), Qt.AlignmentFlag.AlignCenter, main)
    p.setPen(QColor(pr.get("highlight") or "#3FD0FF"))
    p.drawText(r, Qt.AlignmentFlag.AlignCenter, main)
    p.end()
    return QIcon(pm)


def _trans_tile(key: str, lab: str) -> QIcon:
    """Ô chuyển cảnh: khung giữa lúc chuyển (A xanh -> B cam), ảnh dựng sẵn bằng chính bộ lọc FFmpeg."""
    from pathlib import Path
    f = Path(__file__).with_name("assets") / "transitions" / f"{key}.png"
    pm = QPixmap(str(f)) if f.is_file() else QPixmap()
    if pm.isNull():
        return _tile("trans", "⇄")
    out = QPixmap(176, 120)
    out.fill(Qt.GlobalColor.transparent)
    p = QPainter(out)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    from PySide6.QtGui import QPainterPath
    path = QPainterPath()
    path.addRoundedRect(QRectF(2, 2, 172, 116), 14, 14)
    p.setClipPath(path)
    p.drawPixmap(0, 0, pm.scaled(176, 120))
    p.end()
    return QIcon(out)


def _lut_tile(key: str) -> QIcon:
    """Ô bộ lọc màu: ảnh mẫu (trời, da, áo trắng, đỏ, lá xanh) đã qua đúng công thức LUT."""
    from pathlib import Path
    f = Path(__file__).with_name("assets") / "luts" / f"{key}.png"
    pm = QPixmap(str(f)) if f.is_file() else QPixmap()
    if pm.isNull():
        return _tile("fx", "◐")
    out = QPixmap(176, 120)
    out.fill(Qt.GlobalColor.transparent)
    p = QPainter(out)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    from PySide6.QtGui import QPainterPath
    path = QPainterPath()
    path.addRoundedRect(QRectF(2, 2, 172, 116), 14, 14)
    p.setClipPath(path)
    p.drawPixmap(0, 0, pm.scaled(176, 120))
    p.end()
    return QIcon(out)


OLD_FILTERS = [("none", "Gốc (bỏ lọc)", "_goc"), ("mono", "Đen trắng", "cine_bw_soft"), ("vivid", "Rực rỡ", "vlog_summer"),
               ("soft", "Dịu", "vlog_film_fade"), ("warm", "Sáng ấm", "vlog_insta_warm")]


LIB_MIME = "application/x-klacut-library"       # {"cat", "key"} kéo từ thư viện sang timeline


class _LibList(QListWidget):
    """Ô thư viện kéo được sang timeline (nhấp / nhấp đúp giữ như cũ)."""

    def __init__(self, cat: str):
        super().__init__()
        self.cat = cat
        self.setDragEnabled(True)
        self.setDragDropMode(QListWidget.DragDropMode.DragOnly)

    def setMovement(self, movement):
        # QListView.setMovement(Static) tự TẮT kéo (setDragEnabled(False)) -> bật lại để kéo ra timeline được
        base = getattr(super(), "setMovement", None)          # Qt giả lập trong kiểm thử có thể thiếu hàm này
        if base is not None:
            base(movement)
        self.setDragEnabled(True)
        self.setDragDropMode(QListWidget.DragDropMode.DragOnly)

    def mimeData(self, items):
        md = super().mimeData(items)
        if items:
            key = items[0].data(Qt.ItemDataRole.UserRole)
            md.setData(LIB_MIME, json.dumps({"cat": self.cat, "key": key}).encode("utf-8"))
        return md


class LibraryPanel(QWidget):
    activated = Signal(str, str)      # (nhóm, khóa) khi nhấp đúp
    clicked = Signal(str, str)        # nhấp 1 lần (nghe thử SFX)

    def __init__(self, parent=None):
        super().__init__(parent)
        from .. import fxgen, motion, sfx
        from ..subtitles import CAPTION_PRESETS, caption_label
        v = QVBoxLayout(self)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(0)
        hint = QLabel("Nhấp đúp: thêm tại đầu phát • KÉO THẢ vào timeline: bộ lọc / chuyển cảnh thả lên clip "
                      "(clip đang chọn nhiều thì áp cho cả nhóm), mục khác thả đúng thời điểm")
        hint.setObjectName("hint")
        hint.setContentsMargins(10, 6, 10, 4)
        hint.setWordWrap(True)
        v.addWidget(hint)
        self.tabs = QTabWidget()
        self.categories = {}
        self.tabs.setDocumentMode(True)
        v.addWidget(self.tabs, 1)
        from .. import textbox as TB
        # 24/11: mẫu CHỮ THƯỜNG đứng đầu — nhấp chọn rồi nhấp / kéo trên khung Chương trình để đặt chữ
        txt = [(k, lab, _tile("mg", g), f"{lab} — nhấp chọn, rồi nhấp hoặc kéo vùng trên khung Chương trình để đặt; "
                                        "nhấp đúp: thêm giữa khung tại đầu phát")
               for k, (lab, g) in TB.PRESET_LABELS.items()]
        self.add_tab("Đồ họa", "mg", txt + [(k, MG_LABELS.get(k, (k, k))[0], _tile("mg", MG_LABELS.get(k, (k, k))[1]),
                                            motion.TEMPLATES[k][2]) for k in motion.TEMPLATES])
        try:                                       # Chữ 3D Premium: 30 mẫu vẽ bằng engine (thay 5 mẫu cũ)
            from .text3d_library import Text3DLibrary
            self.text3d = Text3DLibrary()
            self.text3d.activated.connect(self.activated)
            self.text3d.clicked.connect(self.clicked)
            self.tabs.addTab(self.text3d, "Chữ 3D")
            self.categories["text3d"] = self.categories["textart"] = self.tabs.count() - 1
        except Exception as e:  # noqa: BLE001 — lỗi module mới: giữ thư viện 5 mẫu cũ
            print(f"[KLACUT] Thư viện chữ 3D mới lỗi, dùng bản cũ: {e}")
            self.text3d = None
            self.add_tab("Chữ 3D", "textart", [(k, lab, _tile("textart", "200K", cols), "Chữ nghệ thuật " + lab)
                                               for k, (lab, cols) in TEXTART.items()])
        self.add_tab("Hiệu ứng", "fx", [(k, FX_LABELS.get(k, k), _tile("fx", FX_GLYPH.get(k, "✦")), d)
                                        for k, d in fxgen.KINDS.items()])
        try:                                       # bộ 50 sticker mới: đặt / kéo / co giãn / xoay trên khung
            from .sticker_library import StickerLibrary
            self.stickers = StickerLibrary()
            self.stickers.activated.connect(self.activated)
            self.stickers.clicked.connect(self.clicked)
            self.tabs.addTab(self.stickers, "Sticker")
            self.categories["stk"] = self.categories["sticker"] = self.tabs.count() - 1
        except Exception as e:  # noqa: BLE001 — lỗi module mới: giữ sticker emoji cũ
            print(f"[KLACUT] Thư viện sticker mới lỗi, dùng bản cũ: {e}")
            self.stickers = None
            self.add_tab("Sticker", "sticker", [(n, n.replace("_", " "), _tile("sticker", e, emoji=True), e)
                                                for n, e in STICKERS])
        self.add_tab("Phụ đề", "captions", [
            (k, caption_label(k), _card_tile(v_) if v_.get("effect") == "card"
             else _tile("captions", "nổi bật", sample=v_.get("highlight") or "#FFE14D", font_key=v_.get("font")),
             caption_label(k) + (" — chữ 2 tầng; chỉnh vị trí / màu / hiệu ứng ở tab Phụ đề" if v_.get("effect") == "card"
                                 else ""))
            for k, v_ in CAPTION_PRESETS.items()])
        from .. import luts as LU
        self.add_tab("Bộ lọc", "lut", [(k, lab, _lut_tile(img), lab + " — bộ lọc cơ bản. Nhấp: áp cho clip đang chọn") for k, lab, img in OLD_FILTERS]
                     + [(k, v[0], _lut_tile(k), f"{v[1]} · {v[0]} — LUT màu. Nhấp: áp cho clip đang chọn / tại đầu phát")
                        for g in LU.GROUPS for k, v in LU.LUTS.items() if v[1] == g])
        from .. import transitions as TR
        self.add_tab("Chuyển cảnh", "trans", [(k, TR.label(k), _trans_tile(k, TR.label(k)),
                                                TR.label(k) + (" — chuyển giữa 2 clip liền nhau" if TR.is_xfade(k)
                                                               else " — hiệu ứng vào clip") +
                                                ". Nhấp: áp cho clip đang chọn (hoặc clip tại đầu phát)")
                                               for k in TR.ALL])
        self.add_tab("Âm thanh", "sfx", [(k, k, _tile("sfx", "♪"), d) for k, (d, _p) in sfx.CATALOG.items()])
        self.user_audio = UserAudioPanel()
        self.tabs.addTab(self.user_audio, "SFX & nhạc của bạn")

    def add_tab(self, title: str, cat: str, items: list) -> None:
        lw = _LibList(cat)
        lw.setViewMode(QListWidget.ViewMode.IconMode)
        lw.setIconSize(QSize(88, 60))
        lw.setGridSize(QSize(100, 92))
        lw.setResizeMode(QListWidget.ResizeMode.Adjust)
        lw.setMovement(QListWidget.Movement.Static)
        lw.setWordWrap(True)
        lw.setSpacing(2)
        for key, label, ic, tip in items:
            it = QListWidgetItem(ic, label)
            it.setData(Qt.ItemDataRole.UserRole, key)
            it.setToolTip(tip)
            lw.addItem(it)
        lw.itemDoubleClicked.connect(lambda it, c=cat: self.activated.emit(c, it.data(Qt.ItemDataRole.UserRole)))
        lw.itemClicked.connect(lambda it, c=cat: self.clicked.emit(c, it.data(Qt.ItemDataRole.UserRole)))
        self.tabs.addTab(lw, title)
        self.categories[cat] = self.tabs.count() - 1

    def show_category(self, cat):
        if cat == 'audio':
            self.tabs.setCurrentWidget(self.user_audio)
        else:
            self.tabs.setCurrentIndex(self.categories[cat])


class UserAudioPanel(QWidget):
    """SFX & nhạc trong thư viện riêng của bạn: tìm, nghe thử (nhấp), thêm (nhấp đúp)."""
    preview = Signal(str)               # đường dẫn file
    add = Signal(str, str)              # (kind, "lib:id")
    addLibrary = Signal()
    rescan = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        from PySide6.QtCore import QTimer
        from PySide6.QtWidgets import QComboBox, QHBoxLayout, QLineEdit, QPushButton
        v = QVBoxLayout(self)
        v.setContentsMargins(6, 6, 6, 6)
        v.setSpacing(5)
        self.q = QLineEdit()
        self.q.setPlaceholderText("Tìm: whoosh, ting, camera, mưa, vỗ tay, piano…")
        self.q.setClearButtonEnabled(True)
        v.addWidget(self.q)
        row = QHBoxLayout()
        self.kind = QComboBox(); self.kind.addItems(["Tất cả", "SFX", "Nhạc"])
        self.cat = QComboBox(); self.cat.setMinimumWidth(120)
        row.addWidget(self.kind)
        row.addWidget(self.cat, 1)
        v.addLayout(row)
        self.list = QListWidget()
        self.list.setAlternatingRowColors(False)
        v.addWidget(self.list, 1)
        self.info = QLabel("")
        self.info.setObjectName("hint")
        self.info.setWordWrap(True)
        v.addWidget(self.info)
        row2 = QHBoxLayout()
        b_add = QPushButton("Thêm thư viện…"); b_add.clicked.connect(self.addLibrary.emit)
        b_scan = QPushButton("Quét lại"); b_scan.clicked.connect(self.rescan.emit)
        row2.addWidget(b_add); row2.addWidget(b_scan)
        v.addLayout(row2)
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self.refresh)
        self.q.textChanged.connect(lambda _=None: self._timer.start(250))
        self.kind.currentIndexChanged.connect(lambda _=None: self.refresh())
        self.cat.currentIndexChanged.connect(lambda _=None: self.refresh())
        self.list.itemClicked.connect(self._click)
        self.list.itemDoubleClicked.connect(self._dbl)
        self.reload_categories()

    def reload_categories(self):
        from .. import audiolib as AL
        data = AL.load()
        self.cat.blockSignals(True)
        self.cat.clear()
        self.cat.addItem("Mọi nhóm", "")
        for k, val in sorted(data["categories"].items()):
            self.cat.addItem(f"{k}  ({val['count']})", k)
        self.cat.blockSignals(False)
        n = len(data["items"])
        self.info.setText("Chưa nối thư viện. Bấm 'Thêm thư viện…' và chọn thư mục SFX của bạn." if not n else
                          f"{n} file · nhấp = nghe thử · nhấp đúp = thêm tại playhead (nhạc → nhạc nền).  ⚠ = dễ dính bản quyền")
        self.refresh()

    def refresh(self):
        from .. import audiolib as AL
        txt, kt, cat = self.q.text(), self.kind.currentText(), self.cat.currentData()
        txt = txt if isinstance(txt, str) else ""
        kind = {"SFX": "sfx", "Nhạc": "music"}.get(kt if isinstance(kt, str) else "")
        cat = cat if isinstance(cat, str) and cat else None
        res = AL.search(txt, kind, cat, None, limit=300)
        self.list.clear()
        for it in res:
            tag = "♪ " if it["kind"] == "music" else ""
            warn = "  ⚠" if it.get("risky") else ""
            dur = f"  ·  {it['dur']:.1f}s" if it.get("dur") else ""
            li = QListWidgetItem(f"{tag}{it['name']}{warn}\n{it['cat']}{dur}")
            li.setData(Qt.ItemDataRole.UserRole, it["id"])
            li.setData(Qt.ItemDataRole.UserRole + 1, it["kind"])
            li.setData(Qt.ItemDataRole.UserRole + 2, it["path"])
            li.setToolTip(it["path"])
            self.list.addItem(li)

    def _click(self, li):
        self.preview.emit(li.data(Qt.ItemDataRole.UserRole + 2))

    def _dbl(self, li):
        self.add.emit(li.data(Qt.ItemDataRole.UserRole + 1), "lib:" + li.data(Qt.ItemDataRole.UserRole))
