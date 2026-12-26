"""SubtitlePreviewPane — khung xem trước dọc: nền là khung hình thật (không kèm phụ đề), chữ 2 tầng vẽ lại tức thời
bằng Qt theo kiểu đang chỉnh (nên đổi chữ / tầng / màu là thấy ngay, chưa cần áp dụng). Có nút phát / tạm dừng + thanh tua.
Hình xem trước là bản VẼ XẤP XỈ để chỉnh nhanh; bản chính xác là khung Chương trình / video xuất (cùng bộ dựng ASS)."""
from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import (QColor, QFont, QFontDatabase, QFontMetricsF, QLinearGradient, QPainter, QPainterPath, QPen,
                           QPixmap)
from PySide6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QSizePolicy, QSlider, QVBoxLayout, QWidget

from ... import caption_cards as CC
from ... import fonts as F
from ... import subtitle_tiers as ST
from ..icons import icon


# ------------------------------------------------------------------ phần thuần (không Qt) — có test
def card_text(item: dict | None, cs: dict, t: float | None = None) -> dict:
    """Chữ cần vẽ cho 1 dòng phụ đề tại giờ t: {"sub": chữ Tầng 1 phía trên, "main": chữ Tầng 2, "after": chữ Tầng 1 phía dưới}.
    Chọn thẻ đang hiện tại t (nếu t ngoài dòng thì thẻ đầu tiên)."""
    empty = {"sub": "", "main": "", "after": "", "tier1_only": False}
    if not item or not (item.get("text") or "").strip():
        return empty
    cards = CC.make_cards([item], cs)
    if not cards:
        return empty
    c = cards[0]
    if t is not None:
        for x in cards:
            if float(x["start"]) - 1e-3 <= t < float(x["end"]):
                c = x
                break
    sub_up = cs.get("sub_upper", True)
    main_up = cs.get("main_upper", True)

    def _s(ws):
        s = " ".join(w["w"] for w in ws).strip(" ,.;:…")
        return s.upper() if sub_up else s

    if c.get("tier1_only"):
        return {"sub": _s(c["sub"]), "main": "", "after": "", "tier1_only": True}
    main = " ".join(w["w"] for w in c["main"]).strip(" ,.;:…")
    return {"sub": _s(c["sub"]), "main": main.upper() if main_up else main, "after": _s(c.get("after") or []),
            "tier1_only": False}


# ------------------------------------------------------------------ font cho Qt
_FONT_CACHE: dict = {}


def qfont(key: str | None, px: float, bold: bool = False, italic: bool = False) -> QFont:
    ck = (key, bool(bold))
    fam = _FONT_CACHE.get(ck)
    if fam is None:
        fam = "Segoe UI"
        try:
            path = F.face_path(key, True)
            if path:
                fid = QFontDatabase.addApplicationFont(path)
                if fid >= 0 and QFontDatabase.applicationFontFamilies(fid):
                    fam = QFontDatabase.applicationFontFamilies(fid)[0]
        except Exception:
            pass
        _FONT_CACHE[ck] = fam
    f = QFont(fam)
    f.setPixelSize(max(6, int(round(px))))
    f.setBold(bool(bold))
    f.setItalic(bool(italic))
    return f


class _Canvas(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("subPreviewCanvas")
        self._bg: QPixmap | None = None
        self._frame = (1080, 1920)
        self._cs: dict = {}
        self._txt = card_text(None, {})
        self.setMinimumSize(170, 250)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)

    def set_background(self, pm: QPixmap | None) -> None:
        self._bg = pm if pm is not None and not pm.isNull() else None
        self.update()

    def set_content(self, txt: dict, cs: dict, frame: tuple[int, int]) -> None:
        self._txt, self._cs, self._frame = txt, dict(cs), frame
        self.update()

    def frame_rect(self) -> QRectF:
        W, H = self._frame
        ar = W / max(1, H)
        a = QRectF(self.rect()).adjusted(4, 4, -4, -4)
        if a.width() / max(1.0, a.height()) > ar:
            h = a.height()
            w = h * ar
        else:
            w = a.width()
            h = w / ar
        return QRectF(a.center().x() - w / 2, a.center().y() - h / 2, w, h)

    # ---- vẽ chữ
    def _draw(self, p: QPainter, text: str, font: QFont, cx: float, cy: float, fill: str, out_col: str, out_px: float,
              glow_col: str | None, glow: float, shadow: float) -> None:
        if not text:
            return
        fm = QFontMetricsF(font)
        w = fm.horizontalAdvance(text)
        path = QPainterPath()
        path.addText(QPointF(cx - w / 2, cy + (fm.ascent() - fm.descent()) / 2), font, text)
        if shadow > 0:
            sp = QPainterPath(path)
            sp.translate(shadow, shadow)
            p.fillPath(sp, QColor(0, 0, 0, 140))
        if glow_col and glow > 0:
            for k, a in ((4, 26), (3, 40), (2, 64), (1, 90)):
                c = QColor(glow_col)
                c.setAlpha(min(255, int(a * min(1.5, glow + 0.35))))
                pen = QPen(c, font.pixelSize() * 0.045 * k * max(0.4, glow) + 1.0)
                pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
                pen.setCapStyle(Qt.PenCapStyle.RoundCap)
                p.strokePath(path, pen)
        if out_px > 0:
            pen = QPen(QColor(out_col), out_px * 2)
            pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
            p.strokePath(path, pen)
        p.fillPath(path, QColor(fill))

    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setRenderHint(QPainter.RenderHint.TextAntialiasing)
        r = self.frame_rect()
        clip = QPainterPath()
        clip.addRoundedRect(r, 10, 10)
        p.setClipPath(clip)
        if self._bg is not None:
            sc = self._bg.scaled(r.size().toSize(), Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                                 Qt.TransformationMode.SmoothTransformation)
            p.drawPixmap(int(r.left() - (sc.width() - r.width()) / 2), int(r.top() - (sc.height() - r.height()) / 2), sc)
        else:
            g = QLinearGradient(r.topLeft(), r.bottomRight())
            g.setColorAt(0, QColor("#1B2433"))
            g.setColorAt(1, QColor("#0B0F16"))
            p.fillRect(r, g)
        W, H = self._frame
        cs, tx = self._cs, self._txt
        s = (min(W, H) / 1080.0) * (r.width() / max(1, W))
        fs_main = float(cs.get("size", 118)) * s
        ratio = float(cs.get("sub_ratio", CC.SUB_RATIO))
        fs_sub = fs_main * ratio
        cx = r.left() + float(cs.get("pos_x", 0.5)) * r.width()
        cy = r.top() + float(cs.get("pos_y", 0.70)) * r.height()
        maxw = r.width() * float(cs.get("max_width", 0.86))
        col_sub = cs.get("color") or "#FFFFFF"
        col_main = cs.get("highlight") or "#3FD0FF"
        f_main = qfont(cs.get("font") or CC.MAIN_FONT, fs_main, cs.get("main_bold"), cs.get("main_italic"))
        f_sub = qfont(cs.get("sub_font") or CC.SUB_FONT, fs_sub, cs.get("sub_bold"), cs.get("sub_italic"))
        k = r.width() / max(1, W)                                   # px khung xem trước / px khung dự án
        s_eng = min(W, H) / 1080.0
        sub_bord = (float(cs["sub_outline"]) * s) if cs.get("sub_outline") is not None else max(2.0, 2.5 * s_eng) * k
        sub_shad = (2 * s) if (cs.get("sub_shadow") is None or cs.get("sub_shadow")) else 0.0
        sub_out_col = "#101010"

        def fit(text, font):
            w = QFontMetricsF(font).horizontalAdvance(text)
            if w > maxw and w > 0:
                font = QFont(font)
                font.setPixelSize(max(6, int(font.pixelSize() * maxw / w)))
            return font

        main = tx.get("main", "")
        lines = [main] if main else []
        if main:
            fw = QFontMetricsF(f_main).horizontalAdvance(main)
            if fw > maxw and fw * 0.72 > maxw and len(main.split()) > 1:      # dài quá: xuống 2 dòng cân bằng
                ws = main.split()
                best = min(range(1, len(ws)), key=lambda i: abs(QFontMetricsF(f_main).horizontalAdvance(" ".join(ws[:i]))
                                                              - QFontMetricsF(f_main).horizontalAdvance(" ".join(ws[i:]))))
                lines = [" ".join(ws[:best]), " ".join(ws[best:])]
            else:
                f_main = fit(main, f_main)
            for L in lines:
                if QFontMetricsF(f_main).horizontalAdvance(L) > maxw:
                    f_main = fit(L, f_main)
        fm_px = f_main.pixelSize() if main else fs_main
        main_h = fm_px * max(1, len(lines))
        my = cy + (main_h - fm_px) / 2 if len(lines) > 1 else cy
        glow = float(cs.get("glow", 1.0))
        if main:
            if cs.get("box"):
                bw = max(QFontMetricsF(f_main).horizontalAdvance(L) for L in lines) + 46 * s
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(QColor(cs.get("box_color") or "#FFD400"))
                p.drawRoundedRect(QRectF(cx - bw / 2, my - main_h / 2 - 13 * s, bw, main_h + 26 * s), 14 * s, 14 * s)
            for i, L in enumerate(lines):
                ly = my - main_h / 2 + fm_px * (i + 0.5)
                self._draw(p, L, f_main, cx, ly, col_main, cs.get("outline_color") or "#0A0A0A",
                           float(cs.get("outline", 0)) * s, None if cs.get("box") else (cs.get("glow_color") or col_main),
                           glow, float(cs.get("shadow", 0)) * s)
        sub, after = tx.get("sub", ""), tx.get("after", "")
        if sub:
            f = fit(sub, f_sub)
            sy = (my - main_h / 2 if main else cy - fs_main / 2) - f.pixelSize() * 0.62 - 6 * s
            self._draw(p, sub, f, cx, sy, col_sub, sub_out_col, sub_bord, None, 0, sub_shad)
        if after and main:
            f = fit(after, f_sub)
            ay = my + main_h / 2 + f.pixelSize() * 0.62 + 10 * s
            self._draw(p, after, f, cx, ay, col_sub, sub_out_col, sub_bord, None, 0, sub_shad)
        p.setClipping(False)
        p.setPen(QPen(QColor("#303A48"), 1))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRoundedRect(r, 10, 10)


class SubtitlePreviewPane(QWidget):
    playToggled = Signal()
    seekRequested = Signal(float)
    backgroundWanted = Signal(float)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("subtitlePreview")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(6)
        self.canvas = _Canvas()
        lay.addWidget(self.canvas, 1)
        self.slider = QSlider(Qt.Orientation.Horizontal)
        self.slider.setRange(0, 1000)
        self.slider.setObjectName("subSeek")
        self.slider.sliderMoved.connect(self._moved)
        lay.addWidget(self.slider)
        row = QHBoxLayout()
        self.b_play = QPushButton()
        self.b_play.setObjectName("primary")
        self.b_play.setIcon(icon("play", "#FFFFFF"))
        self.b_play.setFixedSize(34, 34)
        self.b_play.setToolTip("Phát / tạm dừng (cùng khung Chương trình)")
        self.b_play.clicked.connect(self.playToggled)
        self.time = QLabel("00:00:00,000 / 00:00:00,000")
        self.time.setObjectName("timecodeDim")
        self.time.setStyleSheet("font-size:9pt;")
        row.addWidget(self.b_play)
        row.addWidget(self.time, 1)
        lay.addLayout(row)
        self._dur = 0.0
        self._t = 0.0
        self._bg_timer = QTimer(self)
        self._bg_timer.setSingleShot(True)
        self._bg_timer.setInterval(280)
        self._bg_timer.timeout.connect(lambda: self.backgroundWanted.emit(self._t))
        self._bg_key = None

    def set_content(self, item: dict | None, cs: dict, t: float, frame: tuple[int, int]) -> None:
        self.canvas.set_content(card_text(item, cs, t), cs, frame)

    def set_background(self, pm: QPixmap | None) -> None:
        self.canvas.set_background(pm)

    def set_position(self, t: float, duration: float, playing: bool) -> None:
        self._t, self._dur = float(t), float(duration)
        if not self.slider.isSliderDown():
            self.slider.blockSignals(True)
            self.slider.setValue(int(1000 * t / duration) if duration > 0 else 0)
            self.slider.blockSignals(False)
        self.time.setText(f"{ST.fmt_time(t)} / {ST.fmt_time(duration)}")
        self.b_play.setIcon(icon("pause" if playing else "play", "#FFFFFF"))
        key = round(t * 4)
        if key != self._bg_key:
            self._bg_key = key
            self._bg_timer.start()

    def _moved(self, v: int) -> None:
        if self._dur > 0:
            self.seekRequested.emit(self._dur * v / 1000.0)
