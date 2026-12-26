"""Lớp CHỈNH CHỮ TRỰC TIẾP trên khung Chương trình (đợt 1: chữ thường — clip TEXT kind='text').

Kiến trúc (không gọi FFmpeg khi kéo chuột):
  - Overlay là widget trong suốt phủ trên ảnh khung hình (trang 'ảnh tĩnh' của khung Chương trình).
  - Chữ ĐANG CHỌN được vẽ trực tiếp bằng Qt (cập nhật theo từng nhích chuột / từng chữ gõ); ảnh tĩnh bên dưới được dựng
    KHÔNG có chữ đó -> không thấy 2 lớp. Bỏ chọn -> ảnh tĩnh dựng lại có chữ (libass, đúng như khi xuất).
  - Kéo / đổi cỡ / xoay chỉ đổi hộp tạm; THẢ CHUỘT mới gửi 1 lệnh text_set -> 1 bước Hoàn tác.
  - Mọi tọa độ lưu theo pixel KHUNG VIDEO (text_geom.Fit đổi qua lại màn hình) -> đổi cỡ panel / DPI không lệch.
Khung điều khiển, đường căn chỉnh chỉ vẽ trên overlay, không bao giờ vào video xuất.
"""
from __future__ import annotations

import math

from PySide6.QtCore import QEvent, QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QBrush, QColor, QFont, QFontMetricsF, QImage, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QPlainTextEdit, QWidget

from .. import mg_transform as MT
from .. import project as P
from .. import text3d_clip as TC
from .. import textbox as TB
from . import text_geom as G

PLACEHOLDER = "Nhập chữ"


def _prefs_file():
    from ..util import home_dir
    return home_dir() / "text_overlay.json"


def load_prefs() -> dict:
    """Tùy chọn căn chỉnh (Snap, Safe Zone) — file riêng của máy, không vào dự án / video."""
    import json
    try:
        f = _prefs_file()
        if f.exists():
            d = json.loads(f.read_text(encoding="utf-8"))
            return {"snap": bool(d.get("snap", True)),
                    "safe": d.get("safe") if d.get("safe") in G.SAFE_ZONES else None}
    except (OSError, ValueError, AttributeError) as e:
        print(f"[KLACUT] Bỏ qua text_overlay.json: {e}")
    return {"snap": True, "safe": None}


def save_prefs(d: dict) -> None:
    import json
    try:
        f = _prefs_file()
        tmp = f.with_suffix(".tmp")
        tmp.write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8")
        tmp.replace(f)
    except OSError as e:
        print(f"[KLACUT] Không lưu được tùy chọn căn chỉnh: {e}")
ACCENT = "#3B82F6"


# ------------------------------------------------------------------ đo chữ (khớp libass)
_RATIO: dict[tuple, float] = {}


def qfont(sty: dict, W: int, H: int) -> QFont:
    """Font Qt cùng cỡ với \\fs của libass: libass coi cỡ chữ = chiều cao ascent+descent, Qt coi = em."""
    s = TB.full(sty)
    f = QFont(s.get("font") or "Arial")
    f.setBold(bool(s["bold"]))
    f.setItalic(bool(s["italic"]))
    key = (f.family(), f.bold(), f.italic())
    if key not in _RATIO:
        g = QFont(f)
        g.setPixelSize(200)
        fm = QFontMetricsF(g)
        r = 200.0 / max(1.0, fm.ascent() + fm.descent())
        # em / (ascent + descent): font thường 0.75–0.95. Ngoài khoảng này = Qt chưa nạp xong font (đo được 1.0)
        # -> dùng tạm 0.895 (Arial) và KHÔNG ghi nhớ để lần sau đo lại.
        if not 0.6 <= r < 0.99:
            r_use = 0.895
        else:
            _RATIO[key] = r_use = r
    else:
        r_use = _RATIO[key]
    fs = TB.font_px(s, W, H) * float(s["scale"]) / 100.0
    f.setPixelSize(max(1, int(round(fs * r_use))))
    return f


def wrap_lines(text: str, fm: QFontMetricsF, width: float | None) -> list[str]:
    """Xuống dòng như libass WrapStyle 0 (wrap_lines_smart): tham lam theo bề rộng, rồi chuyển chữ cuối dòng trên
    xuống dòng dưới khi làm 2 dòng ĐỀU HƠN (chênh lệch bề rộng nhỏ hơn) và dòng dưới vẫn vừa bề rộng."""
    out: list[str] = []
    W = lambda ws: fm.horizontalAdvance(" ".join(ws))
    for para in (text or "").split("\n"):
        if width is None or width <= 0:
            out.append(para)
            continue
        lines: list[list[str]] = [[]]
        for w in para.split(" "):
            if lines[-1] and W(lines[-1] + [w]) > width:
                lines.append([w])
            else:
                lines[-1].append(w)
        changed = True
        while changed:
            changed = False
            for i in range(len(lines) - 1):
                if len(lines[i]) < 2:
                    continue
                a, b = W(lines[i]), W(lines[i + 1])
                a2, b2 = W(lines[i][:-1]), W([lines[i][-1]] + lines[i + 1])
                if abs(a2 - b2) < abs(a - b) and b2 <= width:
                    lines[i + 1].insert(0, lines[i].pop())
                    changed = True
        out += [" ".join(l) for l in lines]
    return out


def measure(c: dict, W: int, H: int) -> dict:
    """Hộp chữ (px video) + các dòng. Hộp tự co = khối chữ; có w -> rộng đúng w, cao >= khối chữ."""
    sty = c.get("style") or {}
    g = TB.geometry(sty, W, H)
    f = qfont(sty, W, H)
    fm = QFontMetricsF(f)
    # libass luôn xuống dòng trong (rộng khung - lề trái - lề phải): hộp tự co dùng lề của kiểu chữ
    # (Txt: 60 px theo khung 1080 mỗi bên; nền chữ TxtBox: 0) -> chữ dài hơn khung cũng xuống dòng y như khi xuất
    margin = 0 if TB.full(sty)["bg"] and TB.is_new(sty) else 60 * TB.sc_factor(W, H)
    lines = wrap_lines(c.get("text", ""), fm, g["bw"] or (W - 2 * margin))
    lh = fm.ascent() + fm.descent()
    tw = max([fm.horizontalAdvance(l) for l in lines] or [0.0])
    th = lh * max(1, len(lines))
    bw = g["bw"] if g["bw"] else tw
    bh = max(g["bh"] or 0.0, th)
    cx, cy = g["cx"], g["cy"]
    if g["legacy_an"] is not None:               # chữ kiểu cũ (top / bottom): neo ASS ở mép -> đổi về tâm
        if g["legacy_an"] == 2:
            cy -= th / 2
        elif g["legacy_an"] == 8:
            cy += th / 2
    return {"box": G.Box(cx, cy, max(bw, 4.0), max(bh, 4.0), g["rot"]), "lines": lines, "font": f, "lh": lh,
            "tw": tw, "th": th, "auto_w": not g["bw"], "auto_h": not g["bh"]}


def paint_text(p: QPainter, c: dict, m: dict, fit: G.Fit, W: int, H: int) -> None:
    """Vẽ chữ bằng Qt (chỉ chữ đang sửa) — cùng font / cỡ / viền / bóng / nền / căn lề / xoay như khi dựng."""
    s = TB.full(c.get("style"))
    b: G.Box = m["box"]
    p.save()
    p.translate(*fit.to_screen(b.cx, b.cy))
    p.rotate(b.rot)
    p.scale(fit.s, fit.s)
    p.setOpacity(max(0.0, min(1.0, int(s["opacity"]) / 100.0)))
    fm = QFontMetricsF(m["font"])
    y0 = -m["th"] / 2
    sc = TB.sc_factor(W, H)
    for i, line in enumerate(m["lines"]):
        lw = fm.horizontalAdvance(line)
        if s["align"] == "left":
            x = -b.w / 2
        elif s["align"] == "right":
            x = b.w / 2 - lw
        else:
            x = -lw / 2
        base = y0 + i * m["lh"] + fm.ascent()
        path = QPainterPath()
        path.addText(QPointF(x, base), m["font"], line)
        if s["bg"]:
            pad = float(s["bg_pad"]) * sc
            col = QColor(s["bg_color"])
            col.setAlphaF(max(0, min(100, int(s["bg_opacity"]))) / 100.0)
            p.fillRect(QRectF(x - pad, y0 + i * m["lh"] - pad, lw + 2 * pad, m["lh"] + 2 * pad), col)
        if int(s["shadow"] or 0):
            d = float(s["shadow"]) * sc
            p.fillPath(path.translated(d, d), QColor(s["shadow_color"]))
        if not s["bg"] and float(s["outline"] or 0) > 0:
            pen = QPen(QColor(s["outline_color"]), 2 * float(s["outline"]) * sc)
            pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
            p.strokePath(path, pen)
        p.fillPath(path, QColor(s["color"]))
    p.restore()


def _z(c: dict) -> int:
    if c.get("kind") == "mg":
        return int((c.get("mg") or {}).get("z") or 0)
    return int(TB.full(c.get("style"))["z"])


class TextOverlay(QWidget):
    """Phủ lên ảnh khung Chương trình. Tín hiệu -> app chạy lệnh (mỗi thao tác xong = 1 bước Hoàn tác)."""
    selectClip = Signal(str)                 # chọn chữ trên khung -> chọn clip trên timeline ('' = bỏ chọn)
    commitStyle = Signal(str, dict)          # (clip, các trường style) -> text_set
    commitText = Signal(str, str)            # (clip, nội dung) -> text_set
    createText = Signal(dict)                # đặt chữ mới -> text_add
    deleteClip = Signal(str)
    duplicateClip = Signal(str)
    orderClip = Signal(str, str)             # (clip, front | back | up | down)
    live = Signal(str, dict)                 # đang kéo: thông số tạm để bảng Thuộc tính cập nhật ngay
    commitMg = Signal(str, dict)             # (clip mẫu đồ họa, tham số mg_set: tf_x/tf_y/tf_k/tf_rot, x/y/w/h, text...)
    needLayer = Signal(str)                  # cần ảnh RGBA của mẫu (app dựng nền bằng mglayer -> set_layer)
    liveChanged = Signal()                   # chữ vẽ bằng Qt đổi (để app dựng lại ảnh tĩnh loại chữ đó ra)
    commitT3d = Signal(str, dict)            # chữ 3D: (clip, tham số text3d_set: x/y/h/sx/sy/rot/text...)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.ClickFocus)
        self.proj: dict | None = None
        self.t = 0.0
        self.sel: str | None = None
        self.place: dict | None = None          # mẫu đang chờ đặt (chế độ đặt chữ)
        self.drag: dict | None = None
        self.hover: str | None = None
        self.temp: G.Box | None = None          # hộp tạm khi đang kéo
        self.temp_style: dict | None = None
        self.editor: QPlainTextEdit | None = None
        self.edit_id: str | None = None
        self.ghost: str | None = None           # chữ vừa bỏ chọn: vẽ tiếp tới khi ảnh tĩnh mới có nó
        self.layers: dict[str, dict] = {}       # ảnh RGBA từng mẫu đồ họa (mglayer.render) theo mã clip
        self._t3d_img: dict[str, tuple] = {}    # chữ 3D: (khóa, QImage) theo mã clip — ảnh ở độ phân giải màn hình
        self.setAcceptDrops(True)               # kéo mẫu chữ 3D từ Thư viện thả vào khung
        pf = load_prefs()
        self.snap_on: bool = pf["snap"]         # hít nam châm khi kéo (giữ Ctrl = tạm tắt)
        self.safe_zone: str | None = pf["safe"]  # Safe Zone đang hiện: tiktok | shorts | reels | None
        self._guides: list = []                 # đường dẫn đang hít (chỉ vẽ trên khung, không xuất)
        self._wanted: set[str] = set()
        self._nudge = QTimer(self)
        self._nudge.setSingleShot(True)
        self._nudge.setInterval(450)            # bấm mũi tên liên tục -> gộp thành 1 bước Hoàn tác
        self._nudge.timeout.connect(self._commit_temp)
        if parent is not None:                  # luôn phủ kín ảnh khung Chương trình (đổi cỡ panel / màn hình)
            parent.installEventFilter(self)
            self.setGeometry(parent.rect())

    def eventFilter(self, obj, ev):
        if obj is self.parentWidget() and ev.type() == QEvent.Type.Resize:
            self.setGeometry(obj.rect())
            if self.editor is not None:
                self._finish_edit()
        return False

    # ------------------------------------------------------------ dữ liệu
    def WH(self) -> tuple[int, int]:
        st = (self.proj or {}).get("settings") or {}
        return int(st.get("width") or 1080), int(st.get("height") or 1920)

    def fit(self) -> G.Fit:
        W, H = self.WH()
        return G.Fit(self.width(), self.height(), W, H)

    def set_project(self, proj: dict | None) -> None:
        self.proj = proj
        if self.sel and not self._clip(self.sel):
            self.sel = None
        if self.drag is None:
            self.temp = self.temp_style = None
        self.update()

    def set_time(self, t: float) -> None:
        self.t = float(t)
        if self.sel and self.sel not in self.visible_ids() and self.editor is None:
            self.sel = None
        self.update()

    def _clip(self, cid):
        if not self.proj or not cid:
            return None
        for t in self.proj["tracks"]:
            for c in t["clips"]:
                if c["id"] == cid:
                    return t, c
        return None

    def items(self) -> list[tuple[dict, dict]]:
        """Chữ thường đang hiện tại đầu phát (track không ẩn), theo thứ tự vẽ (dưới -> trên)."""
        if not self.proj:
            return []
        out = []
        for t in self.proj["tracks"]:
            if t["kind"] != "text" or t.get("hidden"):
                continue
            for c in t["clips"]:
                if c.get("kind") == "mg" and (c.get("mg") or {}).get("template") in MT.NOT_EDITABLE:
                    continue
                if c.get("kind") in ("text", "mg", "text3d", "stk") and float(c["start"]) <= self.t + 1e-6 < P.clip_end(c):
                    out.append((t, c))
        return sorted(out, key=lambda tc: (_z(tc[1]), 1 if tc[1].get("kind") == "mg" else 0))

    def visible_ids(self) -> list[str]:
        return [c["id"] for _t, c in self.items()]

    def live_ids(self) -> set[str]:
        """Chữ đang vẽ bằng Qt (ảnh tĩnh phải dựng KHÔNG có các chữ này)."""
        return {x for x in (self.sel, self.edit_id, self.ghost) if x}

    def select(self, cid: str | None, emit: bool = False) -> None:
        if cid == self.sel:
            return
        self._finish_edit()
        old = self.sel
        self.sel = cid if cid in self.visible_ids() else None
        if old and old != self.sel:
            self.ghost = old                     # vẽ tiếp tới khi ảnh tĩnh mới (có chữ này) về
        if emit:
            self.selectClip.emit(self.sel or "")
        self.liveChanged.emit()
        self.update()

    def still_ready(self, excluded: set[str]) -> None:
        """App báo ảnh tĩnh mới đã hiện, dựng KHÔNG có `excluded` -> chữ ma đã có trong ảnh thì thôi vẽ."""
        if self.ghost and self.ghost not in excluded:
            self.ghost = None
            self.update()

    def arm_place(self, preset: dict | None) -> None:
        """Bật chế độ đặt chữ (con trỏ chữ thập): nhấp = tạo tại điểm, kéo = vẽ vùng chữ."""
        self.place = preset
        self.setCursor(Qt.CursorShape.CrossCursor if preset else Qt.CursorShape.ArrowCursor)
        self.update()

    def locked(self, cid) -> bool:
        tc = self._clip(cid)
        return bool(tc and tc[0].get("locked"))

    def measure(self, c: dict) -> dict | None:
        """Hộp (px khung) của chữ / mẫu. Mẫu đồ họa chưa có ảnh -> None (đang dựng nền, xin ảnh)."""
        W, H = self.WH()
        if c.get("kind") == "mg":
            m = self._measure_mg(c)
            if m is None:
                return None
        elif TC.is_t3d(c):
            m = self._measure_t3d(c)
            if m is None:
                return None
        else:
            m = measure(c, W, H)
        if c["id"] == self.sel and self.temp is not None:
            m["box"] = self.temp
        return m

    # ---------------- mẫu đồ họa: ảnh RGBA + phép biến đổi cả khối (mg_transform)
    def set_layer(self, cid: str, r: dict) -> None:
        self._wanted.discard(cid)
        if r and r.get("bbox"):
            img = QImage(r["rgba"], r["w"], r["h"], r["w"] * 4, QImage.Format.Format_RGBA8888).copy()
            self.layers[cid] = {**r, "img": img}
            self.update()

    def _layer(self, c: dict):
        from .. import mglayer
        if not self.proj:
            return None
        L = self.layers.get(c["id"])
        try:
            k = mglayer.key(self.proj, c, self.t, L["scale"] if L else 0.5)
        except (KeyError, TypeError, ValueError):
            return None
        if L is None or L["key"] != k:
            if c["id"] not in self._wanted:
                self._wanted.add(c["id"])
                self.needLayer.emit(c["id"])
            return L                              # ảnh cũ (nếu có) dùng tạm tới khi ảnh mới về
        return L

    def current_tf(self, c: dict) -> dict:
        tf = MT.tf_of(c.get("mg"))
        if c["id"] == self.sel and self.temp_style and "tf" in self.temp_style:
            tf = dict(self.temp_style["tf"])
        return tf

    def _measure_mg(self, c: dict) -> dict | None:
        L = self._layer(c)
        if not L or not L.get("bbox"):
            return None
        W, H = self.WH()
        x0, y0, x1, y1 = L["bbox"]
        bc = ((x0 + x1) / 2, (y0 + y1) / 2)
        tf = self.current_tf(c)
        cx, cy = MT.point(tf, W, H, *bc)
        return {"box": G.Box(cx, cy, (x1 - x0) * tf["k"], (y1 - y0) * tf["k"], tf["rot"]), "auto_w": True,
                "auto_h": True, "mg": True, "base": (bc, x1 - x0, y1 - y0), "tf": tf, "layer": L}

    def _tf_from_box(self, c: dict, b: G.Box, base) -> dict:
        W, H = self.WH()
        bc, bw, _bh = base
        k = max(0.05, b.w / max(bw, 1e-6))
        return MT.solve_offset(W, H, bc, (b.cx, b.cy), k, b.rot)

    def _paint_mg(self, p: QPainter, c: dict, fit: G.Fit) -> None:
        m = self._measure_mg(c)
        if not m:
            return
        W, H = self.WH()
        tf = m["tf"]
        p.save()
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        p.translate(fit.ox, fit.oy)
        p.scale(fit.s, fit.s)
        p.translate(W / 2 + tf["x"] * W, H / 2 + tf["y"] * H)
        p.rotate(tf["rot"])
        p.scale(tf["k"], tf["k"])
        p.translate(-W / 2, -H / 2)
        p.drawImage(QRectF(0, 0, W, H), m["layer"]["img"])
        p.restore()

    # ---------------- chữ 3D: ảnh vẽ bằng engine (cache), khung = hộp ảnh chưa xoay
    def _eff(self, c: dict) -> dict:
        """Chữ 3D có keyframe / hiệu ứng: trạng thái TẠI ĐẦU PHÁT (giống video xuất); không có: chính clip."""
        from .. import text3d_anim as TA
        if TA.is_animated(c):
            return TA.state_at(c, max(0.0, self.t - float(c["start"])))
        return c

    def _measure_t3d(self, c: dict) -> dict | None:
        W, H = self.WH()
        c = self._eff(c)
        try:
            b = TC.box(c, W, H)
        except Exception as e:  # noqa: BLE001
            print(f"[KLACUT] Không vẽ được chữ 3D {c.get('id')}: {e}")
            return None
        return {"box": G.Box(b["cx"], b["cy"], b["w"], b["h"], b["rot"]), "auto_w": True, "auto_h": True,
                "t3d": True}

    def _t3d_qimage(self, c: dict, fit: G.Fit):
        """QImage của chữ 3D ở độ phân giải màn hình (nét khi phóng to). Đang kéo: dùng ảnh cũ co giãn cho mượt."""
        W, H = self.WH()
        old = self._t3d_img.get(c["id"])
        if self.drag is not None and old is not None:
            return old[1]
        scale = max(0.05, fit.s * float(self.devicePixelRatioF() or 1.0))
        c = self._eff(c)
        tf = TC.tf_of(c)
        k = TC._key([c.get("t3d"), round(scale, 2), tf["h"], tf["sx"], tf["sy"]])
        if old is not None and old[0] == k:
            return old[1]
        try:
            im = TC.base_image(c, W, H, scale).convert("RGBA")
        except Exception as e:  # noqa: BLE001
            print(f"[KLACUT] Không vẽ được chữ 3D {c.get('id')}: {e}")
            return old[1] if old else None
        qi = QImage(im.tobytes("raw", "RGBA"), im.width, im.height, im.width * 4, QImage.Format.Format_RGBA8888).copy()
        self._t3d_img[c["id"]] = (k, qi)
        return qi

    def _paint_t3d(self, p: QPainter, c: dict, fit: G.Fit) -> None:
        m = self.measure(c)
        if not m:
            return
        qi = self._t3d_qimage(c, fit)
        if qi is None:
            return
        b = m["box"]
        x, y = fit.to_screen(b.cx, b.cy)
        w, h = b.w * fit.s, b.h * fit.s
        p.save()
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        p.translate(x, y)
        p.rotate(b.rot)
        p.setOpacity(max(0.0, min(1.0, float(TC.tf_of(self._eff(c))["opacity"]))))
        p.drawImage(QRectF(-w / 2, -h / 2, w, h), qi)
        p.restore()

    def _tf_from_t3d_box(self, d: dict, b: G.Box) -> dict:
        W, H = self.WH()
        tf0, b0 = d["tf0"], d["box0"]
        out = {"x": round(b.cx / W, 5), "y": round(b.cy / H, 5), "rot": round(b.rot, 3)}
        kw, kh = b.w / max(b0.w, 1e-6), b.h / max(b0.h, 1e-6)
        if d["mode"] == "corner" and not d.get("free"):
            out["h"] = round(float(tf0["h"]) * kw, 5)               # góc: giữ tỷ lệ -> đổi cỡ chữ (vẽ lại nét)
        elif d["mode"] == "corner":
            out["sx"] = round(float(tf0["sx"]) * kw, 4)
            out["sy"] = round(float(tf0["sy"]) * kh, 4)
        elif d["mode"] == "edge":
            if d["key"] in ("l", "r"):
                out["sx"] = round(float(tf0["sx"]) * kw, 4)
            else:
                out["sy"] = round(float(tf0["sy"]) * kh, 4)
        return out

    @staticmethod
    def _free_corner(b0: G.Box, key: str, x: float, y: float, keep_center: bool) -> G.Box:
        """Góc KHÔNG giữ tỷ lệ (Shift): rộng / cao theo con trỏ, góc đối diện (hoặc tâm khi Alt) đứng yên."""
        dx, dy = G.DIRS[key]
        lx, ly = b0.local(x, y)
        mn = G.MIN_BOX_PX
        if keep_center:
            return G.Box(b0.cx, b0.cy, max(mn, abs(lx) * 2), max(mn, abs(ly) * 2), b0.rot)
        ox, oy = -dx * b0.w / 2, -dy * b0.h / 2
        nw, nh = max(mn, (lx - ox) * dx), max(mn, (ly - oy) * dy)
        cx, cy = b0.world(ox + dx * nw / 2, oy + dy * nh / 2)
        return G.Box(cx, cy, nw, nh, b0.rot)

    # ---------------- kéo mẫu chữ 3D từ Thư viện thả vào khung
    def _lib_payload(self, e):
        from .library import LIB_MIME
        md = e.mimeData()
        if not md.hasFormat(LIB_MIME):
            return None
        import json
        try:
            d = json.loads(bytes(md.data(LIB_MIME)).decode("utf-8"))
        except ValueError:
            return None
        return d if d.get("cat") in ("text3d", "stk") else None

    def dragEnterEvent(self, e):
        if self.proj and self._lib_payload(e):
            e.acceptProposedAction()
        else:
            e.ignore()

    def dragMoveEvent(self, e):
        if self.proj and self._lib_payload(e):
            e.acceptProposedAction()

    def dropEvent(self, e):
        d = self._lib_payload(e)
        if not d:
            return
        W, H = self.WH()
        x, y = self.fit().to_video(e.position().x(), e.position().y())
        e.acceptProposedAction()
        self.createText.emit({("__stk" if d["cat"] == "stk" else "__t3d"): d["key"], "x": round(min(1, max(0, x / W)), 5),
                              "y": round(min(1, max(0, y / H)), 5)})

    def current_style(self, c: dict) -> dict:
        sty = dict(c.get("style") or {})
        if c["id"] == self.sel and self.temp_style:
            sty.update(self.temp_style)
        return sty

    # ------------------------------------------------------------ vẽ
    def paintEvent(self, _e):
        if not self.proj:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        fit = self.fit()
        W, H = self.WH()
        live = self.live_ids()
        for _t, c in self.items():
            if c["id"] in live and c["id"] != self.edit_id:
                if TC.is_t3d(c):
                    self._paint_t3d(p, c, fit)
                    continue
                if c.get("kind") == "mg":
                    if not (self.drag and self.drag.get("mode") == "edge" and c["id"] == self.sel):
                        self._paint_mg(p, c, fit)
                    continue
                cc = dict(c, style=self.current_style(c))
                m = self.measure(cc)
                paint_text(p, cc, m, fit, W, H)
        # khung các chữ (rê chuột) + khung điều khiển chữ đang chọn
        for _t, c in self.items():
            if c["id"] == self.sel:
                continue
            if c["id"] == self.hover and self.place is None:
                mh = self.measure(c)
                if mh:
                    self._outline(p, fit, mh["box"], QColor(ACCENT), 1, Qt.PenStyle.DashLine)
        msel = None
        if self.sel and self.sel in self.visible_ids():
            _t, c = self._clip(self.sel)
            msel = self.measure(dict(c, style=self.current_style(c)))
        if msel:
            box = msel["box"]
            if self.locked(self.sel):
                self._outline(p, fit, box, QColor("#F59E0B"), 1.5, Qt.PenStyle.DashLine)
            else:
                self._outline(p, fit, box, QColor(ACCENT), 1.5, Qt.PenStyle.SolidLine)
                if self.edit_id is None:
                    self._handles(p, fit, box, self._edges_ok(self.sel))
        if self.drag and self.drag.get("mode") == "draw":
            r = QRectF(QPointF(self.drag["x0"], self.drag["y0"]), QPointF(self.drag["x1"], self.drag["y1"])).normalized()
            p.setPen(QPen(QColor(ACCENT), 1.5, Qt.PenStyle.DashLine))
            p.setBrush(QColor(59, 130, 246, 40))
            p.drawRect(r)
        self._paint_guides(p, fit, W, H)
        p.end()

    # ---------------- căn chỉnh: Safe Zone + đường hít (chỉ vẽ trên khung, không bao giờ vào video xuất)
    def set_snap(self, on: bool) -> None:
        self.snap_on = bool(on)
        save_prefs({"snap": self.snap_on, "safe": self.safe_zone})

    def set_safe_zone(self, name: str | None) -> None:
        self.safe_zone = name if name in G.SAFE_ZONES else None
        save_prefs({"snap": self.snap_on, "safe": self.safe_zone})
        self.update()

    def _paint_guides(self, p: QPainter, fit: G.Fit, W: int, H: int) -> None:
        sr = G.safe_rect(self.safe_zone, W, H)
        if sr:
            x0, y0 = fit.to_screen(sr[0], sr[1])
            x1, y1 = fit.to_screen(sr[2], sr[3])
            fx0, fy0 = fit.to_screen(0, 0)
            fx1, fy1 = fit.to_screen(W, H)
            shade = QColor(239, 68, 68, 45)               # vùng bị giao diện nền tảng che: tô đỏ mờ
            p.fillRect(QRectF(fx0, fy0, fx1 - fx0, y0 - fy0), shade)
            p.fillRect(QRectF(fx0, y1, fx1 - fx0, fy1 - y1), shade)
            p.fillRect(QRectF(fx0, y0, x0 - fx0, y1 - y0), shade)
            p.fillRect(QRectF(x1, y0, fx1 - x1, y1 - y0), shade)
            p.setPen(QPen(QColor("#F87171"), 1, Qt.PenStyle.DashLine))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawRect(QRectF(x0, y0, x1 - x0, y1 - y0))
            p.setPen(QColor("#FCA5A5"))
            p.drawText(QPointF(x0 + 4, y0 - 4), f"Safe Zone {G.SAFE_ZONES[self.safe_zone][0]}")
        if self._guides and self.drag:
            p.setPen(QPen(QColor("#EC4899"), 1, Qt.PenStyle.DashLine))
            for kind, v in self._guides:
                if kind == "v":
                    x, _ = fit.to_screen(v, 0)
                    p.drawLine(QPointF(x, fit.oy), QPointF(x, fit.oy + H * fit.s))
                else:
                    _, y = fit.to_screen(0, v)
                    p.drawLine(QPointF(fit.ox, y), QPointF(fit.ox + W * fit.s, y))

    def _poly(self, fit: G.Fit, box: G.Box) -> list[QPointF]:
        return [QPointF(*fit.to_screen(x, y)) for x, y in box.corners()]

    def _outline(self, p, fit, box, col, w, style):
        p.setPen(QPen(col, w, style))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawPolygon(self._poly(fit, box))

    def _edges_ok(self, cid) -> bool:
        """Kéo cạnh: chữ thường, hoặc mẫu có vùng (khung nhấn, nét vẽ tay). Mẫu khác: 4 góc + điểm xoay."""
        tc = self._clip(cid)
        if not tc:
            return False
        c = tc[1]
        return c.get("kind") in ("text", "text3d", "stk") or (c.get("mg") or {}).get("template") in MT.EDGE_TEMPLATES

    def _handles(self, p: QPainter, fit: G.Fit, box: G.Box, edges: bool = True) -> None:
        p.setPen(QPen(QColor(ACCENT), 1.5))
        top = QPointF(*fit.to_screen(*box.handle_pos("t")))
        rot = QPointF(*fit.to_screen(*box.rot_handle(fit)))
        p.drawLine(top, rot)
        p.setBrush(QBrush(QColor("#FFFFFF")))
        hs = G.HANDLE_PX
        for k in G.CORNERS + (G.EDGES if edges else ()):
            x, y = fit.to_screen(*box.handle_pos(k))
            p.drawRect(QRectF(x - hs / 2, y - hs / 2, hs, hs))
        p.setBrush(QBrush(QColor(ACCENT)))
        p.drawEllipse(rot, hs / 2 + 1, hs / 2 + 1)

    # ------------------------------------------------------------ chuột
    def _hit_items(self, sx, sy):
        fit = self.fit()
        for _t, c in reversed(self.items()):       # chữ nằm trên được chọn trước
            m = self.measure(c)
            if m and G.hit(m["box"], fit, sx, sy, editable=False) == "body":
                return c["id"]
        return None

    def mousePressEvent(self, e):
        pos = e.position()
        sx, sy = pos.x(), pos.y()
        fit = self.fit()
        if e.button() != Qt.MouseButton.LeftButton:
            return
        if self.editor is not None:
            self._finish_edit()
        if self.place is not None:
            self.drag = {"mode": "draw", "x0": sx, "y0": sy, "x1": sx, "y1": sy}
            self.update()
            return
        if self.sel and not self.locked(self.sel) and self._clip(self.sel):
            _t, c = self._clip(self.sel)
            m = self.measure(c)
            k = G.hit(m["box"], fit, sx, sy, show_edges=self._edges_ok(self.sel)) if m else None
            if k:
                x, y = fit.to_video(sx, sy)
                self.drag = {"mode": "move" if k == "body" else ("rot" if k == "rot" else
                                                                  ("corner" if k in G.CORNERS else "edge")),
                             "key": k, "box0": m["box"], "x0": x, "y0": y, "auto_w": m["auto_w"], "auto_h": m["auto_h"],
                             "size0": int(TB.full(c.get("style"))["size"]), "moved": False,
                             "a0": G.angle_of(m["box"], x, y), "mg": m.get("base"),
                             "t3d": bool(m.get("t3d")), "tf0": TC.tf_of(self._eff(c)) if m.get("t3d") else None}
                return
        cid = self._hit_items(sx, sy)
        self.select(cid, emit=True)
        if cid and not self.locked(cid):
            _t, c = self._clip(cid)
            m = self.measure(c)
            if m:
                x, y = fit.to_video(sx, sy)
                self.drag = {"mode": "move", "key": "body", "box0": m["box"], "x0": x, "y0": y,
                             "auto_w": m["auto_w"], "auto_h": m["auto_h"],
                             "size0": int(TB.full(c.get("style"))["size"]), "moved": False, "a0": 0,
                             "mg": m.get("base"), "t3d": bool(m.get("t3d")),
                             "tf0": TC.tf_of(self._eff(c)) if m.get("t3d") else None}

    def mouseMoveEvent(self, e):
        pos = e.position()
        sx, sy = pos.x(), pos.y()
        fit = self.fit()
        d = self.drag
        if d is None:
            if self.place is None:
                self.hover = self._hit_items(sx, sy)
                k = None
                if self.sel and not self.locked(self.sel) and self._clip(self.sel):
                    mm = self.measure(self._clip(self.sel)[1])
                    k = G.hit(mm["box"], fit, sx, sy, show_edges=self._edges_ok(self.sel)) if mm else None
                self.setCursor(self._cursor_for(k) if k else (Qt.CursorShape.SizeAllCursor if self.hover
                                                              else Qt.CursorShape.ArrowCursor))
                self.update()
            return
        if d["mode"] == "draw":
            d["x1"], d["y1"] = sx, sy
            self.update()
            return
        x, y = fit.to_video(sx, sy)
        W, H = self.WH()
        b0: G.Box = d["box0"]
        mods = e.modifiers()
        shift = bool(mods & Qt.KeyboardModifier.ShiftModifier)
        alt = bool(mods & Qt.KeyboardModifier.AltModifier)
        st: dict = {}
        if d["mode"] == "move":
            b = G.move(b0, x - d["x0"], y - d["y0"])
            if shift:                             # Shift: chỉ đi ngang hoặc dọc
                if abs(x - d["x0"]) > abs(y - d["y0"]):
                    b = G.move(b0, x - d["x0"], 0)
                else:
                    b = G.move(b0, 0, y - d["y0"])
            self._guides = []
            ctrl = bool(mods & Qt.KeyboardModifier.ControlModifier)
            if self.snap_on and not ctrl:        # hít: tâm / mép khung, mép Safe Zone, mép / tâm chữ & mẫu khác
                others = []
                for _t2, o in self.items():
                    if o["id"] != self.sel:
                        mo = self.measure(o)
                        if mo:
                            others.append(mo["box"])
                b, self._guides = G.snap_move(b, W, H, G.SNAP_PX / fit.s, others, G.safe_rect(self.safe_zone, W, H))
        elif d["mode"] == "corner" and d.get("t3d") and shift:      # chữ 3D: Shift = đổi chế độ giữ tỷ lệ
            b = self._free_corner(b0, d["key"], x, y, alt)
            d["free"] = True
        elif d["mode"] == "corner":
            b, k = G.scale_corner(b0, d["key"], x, y, keep_center=alt)
            st["size"] = max(6, int(round(d["size0"] * k)))
            d["free"] = False
        elif d["mode"] == "edge":
            b = G.resize_edge(b0, d["key"], x, y)
            if d["key"] in ("l", "r"):
                d["auto_w"] = False
            else:
                d["auto_h"] = False
        else:
            b = G.rotate(b0, d["a0"], x, y, b0.rot, 15.0 if shift else 0.0)
        d["moved"] = True
        self.temp = b
        if d.get("t3d"):
            tf = self._tf_from_t3d_box(d, b)
            self.temp_style = {"t3d": tf}
            self.live.emit(self.sel or "", {"x": tf["x"], "y": tf["y"], "rot": tf["rot"]})
            self.update()
            return
        if d.get("mg"):                              # mẫu đồ họa: hộp -> phép biến đổi cả khối
            if d["mode"] == "edge":
                self.temp_style = {"edge": True}
                self.live.emit(self.sel or "", {"x": b.cx / W, "y": b.cy / H})
            else:
                _t, c = self._clip(self.sel)
                tf = self._tf_from_box(c, b, d["mg"])
                self.temp_style = {"tf": tf}
                self.live.emit(self.sel or "", {"x": b.cx / W, "y": b.cy / H, "scale": tf["k"] * 100,
                                                "rot": tf["rot"]})
            self.update()
            return
        st.update(G.to_style(b, W, H, d["auto_w"], d["auto_h"]))
        if d["mode"] == "corner":
            if d["auto_w"]:
                st["w"] = 0
            if d["auto_h"]:
                st["h"] = 0
        self.temp_style = st
        self.live.emit(self.sel or "", st)
        self.update()

    def mouseReleaseEvent(self, e):
        d, self.drag = self.drag, None
        self._guides = []
        if d is None:
            return
        if d["mode"] == "draw":
            fit = self.fit()
            W, H = self.WH()
            preset = dict(self.place or {})
            if math.hypot(d["x1"] - d["x0"], d["y1"] - d["y0"]) < 6:      # nhấp: tạo tại điểm, hộp tự co
                x, y = fit.to_video(d["x0"], d["y0"])
                args = {"x": round(x / W, 5), "y": round(y / H, 5)}
            else:
                cx, cy, w, h = G.draw_rect(fit, d["x0"], d["y0"], d["x1"], d["y1"])
                args = {"x": round(cx / W, 5), "y": round(cy / H, 5), "w": round(w / W, 5), "h": round(h / H, 5)}
            self.arm_place(None)
            self.createText.emit({**preset, **args})
            self.update()
            return
        if d.get("moved") and self.sel and self.temp_style and d.get("t3d"):
            self.commitT3d.emit(self.sel, dict(self.temp_style["t3d"]))      # 1 lần kéo = 1 bước Hoàn tác
        elif d.get("moved") and self.sel and self.temp_style and d.get("mg"):
            self._commit_mg(d)
        elif d.get("moved") and self.sel and self.temp_style:
            self.commitStyle.emit(self.sel, dict(self.temp_style))
        else:
            self.temp = self.temp_style = None
        self.update()

    def _commit_mg(self, d: dict) -> None:
        W, H = self.WH()
        _t, c = self._clip(self.sel)
        if self.temp_style.get("tf"):
            tf = self.temp_style["tf"]
            self.commitMg.emit(self.sel, {"tf_x": tf["x"], "tf_y": tf["y"], "tf_k": tf["k"], "tf_rot": tf["rot"]})
            return
        if self.temp_style.get("edge") and self.temp is not None:
            # vùng của mẫu (x, y = tâm; w, h) tính NGƯỢC qua phép biến đổi hiện tại về khung gốc
            b, tf = self.temp, MT.tf_of(c.get("mg"))
            a = math.radians(-tf["rot"])
            vx, vy = b.cx - W / 2 - tf["x"] * W, b.cy - H / 2 - tf["y"] * H
            bx = W / 2 + (vx * math.cos(a) - vy * math.sin(a)) / tf["k"]
            by = H / 2 + (vx * math.sin(a) + vy * math.cos(a)) / tf["k"]
            self.commitMg.emit(self.sel, {"x": round(bx / W, 5), "y": round(by / H, 5),
                                          "w": round(b.w / tf["k"] / W, 5), "h": round(b.h / tf["k"] / H, 5)})

    def mouseDoubleClickEvent(self, e):
        pos = e.position()
        cid = self._hit_items(pos.x(), pos.y())
        if cid and not self.locked(cid):
            self.select(cid, emit=True)
            self.start_edit(cid)

    def _cursor_for(self, k):
        if k == "body":
            return Qt.CursorShape.SizeAllCursor
        if k == "rot":
            return Qt.CursorShape.CrossCursor
        if k in ("t", "b"):
            return Qt.CursorShape.SizeVerCursor
        if k in ("l", "r"):
            return Qt.CursorShape.SizeHorCursor
        return Qt.CursorShape.SizeFDiagCursor if k in ("tl", "br") else Qt.CursorShape.SizeBDiagCursor

    # ------------------------------------------------------------ sửa chữ tại chỗ
    def start_edit(self, cid: str, select_all: bool = False) -> None:
        tc = self._clip(cid)
        if not tc or self.locked(cid) or TC.is_sticker(tc[1]):     # sticker là ảnh: không có chữ để sửa
            return
        _t, c = tc
        self._finish_edit()
        fit = self.fit()
        m = self.measure(c)
        if m is None:
            return
        b = m["box"]
        if c.get("kind") == "mg" or TC.is_t3d(c):
            f = QFont("Montserrat" if TC.is_t3d(c) else "Arial")
            f.setBold(True)
            f.setPixelSize(max(12, int(round(min(b.h * (0.5 if TC.is_t3d(c) else 0.35), 80) * fit.s))))
        else:
            f = QFont(m["font"])
            f.setPixelSize(max(6, int(round(f.pixelSize() * fit.s))))
        ed = _InlineEditor(self)
        ed.setFont(f)
        s = TB.full(c.get("style"))
        ed.setStyleSheet(f"QPlainTextEdit {{ background: rgba(0,0,0,70); color: {s['color']}; "
                         f"border: 1px solid {ACCENT}; }}")
        txt = c.get("text", "")
        if TC.is_t3d(c):
            txt = (c.get("t3d") or {}).get("text") or txt
        if c.get("kind") == "mg":
            spec = c.get("mg") or {}
            txt = spec.get("text") or ""
            if spec.get("text2"):
                txt += "\n" + str(spec["text2"]).replace("|", "\n")
        ed.setPlainText(txt)
        x, y = fit.to_screen(b.cx, b.cy)
        w = max(b.w * fit.s + 24, 60)
        h = max(b.h * fit.s + 12, 30)
        ed.setGeometry(int(x - w / 2), int(y - h / 2), int(w), int(h))
        ed.finished.connect(self._finish_edit)
        ed.textChanged.connect(self.update)
        self.editor, self.edit_id = ed, cid
        ed.show()
        ed.setFocus()
        if select_all:
            ed.selectAll()
        else:
            cur = ed.textCursor()
            cur.movePosition(cur.MoveOperation.End)
            ed.setTextCursor(cur)
        self.liveChanged.emit()
        self.update()

    def _finish_edit(self) -> None:
        ed, cid = self.editor, self.edit_id
        if ed is None:
            return
        self.editor = self.edit_id = None
        txt = ed.toPlainText().rstrip("\n")
        ed.hide()
        ed.deleteLater()
        tc = self._clip(cid)
        if tc and TC.is_t3d(tc[1]):
            if txt.strip() and txt != (tc[1].get("t3d") or {}).get("text"):
                self.commitT3d.emit(cid, {"text": txt})
            elif not txt.strip():
                self.deleteClip.emit(cid)
            self.setFocus()
            self.update()
            return
        if tc and tc[1].get("kind") == "mg":
            if txt.strip():
                lines = txt.split("\n")
                spec = tc[1].get("mg") or {}
                args = {"text": lines[0].strip()}
                rest = [l.strip() for l in lines[1:] if l.strip()]
                if rest or spec.get("text2"):
                    args["text2"] = "|".join(rest)
                if args.get("text") != spec.get("text") or args.get("text2", spec.get("text2")) != spec.get("text2"):
                    self.commitMg.emit(cid, args)
            self.setFocus()
            self.update()
            return
        if tc and txt.strip() and txt != tc[1].get("text"):
            self.commitText.emit(cid, txt)
        elif tc and not txt.strip():
            self.deleteClip.emit(cid)            # xóa hết chữ = bỏ chữ đó (như Canva / CapCut)
        self.setFocus()
        self.update()

    def editing(self) -> bool:
        return self.editor is not None

    # ------------------------------------------------------------ phím
    def event(self, e):
        if e.type() == QEvent.Type.ShortcutOverride and self.sel and self.editor is None:
            k = e.key()
            if k in (Qt.Key.Key_Delete, Qt.Key.Key_Backspace, Qt.Key.Key_Left, Qt.Key.Key_Right, Qt.Key.Key_Up,
                     Qt.Key.Key_Down, Qt.Key.Key_Escape, Qt.Key.Key_Return, Qt.Key.Key_Enter) or (
                    e.modifiers() & Qt.KeyboardModifier.ControlModifier and k in (
                    Qt.Key.Key_D, Qt.Key.Key_BracketLeft, Qt.Key.Key_BracketRight)):
                e.accept()                        # phím này dành cho chữ đang chọn, không phải timeline
                return True
        return super().event(e)

    def keyPressEvent(self, e):
        k = e.key()
        if self.place is not None and k == Qt.Key.Key_Escape:
            self.arm_place(None)
            return
        if not self.sel or self.editor is not None:
            return super().keyPressEvent(e)
        ctrl = bool(e.modifiers() & Qt.KeyboardModifier.ControlModifier)
        shift = bool(e.modifiers() & Qt.KeyboardModifier.ShiftModifier)
        if k == Qt.Key.Key_Escape:
            self.select(None, emit=True)
            return
        if self.locked(self.sel):
            return
        if k in (Qt.Key.Key_Delete, Qt.Key.Key_Backspace):
            cid = self.sel
            self.select(None)
            self.ghost = None
            self.deleteClip.emit(cid)
            return
        if k in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self.start_edit(self.sel)
            return
        if ctrl and k == Qt.Key.Key_D:
            self.duplicateClip.emit(self.sel)
            return
        if ctrl and k in (Qt.Key.Key_BracketLeft, Qt.Key.Key_BracketRight):
            up = k == Qt.Key.Key_BracketRight
            self.orderClip.emit(self.sel, ("front" if up else "back") if shift else ("up" if up else "down"))
            return
        arrows = {Qt.Key.Key_Left: "left", Qt.Key.Key_Right: "right", Qt.Key.Key_Up: "up", Qt.Key.Key_Down: "down"}
        if k in arrows:
            _t, c = self._clip(self.sel)
            m = self.measure(c)
            if m is None:
                return
            b = G.nudge(m["box"], arrows[k], shift)
            W, H = self.WH()
            self.temp = b
            if c.get("kind") == "mg":
                self.temp_style = {"tf": self._tf_from_box(c, b, m["base"])}
            elif TC.is_t3d(c):
                self.temp_style = {"t3d": {"x": round(b.cx / W, 5), "y": round(b.cy / H, 5)}}
            else:
                self.temp_style = {"x": round(b.cx / W, 5), "y": round(b.cy / H, 5)}
            self.live.emit(self.sel, self.temp_style)
            self._nudge.start()
            self.update()
            return
        super().keyPressEvent(e)

    def _commit_temp(self):
        if self.sel and self.temp_style:
            if "t3d" in self.temp_style:
                self.commitT3d.emit(self.sel, dict(self.temp_style["t3d"]))
            elif "tf" in self.temp_style:
                self._commit_mg({})
            else:
                self.commitStyle.emit(self.sel, dict(self.temp_style))


class _InlineEditor(QPlainTextEdit):
    """Ô gõ chữ đặt đúng chỗ chữ trên khung (gõ tiếng Việt qua bộ gõ như ô chữ thường). Enter = xuống dòng,
    Ctrl+Enter / Esc / nhấp ra ngoài = xong."""
    finished = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._done = False

    def keyPressEvent(self, e):
        if e.key() == Qt.Key.Key_Escape or (e.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter)
                                            and e.modifiers() & Qt.KeyboardModifier.ControlModifier):
            self._emit()
            return
        super().keyPressEvent(e)

    def focusOutEvent(self, e):
        super().focusOutEvent(e)
        self._emit()

    def _emit(self):
        if not self._done:
            self._done = True
            self.finished.emit()
