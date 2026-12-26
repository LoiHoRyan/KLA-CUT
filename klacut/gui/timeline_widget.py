"""Widget timeline ve bang QPainter: keo clip, keo mep de trim, snap, zoom, playhead.
Nhiều track (thêm/xóa/đổi tên/sắp xếp, con mắt, khóa, M, S), chọn nhiều clip (Ctrl/Shift+Click, Ctrl+A, kéo khung),
di chuyển / xóa / sao chép-dán nhóm clip, nhận kéo thả media từ thư viện hoặc Explorer (xem trước vị trí thả).
Mọi thay đổi gửi qua lệnh (command/batch/mediaDropped) -> Session.execute -> Hoàn tác được."""
from __future__ import annotations

import json

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QBrush, QColor, QFont, QFontMetrics, QLinearGradient, QPainter, QPainterPath, QPen, QPolygonF
from PySide6.QtWidgets import QInputDialog, QMenu, QMessageBox, QWidget

from .. import project as P
from ..util import fmt_time
from . import layout as L
from . import theme as T

MEDIA_MIME = "application/x-klacut-media"     # danh sách mã media kéo từ thư viện
LIB_MIME = "application/x-klacut-library"     # mục thư viện (bộ lọc, chuyển cảnh, hiệu ứng…) — trùng gui.library
CLIP_CATS = ("lut", "trans")                   # thả LÊN clip (cả nhóm nếu clip thuộc nhóm đang chọn)
ADD_ROW_H = 26                                 # hàng "+ Thêm track" dưới cùng
# 24/11/2026 — đầu track 1 hàng ngang kiểu Premiere, icon thẳng cột:
#   VIDEO: Khóa | V1 | Sync Lock | Mắt        AUDIO: Khóa | A1 | Sync Lock | M | S
#   CHỮ / PHỤ ĐỀ: Khóa | mã track | Mắt | tên track
# (khóa trạng thái, icon, chữ, gợi ý). 'target' = ô mã track (nền xanh = track đích cho khung Nguồn); 'code' = chỉ hiện mã.
_LOCK = ("locked", "lock", "", "Khóa / mở khóa track")
_SYNC = ("sync", "sync_lock", "", "Khóa đồng bộ (Sync Lock): bật = track này dịch theo khi chèn, xóa kéo liền hoặc "
                                  "đóng khoảng trống trên track hình")
TRACK_BTNS = {
    "video": [_LOCK, ("target", "", "#", "Track đích: bấm để clip hình từ khung Nguồn (Chèn / Ghi đè) vào track này "
                                         "— nền xanh = đang chọn"),
              _SYNC, ("hidden", "eye", "", "Ẩn / hiện hình track (con mắt)")],
    "audio": [_LOCK, ("target", "", "#", "Track đích: bấm để tiếng từ khung Nguồn (Chèn / Ghi đè) vào track này "
                                         "— nền xanh = đang chọn"),
              _SYNC, ("mute", "", "M", "M: Tắt / bật tiếng track"), ("solo", "", "S", "S: Solo — chỉ nghe track này")],
    "text": [_LOCK, ("code", "", "#", "Track chữ"), ("hidden", "eye", "", "Ẩn / hiện track chữ")],
    "captions": [("locked", "lock", "", "Khóa / mở khóa track Phụ đề"), ("code", "", "#", "Track Phụ đề"),
                 ("hidden", "eye", "", "Ẩn / hiện phụ đề (con mắt)")],
}
TRACK_SELECT_TOOLS = ("track_fwd", "track_bwd")
TRACK_SELECT_LABELS = {
    "track_fwd": ("Track Select Forward Tool (A)", "Chọn mọi clip từ điểm bấm về CUỐI timeline (mọi track không khóa); "
                                                  "giữ Shift: chỉ 1 track. Kéo để dời cả nhóm, giữ khoảng cách"),
    "track_bwd": ("Track Select Backward Tool (Shift+A)", "Chọn mọi clip từ điểm bấm về ĐẦU timeline (mọi track không "
                                                         "khóa); giữ Shift: chỉ 1 track. Kéo để dời cả nhóm"),
}


def track_select_cursor(tool: str):
    """Con trỏ chuột của công cụ Track Select (vẽ từ icon, điểm nóng ở mép đứng)."""
    from PySide6.QtGui import QCursor
    from .icons import icon
    pm = icon(tool, "#FFFFFF").pixmap(24, 24)
    return QCursor(pm, 4 if tool == "track_fwd" else 19, 12)


BTN_H, BTN_W, CODE_W, BTN_GAP, BTN_X0 = 22, 22, 28, 2, 6
ICON_PX = 13


class _SynthMove:
    """Sự kiện chuột giả cho tự cuộn (chuột đứng yên sát mép nhưng vùng nhìn vẫn trôi)."""

    def __init__(self, x, y, mods):
        self._x, self._y, self._m = float(x), float(y), mods

    def position(self):
        return self

    def x(self):
        return self._x

    def y(self):
        return self._y

    pos = position

    def modifiers(self):
        return self._m

    def buttons(self):
        return Qt.MouseButton.LeftButton


def _mods(e) -> tuple[bool, bool]:
    m = e.modifiers()
    C, S = Qt.KeyboardModifier.ControlModifier, Qt.KeyboardModifier.ShiftModifier
    try:
        return bool(m & C), bool(m & S)
    except TypeError:                       # số nguyên (vd. 0) & cờ enum Qt -> so bằng giá trị số
        v = int(getattr(m, "value", m) or 0)
        return bool(v & int(C.value)), bool(v & int(S.value))


def btn_y(row: dict) -> float:
    """Hàng nút đầu track (1 hàng ngang): giữa track khi track thấp; track kéo cao thì nằm ở phần trên."""
    return row["y"] + max(0.0, (min(row["h"], L.ROW_H) - BTN_H) / 2)


# cột cố định (thẳng hàng giữa mọi loại track): 0 khóa | 1 mã track | 2 sync lock | 3 mắt / M | 4 S
_SLOT = {"locked": 0, "target": 1, "code": 1, "sync": 2, "hidden": 3, "mute": 3, "solo": 4}


def _slot_x(i: int) -> float:
    x = float(BTN_X0)
    for j in range(i):
        x += (CODE_W if j == 1 else BTN_W) + BTN_GAP
    return x


def _cols(kind: str) -> list[tuple[str, float, float]]:
    out = []
    for key, *_ in TRACK_BTNS.get(kind, []):
        i = _SLOT[key]
        out.append((key, _slot_x(i), float(CODE_W if i == 1 else BTN_W)))
    return out


def name_x(kind: str) -> float:
    """Chỗ bắt đầu tên track (sau cột icon cuối)."""
    c = _cols(kind)
    return (c[-1][1] + c[-1][2] + 6) if c else 8.0


def btn_rect(row: dict, i: int) -> QRectF:
    _k, x, w = _cols(row["kind"])[i]
    return QRectF(x, btn_y(row), w, BTN_H)


def btn_at(row: dict, x: float, y: float):
    """Nút đầu track tại (x, y) -> khóa (locked/target/sync/hidden/mute/solo) hoặc None. Ô 'code' không bấm."""
    by = btn_y(row)
    if row["type"] not in ("track", "captions") or not (by <= y < by + BTN_H) or x >= L.HEADER_W:
        return None
    for key, bx, w in _cols(row["kind"]):
        if bx <= x < bx + w:
            return None if key == "code" else key
    return None


def btn_on(proj: dict, row: dict, key: str) -> bool:
    st = row.get("state") or {}
    if key == "sync":
        return P.sync_lock(st)
    if key == "target":
        return P.source_targets(proj).get(row["kind"]) == row["id"]
    return bool(st.get(key))


def add_btn_box(ay: float, i: int) -> tuple[float, float, float, float]:
    """Nút '+ Video' / '+ Âm thanh' dưới cùng bảng tên track (vừa bề rộng bảng, không lấn vùng clip): x, y, w, h."""
    w = (L.HEADER_W - 6 * 3) / 2
    return 6 + i * (w + 6), ay + 3, w, ADD_ROW_H - 6


def add_btn_rect(ay: float, i: int) -> QRectF:
    return QRectF(*add_btn_box(ay, i))


def _heights_file():
    from ..util import home_dir
    return home_dir() / "timeline_ui.json"


def load_track_heights() -> None:
    """Độ cao track đã chỉnh lần trước (file riêng, không đụng config / dự án)."""
    try:
        f = _heights_file()
        if f.exists():
            raw = json.loads(f.read_text(encoding="utf-8"))
            d = raw.get("track_h", {})
            L.TRACK_H.update({str(k): int(v) for k, v in d.items() if isinstance(v, (int, float))})
            if isinstance(raw.get("header_w"), (int, float)):
                L.set_header_w(raw["header_w"])
    except (OSError, ValueError, AttributeError) as e:
        print(f"[KLACUT] Bỏ qua timeline_ui.json: {e}")


def load_ui_prefs() -> dict:
    """Toàn bộ timeline_ui.json (độ cao track, bề rộng bảng tên, thanh đo âm lượng…)."""
    try:
        f = _heights_file()
        if f.exists():
            d = json.loads(f.read_text(encoding="utf-8"))
            return d if isinstance(d, dict) else {}
    except (OSError, ValueError) as e:
        print(f"[KLACUT] Bỏ qua timeline_ui.json: {e}")
    return {}


def save_ui_prefs(**kw) -> None:
    """Ghi thêm / đổi vài khóa trong timeline_ui.json, giữ nguyên khóa khác."""
    try:
        f = _heights_file()
        data = load_ui_prefs()
        data.update(kw)
        tmp = f.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        tmp.replace(f)
    except OSError as e:
        print(f"[KLACUT] Không lưu được timeline_ui.json: {e}")


def save_track_heights() -> None:
    try:
        f = _heights_file()
        tmp = f.with_suffix(".tmp")
        data = load_ui_prefs()
        data.update(track_h=L.TRACK_H, header_w=L.HEADER_W)
        tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        tmp.replace(f)
    except OSError as e:
        print(f"[KLACUT] Không lưu được độ cao track: {e}")


def add_row_y(proj: dict) -> float:
    r = L.rows(proj)
    return (r[-1]["y"] + r[-1]["h"] + L.ROW_GAP) if r else L.RULER_H


_OLD_COLORS = {"video": "#3b82f6", "overlay": "#14b8a6", "audio": "#22c55e", "text": "#f59e0b", "captions": "#a855f7",
          "mg": "#ec4899", "sfx": "#84cc16"}


class TimelineWidget(QWidget):
    playheadChanged = Signal(float)
    selectionChanged = Signal(str)          # '' = bo chon
    command = Signal(str, dict)             # (ten lenh, tham so)
    batch = Signal(list)                    # [{cmd,args}] -> 1 muc History
    mediaDropped = Signal(dict)             # {medias|paths, track, start} -> lệnh media_place (1 lần Hoàn tác)
    libraryDropped = Signal(dict)           # {cat, key, clips[], time} kéo mục thư viện thả vào timeline
    sourceDropped = Signal(dict)            # {media, src_in, src_out, what, track, start, mode} -> lệnh source_place

    def __init__(self, parent=None):
        super().__init__(parent)
        self.proj: dict | None = None
        self.view = L.View()
        self.playhead = 0.0
        self.selected: str | None = None      # clip chính (thanh Thuộc tính)
        self.sel: list[str] = []              # tất cả clip đang chọn (gồm selected)
        self.clipboard: list[str] = []
        self.drag: dict | None = None
        self.drop_hint: dict | None = None    # xem trước vị trí thả media
        self.drop_mode = "overwrite"          # chế độ thả: "overwrite" ghi đè | "insert" chèn | "" chỉ chỗ trống
        self.sel_gap: dict | None = None      # khoảng trống đang chọn {"track", "a", "b"} (Shift+Del = đóng)
        self.hover_gap: dict | None = None
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setMinimumHeight(230)
        self.setAcceptDrops(True)
        self.auto_fit = True       # tự vừa khung khi mở dự án; tắt khi người dùng tự zoom
        self.tool = 'pointer'
        from PySide6.QtGui import QGuiApplication
        if QGuiApplication.platformName() != "offscreen" and not L.TRACK_H:
            load_track_heights()   # độ cao track người dùng đã kéo lần trước

    def set_tool(self, tool):
        self.tool = tool
        self.drag = None
        if tool in TRACK_SELECT_TOOLS:
            self.setCursor(track_select_cursor(tool))
        else:
            self.setCursor(Qt.CursorShape.OpenHandCursor if tool == 'hand' else Qt.CursorShape.ArrowCursor)
        self.update()

    # ------------------------------------------------------------ Track Select Forward (A) / Backward (Shift+A)
    def track_select_ids(self, t: float, forward: bool, only_track: str | None = None,
                         hit_clip: str | None = None) -> list[str]:
        """Clip được chọn kiểu Premiere: Forward = mọi clip BẮT ĐẦU từ t về cuối timeline; Backward = mọi clip KẾT
        THÚC trước t về đầu timeline; clip đang nằm dưới điểm bấm cũng được chọn. Mặc định mọi track không khóa;
        only_track = chỉ 1 track (giữ Shift). Clip hình – tiếng liên kết luôn đi cùng nhau."""
        if not self.proj:
            return []
        eps = 1e-3
        out = []
        for tr in self.proj["tracks"]:
            if tr.get("locked") or (only_track and tr["id"] != only_track):
                continue
            for c in tr["clips"]:
                s, e = float(c["start"]), P.clip_end(c)
                if c["id"] == hit_clip:
                    out.append(c["id"])
                elif forward and s >= t - eps:
                    out.append(c["id"])
                elif not forward and e <= t + eps:
                    out.append(c["id"])
        for cid in list(out):                         # đồng bộ hình – tiếng liên kết
            pid = P.link_partner_id(self.proj, cid)
            if pid and pid not in out:
                ptr, _pc = self.clip_by_id(pid)
                if ptr is not None and not ptr.get("locked"):
                    out.append(pid)
        return out

    def _track_select_bounds(self, ids: list[str]) -> tuple[float, float]:
        """Khoảng dời được của nhóm (giây): không chồng lên clip KHÔNG được chọn trên cùng track, không trước 00:00."""
        chosen = set(ids)
        lo, hi = -float("inf"), float("inf")
        for tr in self.proj["tracks"]:
            mine = [c for c in tr["clips"] if c["id"] in chosen]
            if not mine:
                continue
            rest = [c for c in tr["clips"] if c["id"] not in chosen]
            for c in mine:
                s, e = float(c["start"]), P.clip_end(c)
                prev = max((P.clip_end(o) for o in rest if P.clip_end(o) <= s + 1e-3), default=0.0)
                nxt = min((float(o["start"]) for o in rest if float(o["start"]) >= e - 1e-3), default=float("inf"))
                lo = max(lo, prev - s)
                hi = min(hi, nxt - e)
        return min(0.0, lo), max(0.0, hi)

    def _start_track_select(self, pos, h: dict, shift: bool) -> None:
        forward = self.tool == "track_fwd"
        row = self._row_at_y(pos.y())
        only = row["id"] if (shift and row is not None and row["type"] == "track") else None
        hit = h.get("clip") if h.get("zone") in ("left", "right", "body") else None
        t = max(0.0, h["time"])
        ids = self.track_select_ids(t, forward, only, hit)
        if not ids:
            self.set_selection([], None)
            self.update()
            return
        by_id = {c["id"]: (tr, c) for tr in self.proj["tracks"] for c in tr["clips"]}
        anchor = hit if hit in ids else min(ids, key=lambda i: (abs(float(by_id[i][1]["start"]) - t), i))
        tr, c = by_id[anchor]
        self.set_selection(ids, anchor)
        lo, hi = self._track_select_bounds(ids)
        self.drag = {"mode": "group", "tsel": True, "ids": ids, "clip": anchor, "orig": dict(c), "track": tr["id"],
                     "kind": tr["kind"], "grab": t - float(c["start"]), "delta": 0.0, "track_offset": 0,
                     "moved": False, "target_track": tr["id"], "x": pos.x(), "y": pos.y(), "lo": lo, "hi": hi}
        self.update()

    def fit_view(self) -> None:
        """Thu phóng để thấy toàn bộ timeline."""
        if not self.proj or self.width() < 200:
            return
        dur = max(P.timeline_duration(self.proj), 1.0)
        self.view.pps = max(1.0, (self.width() - L.HEADER_W - 30) / dur)
        self.view.scroll = 0.0
        self.update()

    def resizeEvent(self, e):
        super().resizeEvent(e)
        if self.auto_fit:
            self.fit_view()

    # ------------------------------------------------------------ du lieu
    def set_project(self, proj: dict) -> None:
        self.proj = proj
        ids = {c["id"] for t in proj["tracks"] for c in t["clips"]}
        self.sel = [c for c in self.sel if c in ids]
        if self.selected and self.selected not in ids:
            self.selected = None
            self.selectionChanged.emit("")
        d = self.drag                                     # dự án tự tải lại giữa lúc kéo -> không làm rơi clip đang kéo
        if d and (d.get("ids") or d.get("clip")) and all(i in ids for i in (d.get("ids") or [d.get("clip")])):
            pass
        else:
            self.drag = None
            self._last_drag_pos = None
            self._stop_autoscroll()
        self.setMinimumHeight(max(230, int(add_row_y(proj)) + ADD_ROW_H + 12))
        g = self.sel_gap                                  # khoảng trống đang chọn không còn -> bỏ chọn
        if g:
            tr = next((t for t in proj["tracks"] if t["id"] == g["track"]), None)
            if tr is None or L.gap_at(tr, (g["a"] + g["b"]) / 2) != (g["a"], g["b"]):
                self.sel_gap = None
        self.hover_gap = None
        if self.auto_fit:
            self.fit_view()
        self.update()

    def set_playhead(self, t: float, emit: bool = False) -> None:
        self.playhead = max(0.0, t)
        right = self.view.x2t(self.width())
        if self.playhead > right or self.playhead < self.view.scroll:
            self.view.scroll = max(0.0, self.playhead - 1.0)
        if emit:
            self.playheadChanged.emit(self.playhead)
        self.update()

    def clip_by_id(self, cid: str):
        for t in self.proj["tracks"]:
            for c in t["clips"]:
                if c["id"] == cid:
                    return t, c
        return None, None

    def _link_pair(self, cid: str):
        """(video, audio) để 'Liên kết hình và tiếng': đang chọn đúng 1 clip hình + 1 clip tiếng cùng file nguồn,
        cả hai chưa liên kết. Không đủ điều kiện -> None."""
        ids = self.selection() if cid in self.selection() else [cid]
        if len(ids) != 2:
            return None
        got = [self.clip_by_id(i) for i in ids]
        if any(t is None for t, _c in got):
            return None
        vids = [c for t, c in got if t["kind"] == "video"]
        auds = [c for t, c in got if t["kind"] == "audio"]
        if len(vids) != 1 or len(auds) != 1:
            return None
        v, a = vids[0], auds[0]
        if v.get("audio_detached") or a.get("linked") or not v.get("media") or v.get("media") != a.get("media"):
            return None
        return v["id"], a["id"]

    # ------------------------------------------------------------ chọn nhiều
    def selection(self) -> list[str]:
        # clip chính bị đặt từ ngoài (chọn ở chỗ khác) mà không thuộc nhóm -> nhóm chỉ còn clip đó
        if self.selected and self.selected not in self.sel:
            return [self.selected]
        return list(self.sel) if self.selected else []

    def set_selection(self, ids: list[str], primary: str | None = None) -> None:
        ids = list(dict.fromkeys(ids))
        if ids:
            self.sel_gap = None
        self.sel = ids
        new = primary if primary in ids else (ids[-1] if ids else None)
        if new != self.selected:
            self.selected = new
            self.selectionChanged.emit(new or "")
        self.update()

    def select_all(self) -> None:
        if not self.proj:
            return
        self.set_selection([c["id"] for t in self.proj["tracks"] if not t.get("locked") for c in t["clips"]],
                           self.selected)

    def _range_select(self, a_id: str, b_id: str) -> list[str]:
        """Shift+Click: mọi clip nằm trong khoảng thời gian và các track giữa 2 clip."""
        rows = [r for r in L.rows(self.proj) if r["type"] == "track"]
        ta, ca = self.clip_by_id(a_id)
        tb, cb = self.clip_by_id(b_id)
        if not ca or not cb:
            return [b_id]
        ia = next(i for i, r in enumerate(rows) if r["id"] == ta["id"])
        ib = next(i for i, r in enumerate(rows) if r["id"] == tb["id"])
        t0 = min(float(ca["start"]), float(cb["start"]))
        t1 = max(P.clip_end(ca), P.clip_end(cb))
        out = []
        for r in rows[min(ia, ib): max(ia, ib) + 1]:
            for c in r["track"]["clips"]:
                if float(c["start"]) < t1 - 1e-3 and P.clip_end(c) > t0 + 1e-3:
                    out.append(c["id"])
        return out

    def _band_select(self, x0, y0, x1, y1, add: bool) -> None:
        xa, xb, ya, yb = min(x0, x1), max(x0, x1), min(y0, y1), max(y0, y1)
        got = []
        for r in L.rows(self.proj):
            if r["type"] != "track" or r["y"] + r["h"] < ya or r["y"] > yb:
                continue
            for c in r["track"]["clips"]:
                cx, cy, cw, ch = L.clip_rect(self.view, r, c)
                if cx < xb and cx + cw > xa:
                    got.append(c["id"])
        self.set_selection((self.selection() if add else []) + got, got[-1] if got else None)

    # ------------------------------------------------------------ ve
    def set_cache(self, cache) -> None:
        """MediaCache cung cấp ảnh thu nhỏ & dạng sóng (tải nền)."""
        self.cache = cache
        cache.updated.connect(self.update)

    def _clip_color(self, r: dict, c: dict, first_video: str | None) -> str:
        C = T.C
        if c.get("kind") == "mg":
            return C["clip_mg"]
        if c.get("kind") in ("text", "text3d", "stk"):
            return C["clip_text"]
        if r["kind"] == "audio":
            return C["clip_sfx"] if c.get("role") == "sfx" else C["clip_audio"]
        if r["kind"] == "video" and r["id"] != first_video:
            if c.get("fx"):
                return C["clip_fx"]
            if c.get("sticker") or c.get("textart"):
                return C["clip_sticker"]
            return C["clip_overlay"]
        return C["clip_video"]

    def paintEvent(self, ev):
        C = T.C
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.fillRect(self.rect(), QColor(C["bg0"]))
        if not self.proj:
            p.setPen(QColor(C["faint"]))
            f = p.font(); f.setPointSizeF(11); p.setFont(f)
            p.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, "Chưa mở dự án  ·  Tệp → Dự án mới (Ctrl+N)")
            return
        proj, v = self.proj, self.view
        base_font = p.font()
        small = QFont(base_font); small.setPointSizeF(8.0)
        bold = QFont(base_font); bold.setPointSizeF(8.5); bold.setBold(True)
        fm = QFontMetrics(small)
        dur = max(P.timeline_duration(proj), 5.0)
        first_video = next((t["id"] for t in proj["tracks"] if t["kind"] == "video"), None)
        W = self.width()
        cache = getattr(self, "cache", None)
        # ---- hàng + đầu track (1 hàng ngang kiểu Premiere, icon thẳng cột)
        from .icons import icon
        hfont = QFont(base_font); hfont.setPixelSize(11); hfont.setWeight(QFont.Weight.Normal)   # chữ thường như Premiere
        hbold = QFont(hfont); hbold.setWeight(QFont.Weight.DemiBold)
        hfm = QFontMetrics(hfont)
        rows_ = L.rows(proj)
        for i, r in enumerate(rows_):
            p.fillRect(QRectF(L.HEADER_W, r["y"], W - L.HEADER_W, r["h"]), QColor("#16171A" if i % 2 else "#141518"))
            hdr = QRectF(0, r["y"], L.HEADER_W - 1, r["h"])
            p.fillRect(hdr, QColor(C["bg1"]))
            kind = r["kind"]
            col = {"video": C["clip_video"], "audio": C["clip_audio"], "text": C["clip_text"],
                   "captions": C["clip_caption"]}.get(kind, C["dim"])
            p.fillRect(QRectF(0, r["y"], 2, r["h"]), QColor(col))
            if r["type"] in ("track", "captions"):
                for bi, (key, ic, letter, _tip) in enumerate(TRACK_BTNS.get(kind, [])):
                    rect = btn_rect(r, bi)
                    on = btn_on(proj, r, key)
                    if key in ("target", "code"):          # ô mã track: nền xanh = track đích
                        box = QRectF(rect.x(), rect.center().y() - 9, rect.width(), 18)
                        if key == "target" and on:
                            p.setBrush(QColor("#1F5F96")); p.setPen(Qt.PenStyle.NoPen)
                            p.drawRoundedRect(box, 2, 2)
                        p.setFont(hfont)
                        p.setPen(QColor("#FFFFFF" if (key == "target" and on) else C["dim"]))
                        p.drawText(box, Qt.AlignmentFlag.AlignCenter, r["id"][:4])
                    elif letter:                           # M / S
                        box = QRectF(rect.center().x() - 9, rect.center().y() - 8, 18, 16)
                        fill = {"mute": "#3FD48A", "solo": "#F2C94C"}.get(key) if on else None
                        p.setBrush(QColor(fill) if fill else Qt.BrushStyle.NoBrush)
                        p.setPen(Qt.PenStyle.NoPen if fill else QPen(QColor(C["line"]), 1))
                        p.drawRoundedRect(box, 2, 2)
                        p.setFont(hbold); p.setPen(QColor("#101114" if fill else C["dim"]))
                        p.drawText(box, Qt.AlignmentFlag.AlignCenter, letter)
                    else:
                        ir = QRectF(rect.center().x() - ICON_PX / 2, rect.center().y() - ICON_PX / 2, ICON_PX, ICON_PX)
                        if key == "hidden":                # mắt: sáng = đang hiện; mờ + gạch = đang ẩn
                            icon(ic, C["dim"] if on else C["text"]).paint(p, ir.toRect())
                            if on:
                                p.setPen(QPen(QColor(C["accent"]), 1.6))
                                p.drawLine(ir.topLeft(), ir.bottomRight())
                        else:
                            icon(ic, C["accent"] if on else C["dim"]).paint(p, ir.toRect())
                nx = name_x(kind)
                room = L.HEADER_W - nx - 6
                if room >= 18:
                    p.setFont(hfont); p.setPen(QColor(C["dim"]))
                    by = btn_y(r)
                    p.drawText(QRectF(nx, by, room, BTN_H), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                               hfm.elidedText(r["name"], Qt.TextElideMode.ElideRight, int(room)))
            nxt = rows_[i + 1] if i + 1 < len(rows_) else None
            group_break = nxt is not None and nxt["kind"] != kind and "audio" in (kind, nxt["kind"])
            ly = r["y"] + r["h"] + L.ROW_GAP / 2
            if group_break:                                # vạch chia nhóm VIDEO | AUDIO (kiểu Premiere)
                p.fillRect(QRectF(0, ly - 1.5, W, 3), QColor("#2B2D33"))
            else:
                p.setPen(QPen(QColor(C["line"]), 1))
                p.drawLine(QPointF(0, ly), QPointF(W, ly))
        ay = add_row_y(proj)
        p.setFont(hfont)
        for i, (lab, col) in enumerate((("+ Video", C["clip_video"]), ("+ Âm thanh", C["clip_audio"]))):
            rect = add_btn_rect(ay, i)
            p.setBrush(QColor(C["bg2"])); p.setPen(QPen(QColor(col), 1))
            p.drawRoundedRect(rect, 3, 3)
            p.setPen(QColor(C["text"])); p.drawText(rect, Qt.AlignmentFlag.AlignCenter, lab)
        p.setPen(QPen(QColor(C["line"]), 1))
        p.drawLine(QPointF(L.HEADER_W - 1, L.RULER_H), QPointF(L.HEADER_W - 1, self.height()))
        # ---- clip
        p.save()
        p.setClipRect(QRectF(L.HEADER_W, L.RULER_H, W - L.HEADER_W, self.height()))
        chosen = set(self.selection())
        for r in L.rows(proj):
            if r["type"] == "captions":
                cap_off = bool((r.get("state") or {}).get("hidden"))
                for it in proj["captions"].get("items") or []:
                    x = v.t2x(it["start"])
                    w = max(3.0, (it["end"] - it["start"]) * v.pps)
                    if x > W or x + w < L.HEADER_W:
                        continue
                    rect = QRectF(x, r["y"] + 3, w - 1, r["h"] - 6)
                    p.setBrush(QColor(C["clip_caption"]).darker(260 if cap_off else 100)); p.setPen(Qt.PenStyle.NoPen)
                    p.drawRoundedRect(rect, 3, 3)
                    p.setFont(small); p.setPen(QColor("#F2EEFF"))
                    p.drawText(rect.adjusted(5, 0, -3, 0), Qt.AlignmentFlag.AlignVCenter,
                               fm.elidedText(it["text"], Qt.TextElideMode.ElideRight, int(max(0, w - 8))))
                continue
            for c in r["track"]["clips"]:
                cd = self._draw_clip(c)
                x, y, w, h = L.clip_rect(v, r, cd)
                if x > W or x + w < L.HEADER_W:
                    continue
                rect = QRectF(x, y, max(2.0, w - 1), h)
                col = QColor(self._clip_color(r, c, first_video))
                sel = c["id"] in chosen
                if r["track"].get("hidden"):
                    col = col.darker(260)
                path = QPainterPath()
                path.addRoundedRect(rect, 4, 4)
                p.save()
                p.setClipPath(path, Qt.ClipOperation.IntersectClip)
                grad = QLinearGradient(rect.topLeft(), rect.bottomLeft())
                grad.setColorAt(0, col.lighter(118)); grad.setColorAt(1, col.darker(125))
                p.fillRect(rect, grad)
                m = proj["media"].get(cd.get("media", ""), {})
                # thanh tiêu đề 15 px; track thu gọn (< 38 px): clip hình chỉ còn tên, clip tiếng chỉ còn dạng sóng + tên
                TH = 15.0 if rect.height() >= 38 else (0.0 if r["kind"] == "audio" else rect.height())
                body = QRectF(rect.x(), rect.y() + TH, rect.width(), rect.height() - TH)
                # dải ÂM THANH GỐC dưới đáy clip video (đúng đoạn nguồn sau trim / cắt / dời / đổi tốc độ)
                wband = None
                if (r["kind"] == "video" and m.get("kind") == "video" and m.get("has_audio") and not c.get("fx")
                        and not c.get("audio_detached") and not c.get("video_only") and body.height() >= 24):
                    bh = max(10.0, min(28.0, body.height() * 0.34))
                    wband = QRectF(body.x(), body.bottom() - bh, body.width(), bh)
                    body = QRectF(body.x(), body.y(), body.width(), body.height() - bh)
                # ảnh thu nhỏ (video/ảnh)
                if (cache and r["kind"] == "video" and m.get("kind") in ("video", "image") and not c.get("fx")
                        and body.height() >= 8):
                    pms = cache.thumbs_for(m)
                    if pms:
                        th = body.height()
                        tw = max(8.0, th * pms[0].width() / max(1, pms[0].height()))
                        xx = body.x()
                        sp = float(cd.get("speed", 1.0))
                        while xx < body.right():
                            tsrc = float(cd.get("src_in", 0)) + (xx - rect.x()) / v.pps * sp
                            k = 0 if len(pms) == 1 else int(min(len(pms) - 1, max(0, tsrc / max(m.get("duration", 1), 0.01) * len(pms))))
                            p.setOpacity(0.92)
                            p.drawPixmap(QRectF(xx, body.y(), tw, th), pms[k], QRectF(pms[k].rect()))
                            xx += tw
                        p.setOpacity(1.0)
                if wband is not None:
                    detached = bool(c.get("audio_detached"))
                    silent = bool(cd.get("mute")) or float(cd.get("volume", 1.0)) <= 0
                    p.fillRect(wband, QColor(8, 30, 22, 220))
                    wav = cache.wave_for(m) if cache else None
                    if wav is not None and len(wav):
                        p.setPen(QPen(QColor(120, 130, 140, 150) if silent else QColor(96, 220, 150, 220), 1))
                        mid, amp = wband.center().y(), wband.height() / 2 - 1
                        sp = float(cd.get("speed", 1.0))
                        x0 = int(max(wband.x(), L.HEADER_W)); x1 = int(min(wband.right(), W))
                        vol = 0.0 if silent else float(cd.get("volume", 1.0))
                        for xx in range(x0, x1, 2):
                            tsrc = float(cd.get("src_in", 0)) + (xx - rect.x()) / v.pps * sp
                            k = int(tsrc / 0.025)
                            if 0 <= k < len(wav):
                                a = float(wav[k]) * amp * (max(vol, 0.25) ** 0.5)
                                p.drawLine(QPointF(xx, mid - a), QPointF(xx, mid + a))
                    tag = "♪ đã tách" if detached else ("tắt tiếng" if silent else "")
                    if tag and wband.width() > 40:
                        p.setFont(small); p.setPen(QColor("#E5E7EB"))
                        p.drawText(wband.adjusted(4, 0, -2, 0), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                                   tag)
                # dạng sóng (audio)
                if cache and r["kind"] == "audio" and m.get("has_audio"):
                    wav = cache.wave_for(m)
                    if wav is not None and len(wav):
                        p.setPen(QPen(QColor(255, 255, 255, 150), 1))
                        mid, amp = body.center().y(), body.height() / 2 - 2
                        sp = float(cd.get("speed", 1.0))
                        x0 = int(max(body.x(), L.HEADER_W)); x1 = int(min(body.right(), W))
                        for xx in range(x0, x1, 2):
                            tsrc = float(cd.get("src_in", 0)) + (xx - rect.x()) / v.pps * sp
                            k = int(tsrc / 0.025)
                            if 0 <= k < len(wav):
                                a = float(wav[k]) * amp * float(cd.get("volume", 1.0)) ** 0.5
                                p.drawLine(QPointF(xx, mid - a), QPointF(xx, mid + a))
                if r["track"].get("hidden"):          # track đang ẩn (con mắt tắt): phủ tối + gạch chéo
                    p.fillRect(rect, QColor(10, 10, 14, 170))
                    p.setPen(QPen(QColor(255, 255, 255, 40), 1))
                    xx = rect.x() - rect.height()
                    while xx < rect.right():
                        p.drawLine(QPointF(xx, rect.bottom()), QPointF(xx + rect.height(), rect.top()))
                        xx += 10
                # thanh tiêu đề clip
                if TH > 0:
                    p.fillRect(QRectF(rect.x(), rect.y(), rect.width(), TH), QColor(0, 0, 0, 90))
                if c.get("kind") in ("text", "mg", "text3d", "stk"):
                    label = {"mg": "✦ ", "text3d": "◆ 3D  ", "stk": "☺ "}.get(c.get("kind"), "T  ") + str(cd.get("text", ""))
                else:
                    label = cd.get("name") or m.get("name", "?")
                    if cd.get("audio_detached") or cd.get("linked"):
                        label += "  ·  liên kết"                  # cặp hình – tiếng đang liên kết: đi cùng nhau
                    elif cd.get("video_only"):
                        label += "  ·  chỉ hình"
                    elif cd.get("mute") and r["kind"] == "video" and r["id"] == first_video:
                        label += "  ·  tắt tiếng"
                if c.get("kind") in ("text3d", "stk") and cd.get("kf") and rect.width() > 8:   # ◆ keyframe chữ 3D trên clip
                    from ..text3d_anim import key_times
                    p.save()
                    p.setPen(QPen(QColor("#FFD54A"), 1))
                    p.setBrush(QColor("#FFD54A"))
                    yk = rect.bottom() - 6
                    for tk in key_times(cd):
                        xk = rect.x() + tk * v.pps
                        if rect.x() <= xk <= rect.right():
                            p.drawPolygon(QPolygonF([QPointF(xk, yk - 4), QPointF(xk + 4, yk), QPointF(xk, yk + 4), QPointF(xk - 4, yk)]))
                    p.restore()
                badges = L.clip_badges(cd) if c.get("kind") not in ("text", "mg", "text3d", "stk") else []
                if cd.get("trans_in") and rect.width() > 6:     # khối chuyển cảnh ở đầu clip (kiểu Premiere)
                    tw_ = min(rect.width(), max(8.0, float(cd["trans_in"].get("duration", 0.35)) * v.pps))
                    tb = QRectF(rect.x(), rect.y() + min(TH, 15.0), tw_, rect.height() - min(TH, 15.0))
                    p.fillRect(tb, QColor(245, 158, 11, 110))
                    p.setPen(QPen(QColor("#FDE68A"), 1.4))
                    p.drawLine(tb.bottomLeft(), tb.topRight())
                    p.fillRect(QRectF(tb.right() - 2, tb.y(), 3, tb.height()), QColor("#FDE68A"))   # mép kéo
                    dd = self.drag
                    if dd and dd.get("mode") == "trdur" and dd.get("clip") == c["id"]:
                        p.setFont(small); p.setPen(QColor("#FFFFFF"))
                        p.drawText(tb.adjusted(3, 0, 60, 0), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                                   f"{float(cd['trans_in']['duration']):.2f}s")
                bw = self._draw_badges(p, rect, badges) if badges else 0.0
                p.setFont(small); p.setPen(QColor("#FFFFFF"))
                p.drawText(QRectF(rect.x() + 5, rect.y(), rect.width() - 8 - bw, max(15.0, min(TH, rect.height()))),
                           Qt.AlignmentFlag.AlignVCenter,
                           fm.elidedText(label, Qt.TextElideMode.ElideRight, int(max(0, rect.width() - 10 - bw))))
                p.restore()
                dd = self.drag
                if dd and dd.get("moved") and dd.get("mode") in ("move", "group") and c["id"] in (dd.get("ids") or []):
                    p.fillRect(rect, QColor(10, 12, 16, 150))   # chỗ cũ mờ đi; bóng xanh = chỗ sẽ thả
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.setPen(QPen(QColor(C["accent2"]), 2) if sel else QPen(QColor(0, 0, 0, 120), 1))
                p.drawRoundedRect(rect, 4, 4)
                if c["id"] == self.selected:      # tay nắm trim
                    p.setBrush(QColor(C["accent2"])); p.setPen(Qt.PenStyle.NoPen)
                    p.drawRoundedRect(QRectF(rect.x(), rect.y() + h / 2 - 9, 4, 18), 2, 2)
                    p.drawRoundedRect(QRectF(rect.right() - 4, rect.y() + h / 2 - 9, 4, 18), 2, 2)
        d = self.drag
        if d and d.get("mode") == "band" and d.get("moved"):
            p.setPen(QPen(QColor(C["accent2"]), 1, Qt.PenStyle.DashLine))
            p.setBrush(QColor(80, 160, 255, 40))
            p.drawRect(QRectF(QPointF(d["x0"], d["y0"]), QPointF(d["x1"], d["y1"])).normalized())
        if d and d.get("mode") == "dup" and d.get("moved"):
            self._draw_dup_ghost(p, d)
        if d and d.get("mode") in ("move", "group") and d.get("moved"):
            self._draw_move_ghost(p, d)
        hint = self.drop_hint
        if hint:
            ok = hint["ok"]
            p.setPen(QPen(QColor("#5BD18B" if ok else "#E5484D"), 2, Qt.PenStyle.DashLine))
            p.setBrush(QColor(91, 209, 139, 60) if ok else QColor(229, 72, 77, 60))
            for gx, gy, gw, gh in hint["rects"]:
                p.drawRoundedRect(QRectF(gx, gy, max(4.0, gw), gh), 4, 4)
            if hint.get("hits"):                     # phần sẽ bị ghi đè
                p.setPen(QPen(QColor("#F5A524"), 2))
                p.setBrush(QBrush(QColor(245, 165, 36, 110), Qt.BrushStyle.BDiagPattern))
                for gx, gy, gw, gh in hint["hits"]:
                    p.drawRect(QRectF(gx, gy, max(2.0, gw), gh))
            if hint.get("line_x") is not None:       # điểm chèn
                p.setPen(QPen(QColor("#F5D90A"), 3))
                p.drawLine(QPointF(hint["line_x"], L.RULER_H), QPointF(hint["line_x"], self.height()))
            lab = hint.get("label") or ""
            if hint.get("start") is not None:          # thả media: điểm vào timeline (kiểu Premiere)
                lab = f"Vào {fmt_time(float(hint['start']))}" + (f"  ·  {lab}" if lab else "")
            if hint.get("rects") and lab:
                p.setFont(small); p.setPen(QColor("#FFFFFF"))
                gx, gy = hint["rects"][0][0], hint["rects"][0][1]
                p.drawText(QPointF(max(L.HEADER_W + 4, gx + 4), gy - 4), lab)
        self._draw_gaps(p)
        self._draw_readout(p)
        p.restore()
        # ---- thước thời gian
        p.fillRect(QRectF(0, 0, W, L.RULER_H), QColor(C["bg1"]))
        p.setPen(QPen(QColor(C["line"]), 1))
        p.drawLine(QPointF(0, L.RULER_H - 0.5), QPointF(W, L.RULER_H - 0.5))
        step = L.ruler_step(v.pps)
        sub = step / 5
        t = int(v.scroll / sub) * sub
        mono = QFont(T.FONT_MONO); mono.setPointSizeF(7.5)
        p.setFont(mono)
        k = int(round(t / sub))
        while v.t2x(t) < W:
            x = v.t2x(t)
            if x >= L.HEADER_W:
                major = k % 5 == 0
                p.setPen(QPen(QColor(C["dim"] if major else C["faint"]), 1))
                p.drawLine(QPointF(x, L.RULER_H - (10 if major else 5)), QPointF(x, L.RULER_H - 1))
                if major:
                    p.drawText(QPointF(x + 3, 12), fmt_time(t)[:5] if step >= 1 else fmt_time(t))
            t += sub
            k += 1
        for mk in proj.get("markers", []):
            x = v.t2x(mk["time"])
            if x < L.HEADER_W:
                continue
            beat = str(mk.get("label", "")).startswith("♪")
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(C["faint"] if beat else C["warn"]))
            if beat:
                p.drawRect(QRectF(x - 0.5, L.RULER_H - 6, 1.5, 6))
            else:
                p.drawPolygon(QPolygonF([QPointF(x - 5, L.RULER_H - 12), QPointF(x + 5, L.RULER_H - 12), QPointF(x, L.RULER_H - 4)]))
        # ô thời gian góc trái
        p.fillRect(QRectF(0, 0, L.HEADER_W - 1, L.RULER_H), QColor(C["bg0"]))
        tc = QFont(T.FONT_MONO); tc.setPointSizeF(9.5); tc.setBold(True)
        p.setFont(tc); p.setPen(QColor(C["accent2"]))
        p.drawText(QRectF(0, 0, L.HEADER_W - 1, L.RULER_H), Qt.AlignmentFlag.AlignCenter, fmt_time(self.playhead))
        # ---- playhead
        x = v.t2x(self.playhead)
        if x >= L.HEADER_W:
            p.setPen(QPen(QColor(C["accent"]), 1.5))
            p.drawLine(QPointF(x, L.RULER_H), QPointF(x, self.height()))
            p.setBrush(QColor(C["accent"])); p.setPen(Qt.PenStyle.NoPen)
            p.drawPolygon(QPolygonF([QPointF(x - 7, 2), QPointF(x + 7, 2), QPointF(x + 7, L.RULER_H - 9),
                                     QPointF(x, L.RULER_H - 1), QPointF(x - 7, L.RULER_H - 9)]))
        # vạch hết video
        xe = v.t2x(dur)
        if L.HEADER_W < xe < W:
            p.setPen(QPen(QColor(C["faint"]), 1, Qt.PenStyle.DashLine))
            p.drawLine(QPointF(xe, L.RULER_H), QPointF(xe, self.height()))

    # ------------------------------------------------------------ khoảng trống (đóng / chọn / rê chuột)
    def gap_at_pos(self, x: float, y: float) -> dict | None:
        """Khoảng trống giữa 2 clip dưới chuột trên 1 track: {"track", "a", "b"}."""
        if not self.proj or x < L.HEADER_W:
            return None
        row = self._row_at_y(y)
        if row is None or row["type"] != "track":
            return None
        g = L.gap_at(row["track"], self.view.x2t(x))
        return {"track": row["id"], "a": g[0], "b": g[1]} if g else None

    def close_gap(self, g: dict | None = None) -> bool:
        g = g or self.sel_gap
        if not g:
            return False
        self.sel_gap = None
        self.command.emit("gap_close", {"track": g["track"], "at": round((g["a"] + g["b"]) / 2, 4)})
        return True

    def close_all_gaps(self, track: str | None = None) -> bool:
        if not self.proj:
            return False
        if track is None:
            track = (self.sel_gap or {}).get("track")
        if track is None and self.selected:
            tr, _c = self.clip_by_id(self.selected)
            track = tr["id"] if tr else None
        track = track or self._base_id()
        if not track:
            return False
        self.sel_gap = None
        self.command.emit("gaps_close_all", {"track": track})
        return True

    def _draw_gaps(self, p: QPainter) -> None:
        rows = {r["id"]: r for r in L.rows(self.proj) if r["type"] == "track"}
        for g, sel in ((self.hover_gap, False), (self.sel_gap, True)):
            if not g or g["track"] not in rows:
                continue
            r = rows[g["track"]]
            x0, x1 = max(float(L.HEADER_W), self.view.t2x(g["a"])), self.view.t2x(g["b"])
            if x1 - x0 < 2:
                continue
            rect = QRectF(x0, r["y"] + 3, x1 - x0, r["h"] - 6)
            p.setPen(QPen(QColor("#60A5FA"), 2 if sel else 1, Qt.PenStyle.SolidLine if sel else Qt.PenStyle.DashLine))
            p.setBrush(QColor(59, 130, 246, 70 if sel else 30))
            p.drawRoundedRect(rect, 4, 4)
            if rect.width() > 46:
                p.setPen(QColor("#DBEAFE"))
                p.drawText(rect, Qt.AlignmentFlag.AlignCenter,
                           f"⇤ {g['b'] - g['a']:.2f}s" + ("\nShift+Del" if sel and rect.height() > 30 else ""))

    # ------------------------------------------------------------ kéo clip: track đích theo Y + bóng xem trước
    def _row_at_y(self, y: float) -> dict | None:
        return next((r for r in L.rows(self.proj) if r["type"] == "track" and r["y"] <= y < r["y"] + r["h"] + L.ROW_GAP),
                    None)

    def _update_move(self, d: dict, pos, t: float) -> None:
        """Mỗi lần chuột nhích: thời điểm (giữ đúng khoảng cách điểm nắm -> mép clip, có bắt dính) và TRACK ĐÍCH theo
        tọa độ Y thật của con trỏ (đi lên V2 rồi quay về V1 đều đúng). Con trỏ trên track khác loại (A1, chữ…) hoặc
        ngoài vùng track -> giữ track đích gần nhất. Dữ liệu dự án chưa đổi cho tới khi thả chuột."""
        c = d["orig"]
        ids = d.get("ids") or [c["id"]]
        new_start = L.snap_move(self.proj, self.view, c, t - d["grab"], self.playhead)
        earliest = min(float(self.clip_by_id(i)[1]["start"]) for i in ids if self.clip_by_id(i)[1])
        d["delta"] = max(new_start - float(c["start"]), -earliest)
        if d.get("tsel"):                             # Track Select: dời ngang cả nhóm, không chồng clip khác
            d["delta"] = min(d["hi"], max(d["lo"], d["delta"]))
            d["track_offset"] = 0
            d["target_track"] = d["track"]
            d["preview"] = {"start": float(c["start"]) + d["delta"]}
            return
        row = self._row_at_y(pos.y())
        if row is not None and row["kind"] == d["kind"]:
            same = [t_["id"] for t_ in self.proj["tracks"] if t_["kind"] == d["kind"]]
            off = same.index(row["id"]) - same.index(d["track"])
            fits = all(0 <= same.index(self.clip_by_id(i)[0]["id"]) + off < len(same) for i in ids
                       if self.clip_by_id(i)[0] and self.clip_by_id(i)[0]["kind"] == d["kind"])
            if fits:
                d["track_offset"] = off
        same = [t_["id"] for t_ in self.proj["tracks"] if t_["kind"] == d["kind"]]
        d["target_track"] = same[same.index(d["track"]) + int(d.get("track_offset", 0))]
        d["preview"] = {"start": float(c["start"]) + d["delta"]}

    def _ghost_rects(self, d: dict) -> list[tuple[QRectF, bool, str, str]]:
        """Bóng xem trước của các clip đang kéo / nhân bản: (khung ở ĐÚNG track + thời điểm đích, sẽ chèn đẩy?,
        tên, track đích)."""
        rows = {r["id"]: r for r in L.rows(self.proj) if r["type"] == "track"}
        moving = set(d.get("ids") or []) if d.get("mode") in ("move", "group") else set()
        out = []
        for cid in d.get("ids") or []:
            tr, c = self.clip_by_id(cid)
            if not tr:
                continue
            same = [t for t in self.proj["tracks"] if t["kind"] == tr["kind"]]
            j = same.index(tr) + (int(d.get("track_offset", 0)) if tr["kind"] == d.get("kind") else 0)
            if not 0 <= j < len(same):
                continue
            dst = same[j]
            r = rows.get(dst["id"])
            if r is None:
                continue
            n = dict(c)
            n["start"] = max(0.0, float(c["start"]) + float(d.get("delta", 0.0)))
            a, b = float(n["start"]), P.clip_end(n)
            clash = any(float(o["start"]) < b - 1e-6 and P.clip_end(o) > a + 1e-6 for o in dst["clips"]
                        if o["id"] not in moving)
            x, y, w, h = L.clip_rect(self.view, r, n)
            m = (self.proj.get("media") or {}).get(c.get("media", ""), {})
            out.append((QRectF(x, y, w, h), clash, c.get("name") or m.get("name") or c.get("text") or cid, dst["id"]))
        return out

    def _draw_move_ghost(self, p: QPainter, d: dict) -> None:
        ghosts = self._ghost_rects(d)
        rows = {r["id"]: r for r in L.rows(self.proj) if r["type"] == "track"}
        for tid in {g[3] for g in ghosts}:                # track đích sáng lên
            r = rows[tid]
            p.fillRect(QRectF(L.HEADER_W, r["y"], self.width() - L.HEADER_W, r["h"]), QColor(59, 130, 246, 38))
            p.fillRect(QRectF(0, r["y"], 4, r["h"]), QColor("#3B82F6"))
        small = QFont(p.font())
        for rect, clash, name, _tid in ghosts:
            col = QColor("#F59E0B") if clash else QColor("#3B82F6")
            fill = QColor(col)
            fill.setAlpha(110)
            p.setPen(QPen(col.lighter(130), 2))
            p.setBrush(fill)
            p.drawRoundedRect(rect, 4, 4)
            p.setFont(small)
            p.setPen(QColor("#FFFFFF"))
            p.drawText(rect.adjusted(6, 2, -4, 0), Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft,
                       (name if not clash else f"{name}  ·  chèn, đẩy clip sau"))

    # ------------------------------------------------------------ tự cuộn khi kéo sát mép
    # Tự cuộn kiểu CapCut: vào vùng mép (80 px) là cuộn; càng sát mép càng nhanh (bậc 2); ~60 khung/giây.
    AS_EDGE = 80.0               # px tính từ mép vùng clip (trái: sau cột tên track) / mép phải
    AS_MAX_PX_S = 1800.0         # tốc độ tối đa (điểm ảnh màn hình / giây) -> đổi ra giây theo mức zoom hiện tại
    AS_DRAG_MODES = ("move", "group", "dup", "trimL", "trimR")

    def _edge_speed(self, x: float) -> float:
        """Tốc độ cuộn ngang (px/s, âm = về đầu video) theo vị trí chuột; 0 = ngoài vùng mép."""
        e = self.AS_EDGE
        right = self.width() - e
        left = L.HEADER_W + e
        if x > right:
            k = min(1.0, (x - right) / e)
            return self.AS_MAX_PX_S * k * k
        if x < left:                                      # kể cả khi chuột lọt vào cột tên track / ra ngoài cửa sổ
            if self.view.scroll <= 0.0:
                return 0.0
            k = min(1.0, (left - x) / e)
            return -self.AS_MAX_PX_S * k * k
        return 0.0

    def _vertical_need(self, y: float) -> int:
        sa = self._scroll_area()
        if sa is None:
            return 0
        vis = self.visibleRegion().boundingRect()
        sb = sa.verticalScrollBar()
        if y < vis.top() + 28 and sb.value() > sb.minimum():
            return -1
        if y > vis.bottom() - 28 and sb.value() < sb.maximum():
            return 1
        return 0

    def _ensure_autoscroll(self) -> None:
        """Bật vòng cuộn (MỘT bộ đếm duy nhất) khi chuột đang kéo nằm trong vùng mép; ngoài vùng mép -> tắt ngay."""
        lp = getattr(self, "_last_drag_pos", None)
        if lp is None:
            return
        need = self._edge_speed(lp[0]) != 0.0 or self._vertical_need(lp[1]) != 0
        if getattr(self, "_as_timer", None) is None:
            self._as_timer = QTimer(self)
            self._as_timer.setInterval(16)                # ~60 khung/giây (tương đương requestAnimationFrame)
            self._as_timer.timeout.connect(self._autoscroll_tick)
        if need and not self._as_timer.isActive():
            import time as _t
            self._as_last = _t.monotonic()
            self._as_timer.start()
        elif not need and self._as_timer.isActive():
            self._as_timer.stop()

    def _stop_autoscroll(self) -> None:
        t = getattr(self, "_as_timer", None)
        if t is not None and t.isActive():
            t.stop()

    def _scroll_area(self):
        w = self.parentWidget()
        while w is not None and not hasattr(w, "verticalScrollBar"):
            w = w.parentWidget()
        return w

    def _autoscroll_tick(self, dt: float | None = None) -> None:
        import time as _t
        d = self.drag
        lp = getattr(self, "_last_drag_pos", None)
        if not d or d.get("mode") not in self.AS_DRAG_MODES or lp is None:
            self._stop_autoscroll()
            return
        now = _t.monotonic()
        if dt is None:
            dt = min(0.05, max(0.0, now - getattr(self, "_as_last", now)))   # bù khung chậm, không nhảy cóc
        self._as_last = now
        x, y, mods = lp
        moved = False
        v = self._edge_speed(x)
        if v:
            self.auto_fit = False
            self.view.scroll = max(0.0, self.view.scroll + v * dt / max(self.view.pps, 1e-6))   # không về thời gian âm
            moved = True
        vn = self._vertical_need(y)
        if vn:
            sb = self._scroll_area().verticalScrollBar()
            sb.setValue(sb.value() + vn * 10)
            moved = True
        if moved:                                         # chuột đứng yên ở mép: clip vẫn đi theo vùng đang cuộn
            self.mouseMoveEvent(_SynthMove(x, y, mods))
            self.update()
        else:
            self._stop_autoscroll()

    def hideEvent(self, e):                               # bị ẩn / đóng: dọn vòng tự cuộn
        self._stop_autoscroll()
        super().hideEvent(e)

    def cancel_drag(self) -> bool:
        """Esc khi đang kéo: hủy, mọi thứ về như trước khi nắm (dữ liệu dự án chưa bị đổi)."""
        d = self.drag
        if not d:
            return False
        if d.get("mode") == "rowh":
            self.set_track_height(d["id"], d["h0"], save=False)
        self.drag = None
        self._last_drag_pos = None
        self._stop_autoscroll()
        self.setCursor(Qt.CursorShape.ArrowCursor)
        self.update()
        return True

    # ------------------------------------------------------------ Ripple Insert (track nền V1)
    def _base_id(self) -> str | None:
        return next((t["id"] for t in (self.proj or {}).get("tracks", []) if t["kind"] == "video"), None)

    def _track_offset(self, src: str, dst: str) -> int:
        """Bậc giữa 2 track cùng loại theo thứ tự lưu (như lệnh clips_move)."""
        tr_s = next(t for t in self.proj["tracks"] if t["id"] == src)
        same = [t["id"] for t in self.proj["tracks"] if t["kind"] == tr_s["kind"]]
        return same.index(dst) - same.index(src) if dst in same else 0

    # ------------------------------------------------------------ thời lượng chuyển cảnh (kéo mép khối cam)
    def trans_max(self, c: dict) -> float:
        """Tối đa: 3 s, ngắn hơn clip; kiểu 'giữa 2 clip' còn phải ngắn hơn clip liền trước."""
        from .. import transitions as TR
        mx = min(TR.MAX_DUR, P.clip_duration(c) - 0.05)
        if TR.is_xfade((c.get("trans_in") or {}).get("kind")):
            base = next((t for t in self.proj["tracks"] if t["kind"] == "video"), None)
            prev = [o for o in (base or {}).get("clips", []) if abs(P.clip_end(o) - float(c["start"])) < 0.02]
            if prev:
                mx = min(mx, P.clip_duration(prev[0]) - 0.05)
        return max(TR.MIN_DUR, mx)

    def trans_handle_at(self, x: float, y: float) -> dict | None:
        """Clip trên V1 có mép phải khối chuyển cảnh nằm dưới chuột (±5 px)."""
        if not self.proj or self.tool != "pointer":
            return None
        base = next((t for t in self.proj["tracks"] if t["kind"] == "video"), None)
        row = next((r for r in L.rows(self.proj) if r["type"] == "track" and base is not None
                    and r["id"] == base["id"]), None)
        if row is None or not (row["y"] + 15 <= y <= row["y"] + row["h"]):
            return None
        for c in base["clips"]:
            tr = c.get("trans_in")
            if not tr:
                continue
            cx, _cy, cw, _ch = L.clip_rect(self.view, row, c)
            ex = cx + min(cw, max(8.0, float(tr.get("duration", 0.35)) * self.view.pps))
            if abs(x - ex) <= 5 and ex - cx >= L.EDGE_PX + 3:
                return c
        return None

    def _fx_menu(self, m: QMenu, ids: list[str]) -> dict:
        """Menu con 'Gỡ hiệu ứng ›' liệt kê đúng hiệu ứng các clip đang có -> {action: tham số clip_fx_clear}."""
        names = {"trans": "Chuyển cảnh", "lut": "Bộ lọc (LUT)", "color": "Chỉnh màu / bộ lọc cơ bản",
                 "kb": "Ken Burns", "speed": "Tốc độ (về 1x)"}
        count: dict[str, list[str]] = {}
        for cid in ids:
            _tr, c = self.clip_by_id(cid)
            for key, _txt, _tip in L.clip_badges(c or {}):
                count.setdefault(key, []).append(cid)
        if not count:
            return {}
        m.addSeparator()
        sub = m.addMenu("Gỡ hiệu ứng")
        out = {}
        many = len(ids) > 1
        for key in ("trans", "lut", "color", "kb", "speed"):
            if key in count:
                lab = names[key] + (f"  ({len(count[key])} clip)" if many else "")
                out[sub.addAction(lab)] = {"clips": count[key], "what": [key]}
        if len(count) > 1 or many:
            sub.addSeparator()
            allc = sorted({c for v in count.values() for c in v})
            out[sub.addAction("Gỡ tất cả hiệu ứng" + (f" ({len(allc)} clip)" if many else ""))] = \
                {"clips": allc, "what": sorted(count)}
        return out

    @staticmethod
    def _draw_badges(p: QPainter, rect: QRectF, badges: list) -> float:
        """Nhãn hiệu ứng (LỌC, MÀU, ↔, KB, 2x) canh phải trên thanh tiêu đề clip. Trả bề rộng đã dùng."""
        f = QFont(p.font())
        f.setPointSizeF(max(6.0, f.pointSizeF() * 0.85))
        f.setBold(True)
        fm = QFontMetrics(f)
        x = rect.right() - 3
        used = 0.0
        p.setFont(f)
        for key, txt, _tip in reversed(badges):
            w = fm.horizontalAdvance(txt) + 8
            if x - w < rect.x() + 24:                 # clip quá ngắn: bỏ bớt nhãn, không đè chữ
                break
            br = QRectF(x - w, rect.y() + 1.5, w, 12)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(L.BADGE_COLORS.get(key, "#64748B")))
            p.drawRoundedRect(br, 3, 3)
            p.setPen(QColor("#FFFFFF"))
            p.drawText(br, Qt.AlignmentFlag.AlignCenter, txt)
            x -= w + 3
            used += w + 3
        return used

    def badges_at(self, x: float, y: float) -> str:
        """Mô tả hiệu ứng của clip dưới chuột (tooltip khi rê lên nhãn)."""
        h = L.hit_test(self.proj, self.view, x, y)
        if h["zone"] not in ("left", "right", "body"):
            return ""
        _tr, c = self.clip_by_id(h["clip"])
        return "\n".join(t for _k, _s, t in L.clip_badges(c or {}))

    # ------------------------------------------------------------ số giây khi kéo (kiểu Premiere)
    def drag_readout(self) -> tuple[float, float, list[str]] | None:
        """(x, y, các dòng chữ) hiển thị khi đang kéo: điểm vào timeline, độ dời, thời lượng. None = không kéo."""
        d, proj = self.drag, self.proj
        if not proj:
            return None
        rows = {r["id"]: r for r in L.rows(proj) if r["type"] == "track"}
        if d and d.get("moved") and d.get("mode") in ("move", "trimL", "trimR", "group", "dup"):
            c = d["orig"]
            mode = d["mode"]
            if mode == "move":
                cd = dict(c, **d.get("preview", {}))
                start, delta = float(cd["start"]), float(cd["start"]) - float(c["start"])
                lines = [f"Vào: {fmt_time(start)}", f"{'+' if delta >= 0 else '−'}{abs(delta):.2f} s"]
                if d.get("target_track") and d["target_track"] != d["track"]:
                    lines[1] += f"  ·  {d['target_track']}"
                row = rows.get(d.get("target_track") or d["track"])
            elif mode in ("group", "dup"):
                start = max(0.0, float(c["start"]) + float(d.get("delta", 0.0)))
                delta = float(d.get("delta", 0.0))
                lines = [f"Vào: {fmt_time(start)}", f"{'+' if delta >= 0 else '−'}{abs(delta):.2f} s"
                         + (f"  ·  {len(d['ids'])} clip" if len(d.get("ids", [])) > 1 else "")]
                if mode == "dup":
                    lines[0] = "Bản sao " + lines[0].lower()
                row = rows.get(d["track"])
            else:
                cd = dict(c, **d.get("preview", {}))
                start = float(cd["start"])
                dur = P.clip_duration(cd)
                lines = ([f"Đầu: {fmt_time(start)}"] if mode == "trimL" else [f"Cuối: {fmt_time(P.clip_end(cd))}"]) \
                    + [f"Dài: {dur:.2f} s"]
                if mode == "trimR":
                    start = P.clip_end(cd)
                row = rows.get(d["track"])
            if row is None:
                return None
            return self.view.t2x(start), row["y"], lines
        return None                                       # chuyển cảnh / thả media: tự ghi số giây chỗ khác

    def _draw_readout(self, p: QPainter) -> None:
        ro = self.drag_readout()
        if not ro:
            return
        x, y, lines = ro
        if x < L.HEADER_W:
            x = float(L.HEADER_W)
        p.setPen(QPen(QColor("#FDE68A"), 1, Qt.PenStyle.DashLine))      # vạch điểm vào chạy dọc timeline
        p.drawLine(QPointF(x, L.RULER_H), QPointF(x, self.height()))
        f = QFont(p.font())
        f.setBold(True)
        p.setFont(f)
        fm = QFontMetrics(f)
        w = max(fm.horizontalAdvance(t) for t in lines) + 14
        hgt = fm.height() * len(lines) + 8
        bx = min(max(float(L.HEADER_W) + 2, x + 6), max(float(L.HEADER_W) + 2, self.width() - w - 4))
        by = max(float(L.RULER_H) + 2, y - hgt - 2)
        box = QRectF(bx, by, w, hgt)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(15, 23, 42, 230))
        p.drawRoundedRect(box, 5, 5)
        p.setPen(QColor("#FDE68A"))
        for i, t in enumerate(lines):
            p.drawText(QRectF(bx + 7, by + 4 + i * fm.height(), w - 10, fm.height()),
                       Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, t)

    def _dup_rects(self, d: dict) -> list[tuple[QRectF, bool]]:
        """Vị trí bản sao khi Ctrl + kéo: (khung, có chồng clip khác không)."""
        rows = {r["id"]: r for r in L.rows(self.proj) if r["type"] == "track"}
        out = []
        for cid in d["ids"]:
            tr, c = self.clip_by_id(cid)
            if not tr:
                continue
            same = [t for t in self.proj["tracks"] if t["kind"] == tr["kind"]]
            j = same.index(tr) + (int(d["track_offset"]) if tr["kind"] == d.get("kind") else 0)
            if not 0 <= j < len(same):
                continue
            dst = same[j]
            r = rows.get(dst["id"])
            if r is None:
                continue
            n = dict(c)
            n["start"] = max(0.0, float(c["start"]) + d["delta"])
            a, b = float(n["start"]), P.clip_end(n)
            clash = any(float(o["start"]) < b - 1e-6 and P.clip_end(o) > a + 1e-6 for o in dst["clips"])
            x, y, w, h = L.clip_rect(self.view, r, n)
            out.append((QRectF(x, y, w, h), clash))
        return out

    def _draw_dup_ghost(self, p: QPainter, d: dict) -> None:
        for rect, clash in self._dup_rects(d):
            col = QColor("#F59E0B") if clash else QColor("#5BD18B")   # cam = sẽ chèn và đẩy clip sau
            p.setPen(QPen(col, 2, Qt.PenStyle.DashLine))
            fill = QColor(col)
            fill.setAlpha(70)
            p.setBrush(fill)
            p.drawRoundedRect(rect, 4, 4)
            p.setPen(QColor("#FFFFFF"))
            p.drawText(rect.adjusted(6, 0, -4, 0), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                       "+ bản sao" if not clash else "+ bản sao (chèn, đẩy clip sau)")

    def _draw_clip(self, c: dict) -> dict:
        """Ban sao clip voi gia tri xem truoc khi dang keo."""
        d = self.drag
        if d and d.get("mode") == "trdur" and d.get("clip") == c["id"] and c.get("trans_in"):
            n = dict(c)
            n["trans_in"] = {**c["trans_in"], "duration": d["dur"]}
            return n
        if d and d.get("clip") == c["id"] and d["mode"] in ("trimL", "trimR"):
            n = dict(c)
            n.update(d.get("preview", {}))
            return n
        return c

    # ------------------------------------------------------------ chuot
    def _on_playhead(self, x: float, y: float) -> bool:
        return (self.tool == "pointer" and x >= L.HEADER_W and y > L.RULER_H
                and abs(x - self.view.t2x(self.playhead)) <= 4)

    def scrub_time(self, t: float, free: bool = False) -> float:
        """Thời điểm tua: bắt dính đầu/cuối clip, mốc và 0 (trong 8 px); free=True (Shift) -> không bắt dính."""
        t = max(0.0, float(t))
        if free or not self.proj:
            return t
        pts = [p for p in L.snap_points(self.proj, None, 0.0)]
        return max(0.0, L.snap(t, pts, self.view))

    def _add_track_hit(self, x: float, y: float):
        ay = add_row_y(self.proj)
        for i, kind in enumerate(("video", "audio")):
            bx, by, bw, bh = add_btn_box(ay, i)
            if bx <= x < bx + bw and by <= y < by + bh:
                return kind
        return None

    def mousePressEvent(self, e):
        if not self.proj or e.button() != Qt.MouseButton.LeftButton:
            return
        self.setFocus()
        pos = e.position()
        ctrl, shift = _mods(e)
        if self.tool == 'hand' and pos.x() >= L.HEADER_W:
            self.drag = {'mode': 'pan', 'x': pos.x(), 'scroll': self.view.scroll}
            return
        if self.tool in TRACK_SELECT_TOOLS and pos.x() >= L.HEADER_W and pos.y() >= L.RULER_H:
            h0 = L.hit_test(self.proj, self.view, pos.x(), pos.y())
            if h0["zone"] not in ("ruler", "header", "none", "caption"):
                self._start_track_select(pos, h0, shift)
                return
        if self.tool == 'zoom_in' and pos.x() >= L.HEADER_W:
            self.auto_fit = False
            L.zoom_at(self.view, 1.4, pos.x())
            self.update()
            return
        kind = self._add_track_hit(pos.x(), pos.y())
        if kind:
            self.command.emit("track_add", {"kind": kind})
            return
        if L.header_edge_at(pos.x(), pos.y()):          # kéo mép phải bảng tên track -> đổi bề rộng
            self.drag = {"mode": "hdrw", "x0": pos.x(), "w0": L.HEADER_W}
            return
        er = L.row_edge_at(self.proj, pos.x(), pos.y())
        if er is not None:                             # kéo mép dưới đầu track -> đổi độ cao track
            self.drag = {"mode": "rowh", "id": er["id"], "y0": pos.y(), "h0": er["h"]}
            return
        tc = self.trans_handle_at(pos.x(), pos.y())
        if tc is not None:                             # kéo mép khối chuyển cảnh -> đổi thời lượng
            self.set_selection([tc["id"]], tc["id"])
            self.drag = {"mode": "trdur", "clip": tc["id"], "kind": tc["trans_in"].get("kind"),
                         "x0": self.view.t2x(float(tc["start"])), "dur": float(tc["trans_in"].get("duration", 0.35)),
                         "dur0": float(tc["trans_in"].get("duration", 0.35)), "max": self.trans_max(tc)}
            self.update()
            return
        h = L.hit_test(self.proj, self.view, pos.x(), pos.y())
        z = h["zone"]
        if self._on_playhead(pos.x(), pos.y()):
            # nắm vạch đầu phát (kể cả khi nằm trên clip): kéo = tua, KHÔNG dời clip; bấm rồi thả tại chỗ = bấm bình
            # thường (chọn clip dưới vạch / đặt đầu phát)
            self.drag = {"mode": "scrub_pending", "x": pos.x(), "y": pos.y(), "ctrl": ctrl, "shift": shift}
            return
        if z == 'header':
            for row in L.rows(self.proj):
                if row['type'] in ('track', 'captions') and row['y'] <= pos.y() < row['y'] + row['h']:
                    key = btn_at(row, pos.x(), pos.y())
                    if key == "target":
                        if not btn_on(self.proj, row, key):
                            self.command.emit("track_target", {"track": row["id"]})
                    elif key:
                        self.command.emit('track_set', {'track': row['id'], key: not btn_on(self.proj, row, key)})
            return
        if z == "ruler":
            self.drag = {"mode": "scrub"}
            self.set_playhead(self.scrub_time(h["time"], shift), emit=True)
        elif z in ("left", "right", "body"):
            tr, c = self.clip_by_id(h["clip"])
            cid = c["id"]
            if ctrl and self.tool == "pointer":
                # Ctrl + KÉO = nhân bản (bản sao đặt chỗ thả); Ctrl + BẤM (không kéo) = thêm/bỏ khỏi nhóm chọn
                ids = self.selection() if cid in self.selection() else [cid]
                self.drag = {"mode": "dup_pending", "ids": ids, "clip": cid, "orig": dict(c), "track": tr["id"],
                             "kind": tr["kind"], "grab": h["time"] - float(c["start"]), "delta": 0.0,
                             "track_offset": 0, "moved": False, "x": pos.x(), "y": pos.y()}
                return
            if ctrl:                                   # Ctrl+Click: thêm / bỏ khỏi nhóm chọn
                cur = self.selection()
                if cid in cur:
                    cur.remove(cid)
                    self.set_selection(cur, cur[-1] if cur else None)
                else:
                    self.set_selection(cur + [cid], cid)
                return
            if shift and self.selected:                # Shift+Click: chọn theo khoảng
                self.set_selection(self._range_select(self.selected, cid), cid)
                return
            group = [x for x in self.selection() if x != cid]
            if cid in self.selection() and group and z == "body" and not tr.get("locked"):
                # kéo 1 clip trong nhóm đang chọn -> di chuyển cả nhóm
                self.selected = cid
                self.selectionChanged.emit(cid)
                ids = self.selection()
                locked = [i for i in ids if (self.clip_by_id(i)[0] or {}).get("locked")]
                if locked:
                    self.update()
                    return
                self.drag = {"mode": "group", "ids": ids, "clip": cid, "orig": dict(c), "track": tr["id"],
                             "kind": tr["kind"], "grab": h["time"] - float(c["start"]), "delta": 0.0,
                             "track_offset": 0, "moved": False, "target_track": tr["id"], "x": pos.x(), "y": pos.y()}
                self.update()
                return
            self.set_selection([cid], cid)
            if tr.get('locked'):
                self.update()
                return
            if self.tool == 'cut':
                self.command.emit('clip_split', {'clip': cid, 'at': h['time']})
                return
            mode = {"left": "trimL", "right": "trimR", "body": "move"}[z]
            self.drag = {"mode": mode, "clip": cid, "orig": dict(c), "track": tr["id"], "kind": tr["kind"],
                         "grab": h["time"] - float(c["start"]), "preview": {}, "target_track": tr["id"], "moved": False,
                         "ids": [cid], "delta": 0.0, "track_offset": 0, "x": pos.x(), "y": pos.y()}
        else:
            if z in ("row", "caption", "empty"):
                # kéo trên vùng trống = khung chọn; bấm rồi thả tại chỗ = đặt đầu phát
                self.drag = {"mode": "band", "x0": pos.x(), "y0": pos.y(), "x1": pos.x(), "y1": pos.y(),
                             "add": ctrl or shift, "moved": False, "time": h.get("time"), "zone": z}
            elif self.selection():
                self.set_selection([], None)
        self.update()

    def mouseMoveEvent(self, e):
        if not self.proj:
            return
        pos = e.position()
        d = self.drag
        if d and d['mode'] == 'pan':
            self.view.scroll = max(0, d['scroll'] - (pos.x() - d['x']) / self.view.pps)
            self.update()
            return
        if d and d["mode"] == "rowh":
            self.set_track_height(d["id"], d["h0"] + (pos.y() - d["y0"]), save=False)
            return
        if d and d["mode"] == "hdrw":
            self.set_header_width(d["w0"] + (pos.x() - d["x0"]), save=False)
            return
        if d and d["mode"] == "trdur":
            d["dur"] = round(min(d["max"], max(0.1, (pos.x() - d["x0"]) / self.view.pps)), 2)
            self.update()
            return
        if not d:
            hg = self.gap_at_pos(pos.x(), pos.y())
            if hg != self.hover_gap:
                self.hover_gap = hg
                self.update()
        if not d and self.trans_handle_at(pos.x(), pos.y()) is not None:
            self.setToolTip("Kéo để đổi thời lượng chuyển cảnh (0.1 – 3 giây)")
            self.setCursor(Qt.CursorShape.SizeHorCursor)
            return
        if not d and L.header_edge_at(pos.x(), pos.y()):
            self.setToolTip("Kéo trái / phải để đổi bề rộng bảng tên track • nhấp đúp: về mặc định")
            self.setCursor(Qt.CursorShape.SplitHCursor)
            return
        if not d and L.row_edge_at(self.proj, pos.x(), pos.y()) is not None:
            self.setToolTip("Kéo lên/xuống để chỉnh độ cao track • nhấp đúp: về mặc định")
            self.setCursor(Qt.CursorShape.SizeVerCursor)
            return
        if not d:
            h = L.hit_test(self.proj, self.view, pos.x(), pos.y())
            tip = ''
            if h['zone'] == 'header':
                for row in L.rows(self.proj):
                    if row['type'] in ('track', 'captions') and row['y'] <= pos.y() < row['y'] + row['h']:
                        key = btn_at(row, pos.x(), pos.y())
                        if key:
                            tip = next(b[3] for b in TRACK_BTNS[row['kind']] if b[0] == key)
                        else:
                            tip = "Chuột phải: thêm / đổi tên / sắp xếp / xóa track"
            elif self._add_track_hit(pos.x(), pos.y()):
                tip = "Thêm track mới"
            elif self.hover_gap:
                tip = (f"Khoảng trống {self.hover_gap['b'] - self.hover_gap['a']:.2f} s — bấm để chọn rồi Shift+Del, "
                       "hoặc chuột phải › Đóng khoảng trống")
            elif h['zone'] in ('left', 'right', 'body'):
                tip = self.badges_at(pos.x(), pos.y())     # rê lên clip: hiệu ứng đang áp
            if self._on_playhead(pos.x(), pos.y()):
                tip = "Kéo để tua (bắt dính đầu/cuối clip; giữ Shift để tua tự do)"
            self.setToolTip(tip)
            self.setCursor(Qt.CursorShape.SizeHorCursor if h["zone"] in ("left", "right")
                           or self._on_playhead(pos.x(), pos.y()) else Qt.CursorShape.ArrowCursor)
            return
        t = self.view.x2t(pos.x())
        if d["mode"] == "scrub_pending":
            if abs(pos.x() - d["x"]) < 3:
                return
            d["mode"] = "scrub"
        if d["mode"] == "scrub":
            self.set_playhead(self.scrub_time(t, _mods(e)[1]), emit=True)
            return
        if d["mode"] == "band":
            d["x1"], d["y1"] = pos.x(), pos.y()
            if abs(d["x1"] - d["x0"]) + abs(d["y1"] - d["y0"]) > 4:
                d["moved"] = True
            self.update()
            return
        if d["mode"] == "dup_pending":
            if abs(pos.x() - d["x"]) + abs(pos.y() - d["y"]) < 5:
                return
            d["mode"] = "dup"
            self.setCursor(Qt.CursorShape.DragCopyCursor)
        c = d["orig"]
        if d["mode"] in ("move", "group") and not d.get("moved"):
            if abs(pos.x() - d.get("x", pos.x())) + abs(pos.y() - d.get("y", pos.y())) < 3:
                return                                   # rung tay khi bấm: chưa tính là kéo
        d["moved"] = True
        self._last_drag_pos = (float(pos.x()), float(pos.y()), e.modifiers())
        self._ensure_autoscroll()
        if d["mode"] in ("move", "group", "dup"):
            self._update_move(d, pos, t)
            self.update()
            return
        pts = L.snap_points(self.proj, c["id"], self.playhead)
        if d["mode"] == "trimL":
            sp = float(c.get("speed", 1.0))
            end = P.clip_end(c)
            ns = L.snap(max(0.0, t), pts, self.view)
            ns = min(ns, end - 0.1)
            if c.get("kind") in ("text", "text3d", "stk"):
                d["preview"] = {"start": ns, "duration": end - ns}
            else:
                if d["track"] == self._base_id():      # V1: kéo dài về trước không đè clip liền trước
                    tr0 = next(t for t in self.proj["tracks"] if t["id"] == d["track"])
                    prev = max((P.clip_end(o) for o in tr0["clips"]
                                if o["id"] != c["id"] and P.clip_end(o) <= float(c["start"]) + 1e-3), default=0.0)
                    ns = max(ns, prev)
                si = float(c["src_in"]) + (ns - float(c["start"])) * sp
                if si < 0:
                    ns, si = float(c["start"]) - float(c["src_in"]) / sp, 0.0
                d["preview"] = {"start": ns, "src_in": si}
        elif d["mode"] == "trimR":
            sp = float(c.get("speed", 1.0))
            ne = L.snap(t, pts, self.view)
            ne = max(ne, float(c["start"]) + 0.1)
            if c.get("kind") in ("text", "text3d", "stk"):
                d["preview"] = {"duration": ne - float(c["start"])}
            else:
                so = float(c["src_in"]) + (ne - float(c["start"])) * sp
                m = self.proj["media"].get(c["media"], {})
                if m.get("kind") != "image":
                    so = min(so, float(m.get("duration", so)))
                d["preview"] = {"src_out": so}
        self.update()

    def mouseDoubleClickEvent(self, e):
        if self.proj and e.button() == Qt.MouseButton.LeftButton:
            if L.header_edge_at(e.position().x(), e.position().y()):   # nhấp đúp mép bảng tên -> bề rộng mặc định
                self.drag = None
                self.set_header_width(L.HEADER_DEFAULT_W)
                return
            er = L.row_edge_at(self.proj, e.position().x(), e.position().y())
            if er is not None:                         # nhấp đúp mép track -> độ cao mặc định
                self.drag = None
                self.set_track_height(er["id"], None)
                return
        super().mouseDoubleClickEvent(e)

    # ------------------------------------------------------------ độ cao track (chỉ hiển thị)
    def set_track_height(self, tid: str, h, save: bool = True) -> None:
        if h is None:
            L.TRACK_H.pop(tid, None)
        else:
            lo = L.CAP_MIN_H if tid == "CAP" else L.MIN_H
            L.TRACK_H[tid] = int(min(L.MAX_H, max(lo, h)))
        if self.proj:
            self.setMinimumHeight(max(230, int(add_row_y(self.proj)) + ADD_ROW_H + 12))
        self.update()
        if save:
            save_track_heights()

    def set_header_width(self, w, save: bool = True) -> None:
        """Bề rộng bảng tên track (160–240 px). Giữ nguyên thời điểm ở mép trái vùng clip (không nhảy hình)."""
        L.set_header_w(w)
        if self.auto_fit:
            self.fit_view()
        self.update()
        if save:
            save_track_heights()

    def set_all_track_heights(self, h) -> None:
        if not self.proj:
            return
        for r in L.rows(self.proj):
            self.set_track_height(r["id"], h, save=False)
        save_track_heights()

    def mouseReleaseEvent(self, e):
        d, self.drag = self.drag, None
        self._last_drag_pos = None
        self._stop_autoscroll()
        if d and d["mode"] in ("rowh", "hdrw"):
            save_track_heights()
            return
        if d and d["mode"] == "trdur":
            if abs(d["dur"] - d["dur0"]) >= 0.01:
                self.command.emit("part_transition", {"clip": d["clip"], "kind": d["kind"], "duration": d["dur"]})
            self.update()
            return
        if d and d["mode"] == "dup_pending":         # Ctrl + bấm (không kéo): thêm / bỏ khỏi nhóm chọn như cũ
            cid = d["clip"]
            cur = self.selection()
            if cid in cur:
                cur.remove(cid)
                self.set_selection(cur, cur[-1] if cur else None)
            else:
                self.set_selection(cur + [cid], cid)
            self.update()
            return
        if d and d["mode"] == "dup":                 # Ctrl + kéo: nhân bản tại chỗ thả (1 lần Hoàn tác)
            self.setCursor(Qt.CursorShape.ArrowCursor)
            if abs(d["delta"]) > 1e-3 or d["track_offset"]:
                earliest = min(float(self.clip_by_id(i)[1]["start"]) for i in d["ids"])
                args = {"clips": d["ids"], "at": round(max(0.0, earliest + d["delta"]), 3), "mode": "insert"}
                if d["track_offset"]:
                    args["track_offset"] = d["track_offset"]
                    args["offset_kind"] = d.get("kind")
                self.command.emit("clips_duplicate", args)
            self.update()
            return
        if d and d["mode"] == "scrub_pending":       # không kéo: xử lý như cú bấm bình thường tại chỗ đó
            h = L.hit_test(self.proj, self.view, d["x"], d["y"])
            if h["zone"] in ("left", "right", "body"):
                cid = h["clip"]
                if d["ctrl"]:
                    cur = self.selection()
                    if cid in cur:
                        cur.remove(cid)
                        self.set_selection(cur, cur[-1] if cur else None)
                    else:
                        self.set_selection(cur + [cid], cid)
                elif d["shift"] and self.selected:
                    self.set_selection(self._range_select(self.selected, cid), cid)
                else:
                    self.set_selection([cid], cid)
            elif not d["ctrl"] and not d["shift"]:
                self.set_selection([], None)
            self.update()
            return
        if d and d["mode"] == "band":
            if d["moved"]:
                self._band_select(d["x0"], d["y0"], d["x1"], d["y1"], d["add"])
            else:
                if not d["add"] and self.selection():
                    self.set_selection([], None)
                self.sel_gap = self.gap_at_pos(d["x0"], d["y0"]) if d["zone"] == "row" else None
                if d.get("time") is not None and d["zone"] in ("row", "caption"):
                    self.set_playhead(max(0.0, d["time"]), emit=True)
            self.update()
            return
        if d and d["mode"] == "group" and d.get("tsel"):
            if d.get("moved") and abs(d["delta"]) > 1e-3:   # Track Select: dời cả nhóm giữ khoảng cách (1 lần Hoàn tác)
                self.command.emit("clips_move", {"clips": d["ids"], "delta": round(d["delta"], 3), "mode": ""})
            self.update()
            return
        if d and d["mode"] == "group":
            if not d.get("moved"):                   # bấm (không kéo) 1 clip trong nhóm -> chỉ chọn clip đó
                self.set_selection([d["clip"]], d["clip"])
            elif abs(d["delta"]) > 1e-3 or d["track_offset"]:
                args = {"clips": d["ids"], "delta": round(d["delta"], 3), "mode": "insert"}   # Ripple Insert
                if d["track_offset"]:
                    args["track_offset"] = d["track_offset"]
                    args["offset_kind"] = d.get("kind")
                self.command.emit("clips_move", args)
            self.update()
            return
        if not d or d["mode"] in ("scrub", 'pan') or not d.get("moved"):
            self.update()
            return
        pv, c = d["preview"], d["orig"]
        cid = c["id"]
        if not pv:
            self.update()
            return
        if c.get("kind") in ("text", "text3d", "stk"):
            args = {"clip": cid}
            args.update({k: round(v, 3) for k, v in pv.items() if k in ("start", "duration")})
            self.command.emit("text3d_set" if c.get("kind") in ("text3d", "stk") else "text_set", args)
        elif d["mode"] == "move":
            # Ripple Insert: thả lên clip khác -> chia clip tại điểm chèn, đẩy clip phía sau trên track đích sang phải;
            # chỗ cũ giữ khoảng trống. Thả vào chỗ trống -> chỉ dời như cũ.
            off = int(d.get("track_offset", 0))
            if abs(d.get("delta", 0.0)) > 1e-3 or off:          # track + thời điểm cập nhật trong CÙNG 1 lệnh
                args = {"clips": [cid], "delta": round(d["delta"], 3), "mode": "insert"}
                if off:
                    args["track_offset"] = off
                    args["offset_kind"] = d.get("kind")
                self.command.emit("clips_move", args)
        elif d["mode"] == "trimL":
            self.batch.emit([{"cmd": "clip_trim", "args": {"clip": cid, "src_in": round(pv["src_in"], 3)}},
                             {"cmd": "clip_move", "args": {"clip": cid, "start": round(pv["start"], 3)}}])
        elif d["mode"] == "trimR":
            ops = [{"cmd": "clip_trim", "args": {"clip": cid, "src_out": round(pv["src_out"], 3)}}]
            if d["track"] == self._base_id():          # V1: kéo dài đè clip sau -> đẩy các clip phía sau ra
                tr0 = next(t for t in self.proj["tracks"] if t["id"] == d["track"])
                sp = float(c.get("speed", 1.0)) or 1.0
                new_end = float(c["start"]) + (float(pv["src_out"]) - float(c["src_in"])) / sp
                after = [o for o in tr0["clips"] if o["id"] != cid and float(o["start"]) >= P.clip_end(c) - 1e-3]
                nxt = min((float(o["start"]) for o in after), default=None)
                if nxt is not None and new_end > nxt + 1e-3:
                    ops.insert(0, {"cmd": "clips_move", "args": {"clips": [o["id"] for o in after],
                                                                 "delta": round(new_end - nxt, 3)}})
            if len(ops) == 1:
                self.command.emit(ops[0]["cmd"], ops[0]["args"])
            else:
                self.batch.emit(ops)
        self.update()

    def wheelEvent(self, e):
        dy = e.angleDelta().y()
        if e.modifiers() & Qt.KeyboardModifier.ControlModifier:
            self.auto_fit = False
            L.zoom_at(self.view, 1.2 if dy > 0 else 1 / 1.2, e.position().x())
        else:
            self.view.scroll = max(0.0, self.view.scroll - dy / 120.0 * (80 / self.view.pps))
        self.update()

    # ------------------------------------------------------------ phim / menu
    def keyPressEvent(self, e):
        k = e.key()
        if k == Qt.Key.Key_Escape and self.drag and self.cancel_drag():
            return
        ctrl, shift = _mods(e)
        sel = self.selection()
        if ctrl and k == Qt.Key.Key_A:
            self.select_all()
        elif ctrl and k == Qt.Key.Key_C and sel:
            self.copy_selection()
        elif ctrl and k == Qt.Key.Key_V:
            self.paste()
        elif k == Qt.Key.Key_Escape and sel:
            self.set_selection([], None)
        elif k == Qt.Key.Key_S and not ctrl and self.selected:
            self.split_selected()
        elif k in (Qt.Key.Key_Delete, Qt.Key.Key_Backspace) and shift and self.sel_gap and not sel:
            self.close_gap()                              # Shift+Del trên khoảng trống đang chọn: đóng khoảng trống
        elif k in (Qt.Key.Key_Delete, Qt.Key.Key_Backspace) and sel:
            self.delete_selection(ripple=shift)
        elif k == Qt.Key.Key_Left:
            self.set_playhead(self.playhead - (1.0 if shift else 1 / 30), True)
        elif k == Qt.Key.Key_Right:
            self.set_playhead(self.playhead + (1.0 if shift else 1 / 30), True)
        elif k == Qt.Key.Key_Home:
            self.set_playhead(0.0, True)
        elif k == Qt.Key.Key_Z and not ctrl:
            self.auto_fit = True
            self.fit_view()
        else:
            super().keyPressEvent(e)

    def delete_selection(self, ripple: bool = False):
        sel = self.selection()
        if len(sel) == 1:
            self.command.emit("clip_delete", {"clip": sel[0], "ripple": ripple})
        elif sel:
            self.command.emit("clips_delete", {"clips": sel, "ripple": ripple})

    def copy_selection(self):
        self.clipboard = list(self.selection())

    def paste(self):
        ids = {c["id"] for t in (self.proj or {}).get("tracks", []) for c in t["clips"]}
        clip = [c for c in self.clipboard if c in ids]
        if clip:
            self.command.emit("clips_duplicate", {"clips": clip, "at": round(self.playhead, 3), "mode": "insert"})

    def split_selected(self):
        if not self.selected:
            return
        self.command.emit("clip_split", {"clip": self.selected, "at": round(self.playhead, 3)})

    def contextMenuEvent(self, e):
        if not self.proj:
            return
        x, y = e.pos().x(), e.pos().y()
        h = L.hit_test(self.proj, self.view, x, y)
        if h["zone"] == "header":
            row = next((r for r in L.rows(self.proj) if r["type"] == "track" and r["y"] <= y < r["y"] + r["h"]), None)
            self.track_menu(row, e.globalPos())
            return
        if h["zone"] not in ("left", "right", "body"):
            m = QMenu(self)
            a_v = m.addAction("+ Thêm track video")
            a_a = m.addAction("+ Thêm track âm thanh")
            a_p = m.addAction(f"Dán {len(self.clipboard)} clip tại đầu phát (Ctrl+V)") if self.clipboard else None
            g = self.gap_at_pos(x, y)
            row = self._row_at_y(y) if x >= L.HEADER_W else None
            a_g = a_ga = None
            if g or row is not None:
                m.addSeparator()
            if g:
                self.sel_gap = g
                self.update()
                a_g = m.addAction(f"Đóng khoảng trống ({g['b'] - g['a']:.2f} s)   Shift+Del")
            if row is not None and L.gaps_of(row["track"]):
                n = len(L.gaps_of(row["track"]))
                a_ga = m.addAction(f"Đóng tất cả khoảng trống trên {row['id']} ({n})")
            ch = m.exec(e.globalPos())
            if a_g is not None and ch == a_g:
                self.close_gap(g)
                return
            if a_ga is not None and ch == a_ga:
                self.close_all_gaps(row["id"])
                return
            if ch == a_v:
                self.command.emit("track_add", {"kind": "video"})
            elif ch == a_a:
                self.command.emit("track_add", {"kind": "audio"})
            elif a_p is not None and ch == a_p:
                self.paste()
            return
        cid = h["clip"]
        if cid not in self.selection():
            self.set_selection([cid], cid)
        sel = self.selection()
        self.update()
        m = QMenu(self)
        if len(sel) > 1:
            a_del = m.addAction(f"Xóa {len(sel)} clip (Del)")
            a_rip = m.addAction(f"Xóa {len(sel)} clip và kéo liền (Shift+Del)")
            a_copy = m.addAction(f"Sao chép {len(sel)} clip (Ctrl+C)")
            a_paste = m.addAction("Dán tại đầu phát (Ctrl+V)") if self.clipboard else None
            fx_acts = self._fx_menu(m, list(sel))
            ch = m.exec(e.globalPos())
            if ch in fx_acts:
                self.command.emit("clip_fx_clear", fx_acts[ch])
                return
            if ch == a_del:
                self.delete_selection()
            elif ch == a_rip:
                self.delete_selection(ripple=True)
            elif ch == a_copy:
                self.copy_selection()
            elif a_paste is not None and ch == a_paste:
                self.paste()
            return
        a_split = m.addAction("Cắt tại playhead (S)")
        a_del = m.addAction("Xóa (Del)")
        a_rip = m.addAction("Xóa và kéo liền (Shift+Del)")
        a_copy = m.addAction("Sao chép (Ctrl+C)")
        a_paste = m.addAction("Dán tại đầu phát (Ctrl+V)") if self.clipboard else None
        trk, c = self.clip_by_id(cid)
        partner = self.clip_by_id(c["audio_detached"])[1] if c.get("audio_detached") else None
        muted = bool((partner or c).get("mute"))                 # clip hình đã tách tiếng: tắt/bật tiếng = clip tiếng
        a_mute = m.addAction("Bật tiếng" if muted else "Tắt tiếng") if c.get("kind") not in ("text", "text3d", "stk") else None
        med = (self.proj.get("media") or {}).get(c.get("media", ""), {})
        a_vol = a_det = None
        if c.get("media") and med.get("has_audio") and med.get("kind") != "image":
            a_vol = m.addAction(f"Âm lượng clip… ({int(round(float(c.get('volume', 1.0)) * 100))}%)")
            if trk and trk["kind"] == "video" and med.get("kind") == "video" and not c.get("audio_detached"):
                a_det = m.addAction("Tách âm thanh gốc ra track riêng")
        a_unl = m.addAction("Bỏ liên kết hình và tiếng") if (c.get("audio_detached") or c.get("linked")) else None
        pair = self._link_pair(cid)
        a_lnk = m.addAction("Liên kết hình và tiếng") if pair else None
        a_trd = a_trx = None
        if c.get("trans_in"):
            m.addSeparator()
            a_trd = m.addAction(f"Thời lượng chuyển cảnh… ({float(c['trans_in'].get('duration', 0.35)):.2f}s)")
            a_trx = m.addAction("Bỏ chuyển cảnh")
        fx_acts = self._fx_menu(m, [cid])
        chosen = m.exec(e.globalPos())
        if chosen in fx_acts:
            self.command.emit("clip_fx_clear", fx_acts[chosen])
            return
        if a_vol is not None and chosen == a_vol:
            val, ok = QInputDialog.getInt(self, "Âm lượng clip", "Âm lượng (%) — 0 = im, 100 = gốc:",
                                          int(round(float(c.get("volume", 1.0)) * 100)), 0, 400, 5)
            if ok:
                self.command.emit("clip_set", {"clip": cid, "volume": round(val / 100.0, 3)})
            return
        if a_det is not None and chosen == a_det:
            self.command.emit("clip_audio_detach", {"clips": [cid]})
            return
        if a_lnk is not None and chosen == a_lnk:
            self.command.emit("clip_link", {"video": pair[0], "audio": pair[1]})
            return
        if a_unl is not None and chosen == a_unl:
            ids = [i for i in (self.selection() if cid in self.selection() else [cid])
                   if (self.clip_by_id(i)[1] or {}).get("audio_detached") or (self.clip_by_id(i)[1] or {}).get("linked")]
            self.command.emit("clip_unlink", {"clips": ids or [cid]})
            return
        if a_trd is not None and chosen == a_trd:
            val, ok = QInputDialog.getDouble(self, "Chuyển cảnh", "Thời lượng (giây):",
                                             float(c["trans_in"].get("duration", 0.35)), 0.1, self.trans_max(c), 2)
            if ok:
                self.command.emit("part_transition", {"clip": cid, "kind": c["trans_in"].get("kind"), "duration": val})
            return
        if a_trx is not None and chosen == a_trx:
            self.command.emit("part_transition", {"clip": cid, "kind": ""})
            return
        if chosen == a_split:
            self.split_selected()
        elif chosen == a_del:
            self.command.emit("clip_delete", {"clip": cid})
        elif chosen == a_rip:
            self.command.emit("clip_delete", {"clip": cid, "ripple": True})
        elif chosen == a_copy:
            self.copy_selection()
        elif a_paste is not None and chosen == a_paste:
            self.paste()
        elif a_mute is not None and chosen == a_mute:
            self.command.emit("clip_set", {"clip": cid, "mute": not muted})

    def track_menu(self, row: dict | None, gpos):
        m = QMenu(self)
        a_v = m.addAction("+ Thêm track video")
        a_a = m.addAction("+ Thêm track âm thanh")
        acts = {}
        if row:
            tid, tr = row["id"], row["track"]
            m.addSeparator()
            acts["rename"] = m.addAction(f"Đổi tên {tid}…")
            if tr["kind"] in ("audio", "video"):
                acts["volume"] = m.addAction(f"Âm lượng track… ({int(round(float(tr.get('volume', 1.0)) * 100))}%)")
            same = [t for t in self.proj["tracks"] if t["kind"] == tr["kind"]]
            i = same.index(tr)
            if tr["kind"] == "video":
                if i < len(same) - 1:
                    acts["up"] = m.addAction("Đưa lên lớp trên (đè lên track khác)")
                if i > 0:
                    acts["down"] = m.addAction("Đưa xuống lớp dưới")
            else:
                if i > 0:
                    acts["down"] = m.addAction("Đưa lên trên")
                if i < len(same) - 1:
                    acts["up"] = m.addAction("Đưa xuống dưới")
            m.addSeparator()
            n = len(tr["clips"])
            acts["remove"] = m.addAction(f"Xóa track {tid}" + (f" (đang có {n} clip)" if n else " (trống)"))
        m.addSeparator()
        hm = m.addMenu("Độ cao track")
        hacts = {}
        for lab, val in (("Thấp", 36), ("Vừa (mặc định)", None), ("Cao", 110), ("Rất cao", 180)):
            if row:
                hacts[hm.addAction(f"{row['id']}: {lab}")] = ("one", val)
        hm.addSeparator()
        for lab, val in (("Thấp", 36), ("Vừa (mặc định)", None), ("Cao", 110)):
            hacts[hm.addAction(f"Tất cả track: {lab}")] = ("all", val)
        ch = m.exec(gpos)
        if ch is None:
            return
        if ch in hacts:
            scope, val = hacts[ch]
            if scope == "one":
                self.set_track_height(row["id"], val)
            else:
                self.set_all_track_heights(val)
            return
        if ch == a_v:
            self.command.emit("track_add", {"kind": "video"})
        elif ch == a_a:
            self.command.emit("track_add", {"kind": "audio"})
        elif row and ch == acts.get("rename"):
            name, ok = QInputDialog.getText(self, "Đổi tên track", f"Tên mới cho {row['id']}:",
                                            text=row["track"].get("name", row["id"]))
            if ok and name.strip():
                self.command.emit("track_set", {"track": row["id"], "name": name.strip()})
        elif row and ch == acts.get("volume"):
            cur = int(round(float(row["track"].get("volume", 1.0)) * 100))
            val, ok = QInputDialog.getInt(self, "Âm lượng track", f"Âm lượng {row['id']} (%):", cur, 0, 200, 5)
            if ok:
                self.command.emit("track_set", {"track": row["id"], "volume": val / 100.0})
        elif row and ch == acts.get("up"):
            self.command.emit("track_move", {"track": row["id"], "direction": "up"})
        elif row and ch == acts.get("down"):
            self.command.emit("track_move", {"track": row["id"], "direction": "down"})
        elif row and ch == acts.get("remove"):
            n = len(row["track"]["clips"])
            if n:
                r = QMessageBox.question(self, "Xóa track", f"Track {row['id']} đang có {n} clip. Xóa cả track và "
                                         f"các clip này? (Ctrl+Z để hoàn tác)")
                if r != QMessageBox.StandardButton.Yes:
                    return
            self.command.emit("track_remove", {"track": row["id"]})

    # ------------------------------------------------------------ kéo thả media
    def _payload(self, md) -> dict | None:
        if md is None:
            return None
        if md.hasFormat(MEDIA_MIME):
            try:
                ids = json.loads(bytes(md.data(MEDIA_MIME)).decode("utf-8"))
            except ValueError:
                return None
            return {"medias": [str(i) for i in ids]} if ids else None
        if md.hasUrls():
            paths = [u.toLocalFile() for u in md.urls() if u.isLocalFile()]
            return {"paths": paths} if paths else None
        return None

    def drop_target(self, x: float, y: float) -> tuple[dict | None, float]:
        """(track đích hoặc None, thời điểm bắt đầu đã snap) cho vị trí thả."""
        t = max(0.0, self.view.x2t(x))
        pts = L.snap_points(self.proj, "", self.playhead)
        t = max(0.0, L.snap(t, pts, self.view))
        row = next((r for r in L.rows(self.proj) if r["type"] == "track" and r["y"] <= y < r["y"] + r["h"]), None)
        return (row["track"] if row else None), t

    def drop_mode_for(self, e) -> str:
        """Chế độ thả: theo nút trên thanh công cụ (self.drop_mode); giữ Ctrl khi thả = đổi sang chế độ còn lại."""
        mode = self.drop_mode
        try:
            ctrl = _mods(e)[0]
        except (AttributeError, TypeError):
            ctrl = False
        if ctrl and mode in ("insert", "overwrite"):
            mode = "overwrite" if mode == "insert" else "insert"
        return mode

    def plan_drop(self, payload: dict, x: float, y: float, mode: str | None = None) -> dict:
        """Xem trước vị trí thả (lệnh media_place vẫn là bên quyết định cuối).
        mode: '' chỉ thả vào chỗ trống | 'overwrite' ghi đè phần bị chồng | 'insert' chèn và đẩy clip sau."""
        mode = self.drop_mode if mode is None else mode
        tr, t = self.drop_target(x, y)
        rows = {r["id"]: r for r in L.rows(self.proj) if r["type"] == "track"}
        ids = payload.get("medias") or []
        n_files = len(payload.get("paths") or [])
        rects, hits, ok, why = [], [], True, ""
        if tr is not None and tr["kind"] == "text":
            ok, why = False, "track chữ không nhận media"
        if tr is not None and tr.get("locked"):
            ok, why = False, f"{tr['id']} đang khóa"
        groups: dict[str, list] = {"video": [], "audio": []}
        for mid in ids:
            m = self.proj["media"].get(mid)
            if m:
                groups["audio" if m["kind"] == "audio" else "video"].append(
                    3.0 if m["kind"] == "image" else float(m.get("duration", 3.0)))
        totals = {k: sum(v) for k, v in groups.items() if v}
        length = max(totals.values()) if totals else 0.0
        shifted = 0
        for kind, durs in groups.items():
            if not durs:
                continue
            target = tr if (tr is not None and tr["kind"] == kind) else None
            if target is None and mode and ok:
                target = next((x for x in self.proj["tracks"] if x["kind"] == kind and not x.get("locked")), None)
            a, total = t, totals[kind]
            if target is not None:
                r = rows.get(target["id"])
                for c in target["clips"]:
                    cs, ce = float(c["start"]), P.clip_end(c)
                    if cs < a + total - 1e-3 and ce > a + 1e-3:
                        if not mode:
                            ok, why = False, f"chồng lên clip {c['id']} trên {target['id']} (giữ Ctrl hoặc chọn Chèn/Ghi đè)"
                        elif mode == "overwrite":
                            h0, h1 = max(cs, a), min(ce, a + total)
                            hits.append((self.view.t2x(h0), r["y"] + 4, (h1 - h0) * self.view.pps, r["h"] - 8))
                for d in durs:
                    rects.append((self.view.t2x(a), r["y"] + 4, d * self.view.pps, r["h"] - 8))
                    a += d
            else:
                y0 = add_row_y(self.proj) + 4
                for d in durs:
                    rects.append((self.view.t2x(a), y0, d * self.view.pps, 24))
                    a += d
        if mode == "insert" and ok:
            for x_ in self.proj["tracks"]:
                if not x_.get("locked"):
                    shifted += sum(1 for c in x_["clips"] if float(c["start"]) >= t - 0.02)
        if not rects:
            r = rows.get(tr["id"]) if tr is not None else None
            rects = [(self.view.t2x(t), (r["y"] + 4) if r else add_row_y(self.proj) + 4, 6, (r["h"] - 8) if r else 24)]
        where = tr["id"] if tr is not None else "track mới"
        count = len(ids) or n_files
        what = f"{count} {'file' if n_files else 'media'}"
        if not ok:
            label = f"Không thả được: {why}"
        elif mode == "insert":
            label = f"CHÈN {what} → {where} tại {fmt_time(t)}" + (
                f" · đẩy {shifted} clip phía sau +{length:.1f}s" if shifted else "")
        elif mode == "overwrite":
            label = f"GHI ĐÈ {what} → {where} tại {fmt_time(t)}" + (f" · thay {len(hits)} đoạn" if hits else "")
        else:
            label = f"Thả {what} → {where} tại {fmt_time(t)}"
        return {"rects": rects, "hits": hits, "ok": ok, "label": label, "mode": mode,
                "line_x": self.view.t2x(t) if mode == "insert" else None,
                "track": tr["id"] if tr is not None else None, "start": round(t, 3)}

    # ------------------------------------------------------------ thả mục THƯ VIỆN (bộ lọc, chuyển cảnh…)
    @staticmethod
    def _lib_payload(md) -> dict | None:
        if md is None or not md.hasFormat(LIB_MIME):
            return None
        try:
            d = json.loads(bytes(md.data(LIB_MIME)).decode("utf-8"))
        except ValueError:
            return None
        return d if isinstance(d, dict) and d.get("cat") and d.get("key") else None

    def plan_lib_drop(self, lib: dict, x: float, y: float) -> dict:
        """Thả bộ lọc / chuyển cảnh lên clip -> clip đó (hoặc CẢ NHÓM đang chọn nếu clip nằm trong nhóm);
        mục khác -> thời điểm thả. Trả {ok, clips, time, rects, msg}."""
        t = max(0.0, self.view.x2t(x))
        if x >= L.HEADER_W:
            t = max(0.0, L.snap(t, L.snap_points(self.proj, "", self.playhead), self.view))
        if lib["cat"] not in CLIP_CATS:
            top = L.RULER_H
            return {"ok": x >= L.HEADER_W, "clips": [], "time": round(t, 3), "msg": "",
                    "rects": [(self.view.t2x(t) - 2, top, 4, max(20.0, add_row_y(self.proj) - top))]}
        h = L.hit_test(self.proj, self.view, x, y)
        if h["zone"] not in ("left", "right", "body"):
            return {"ok": False, "clips": [], "time": round(t, 3), "rects": [],
                    "msg": "Thả lên một clip (hoặc lên 1 clip trong nhóm đang chọn)"}
        cid = h["clip"]
        ids = self.selection() if cid in self.selection() else [cid]
        base = next((tr for tr in self.proj["tracks"] if tr["kind"] == "video"), None)
        rows = {r["id"]: r for r in L.rows(self.proj) if r["type"] == "track"}
        ok_ids, rects = [], []
        for i in ids:
            tr, c = self.clip_by_id(i)
            if not tr or tr["kind"] != "video" or not c.get("media"):
                continue
            if lib["cat"] == "trans" and (base is None or tr is not base):
                continue                                   # chuyển cảnh chỉ trên track video chính (V1)
            ok_ids.append(i)
            r = rows.get(tr["id"])
            if r is not None:
                rects.append(L.clip_rect(self.view, r, c))
        msg = "" if ok_ids else ("Chuyển cảnh chỉ thả lên clip ở track video chính (V1)" if lib["cat"] == "trans"
                                 else "Bộ lọc chỉ áp cho clip hình / video")
        return {"ok": bool(ok_ids), "clips": ok_ids, "time": round(t, 3), "rects": rects, "msg": msg}

    # ------------------------------------------------------------ thả đoạn In/Out từ SOURCE MONITOR
    @staticmethod
    def _source_payload(md) -> dict | None:
        from ..source_range import SOURCE_MIME
        if md is None or not md.hasFormat(SOURCE_MIME):
            return None
        try:
            d = json.loads(bytes(md.data(SOURCE_MIME)).decode("utf-8"))
        except ValueError:
            return None
        ok = isinstance(d, dict) and d.get("media") and d.get("what") in ("av", "video", "audio")
        return d if ok and float(d.get("out", 0)) > float(d.get("in", 0)) else None

    @staticmethod
    def source_mode_for(e) -> str:
        """Thả từ Nguồn: mặc định CHÈN (đẩy clip sau); giữ Ctrl khi thả = GHI ĐÈ (người dùng chủ động chọn)."""
        try:
            ctrl = _mods(e)[0]
        except (AttributeError, TypeError):
            ctrl = False
        return "overwrite" if ctrl else "insert"

    def plan_source_drop(self, src: dict, x: float, y: float, mode: str = "insert") -> dict:
        """Xem trước thả đoạn nguồn: track đích = track dưới con trỏ (đúng loại: V cho hình, A cho tiếng)."""
        from ..source_range import WHAT_LABEL
        t = max(0.0, self.view.x2t(x))
        t = max(0.0, L.snap(t, L.snap_points(self.proj, "", self.playhead), self.view))
        what = src["what"]
        m = self.proj["media"].get(src["media"]) or {}
        if m.get("kind") == "audio":
            what = "audio"
        elif what == "av" and not m.get("has_audio"):
            what = "video"
        need = "audio" if what == "audio" else "video"
        length = float(src["out"]) - float(src["in"])
        rows = [r for r in L.rows(self.proj) if r["type"] == "track"]
        row = next((r for r in rows if r["y"] <= y < r["y"] + r["h"]), None)
        ok, why = bool(m), "" if m else "media không còn trong dự án"
        tr = row["track"] if row else None
        if ok and tr is not None and tr["kind"] != need:
            ok, why = False, ("thả 'Chỉ tiếng' vào track A" if need == "audio" else
                              f"thả '{WHAT_LABEL[what]}' vào track V")
        if ok and tr is None and need == "video":
            ok, why = False, f"thả '{WHAT_LABEL[what]}' lên một track V"
        if ok and tr is not None and tr.get("locked"):
            ok, why = False, f"{tr['id']} đang khóa"
        rects, hits, shifted = [], [], 0
        y_new = add_row_y(self.proj) + 4
        w = length * self.view.pps
        if row is not None and tr is not None and tr["kind"] == need:
            rects.append((self.view.t2x(t), row["y"] + 4, w, row["h"] - 8))
            for c in tr["clips"]:
                cs, ce = float(c["start"]), P.clip_end(c)
                if mode == "insert" and ce > t + 0.02:
                    shifted += 1                                  # clip sau điểm chèn (hoặc bị chia đôi) bị đẩy
                elif mode == "overwrite" and cs < t + length - 1e-3 and ce > t + 1e-3:
                    h0, h1 = max(cs, t), min(ce, t + length)
                    hits.append((self.view.t2x(h0), row["y"] + 4, (h1 - h0) * self.view.pps, row["h"] - 8))
        elif need == "audio":
            rects.append((self.view.t2x(t), y_new, w, 24))
        if what == "av" and ok:                                   # bóng phần tiếng: track 'Âm thanh gốc' (hoặc track mới)
            ar = next((r for r in rows if r["track"] and r["track"]["kind"] == "audio"
                       and P.track_role(r["track"]) == "orig" and not r["track"].get("locked")), None)
            rects.append((self.view.t2x(t), (ar["y"] + 4) if ar else y_new, w, (ar["h"] - 8) if ar else 24))
        if not rects:
            rects = [(self.view.t2x(t), (row["y"] + 4) if row else y_new, max(6.0, w), (row["h"] - 8) if row else 24)]
        where = tr["id"] if tr is not None else "track AUDIO"
        word = "GHI ĐÈ" if mode == "overwrite" else "CHÈN"
        if not ok:
            label = f"Không thả được: {why}"
        else:
            label = f"{word} {WHAT_LABEL[what]} {length:.2f}s → {where}"
            if mode == "insert" and shifted:
                label += f" · đẩy {shifted} clip trên {where} sang phải"
            if mode == "overwrite" and hits:
                label += f" · thay {len(hits)} đoạn"
        return {"rects": rects, "hits": hits, "ok": ok, "label": label, "mode": mode, "what": what,
                "line_x": self.view.t2x(t) if mode == "insert" and ok else None,
                "track": tr["id"] if (tr is not None and ok) else None, "start": round(t, 3)}

    def dragEnterEvent(self, e):
        if self.proj and (self._payload(e.mimeData()) or self._lib_payload(e.mimeData())
                          or self._source_payload(e.mimeData())):
            e.acceptProposedAction()
        else:
            e.ignore()

    def dragMoveEvent(self, e):
        src = self._source_payload(e.mimeData()) if self.proj else None
        if src:
            pos = e.position() if hasattr(e, "position") else e.pos()
            self.drop_hint = self.plan_source_drop(src, pos.x(), pos.y(), self.source_mode_for(e))
            e.acceptProposedAction()
            self.update()
            return
        lib = self._lib_payload(e.mimeData()) if self.proj else None
        if lib:
            pos = e.position() if hasattr(e, "position") else e.pos()
            plan = self.plan_lib_drop(lib, pos.x(), pos.y())
            self.drop_hint = {"ok": plan["ok"], "rects": plan["rects"],
                              "start": plan["time"] if lib["cat"] not in CLIP_CATS and plan["ok"] else None}
            self.setToolTip(plan["msg"])
            e.acceptProposedAction()
            self.update()
            return
        payload = self._payload(e.mimeData()) if self.proj else None
        if not payload:
            e.ignore()
            return
        pos = e.position() if hasattr(e, "position") else e.pos()
        self.drop_hint = self.plan_drop(payload, pos.x(), pos.y(), self.drop_mode_for(e))
        e.acceptProposedAction()
        self.update()

    def dragLeaveEvent(self, e):
        self.drop_hint = None
        self.update()

    def dropEvent(self, e):
        src = self._source_payload(e.mimeData()) if self.proj else None
        if src:
            self.drop_hint = None
            pos = e.position() if hasattr(e, "position") else e.pos()
            plan = self.plan_source_drop(src, pos.x(), pos.y(), self.source_mode_for(e))
            e.acceptProposedAction()
            self.update()
            if plan["ok"]:
                self.sourceDropped.emit({"media": src["media"], "src_in": float(src["in"]), "src_out": float(src["out"]),
                                         "what": plan["what"], "track": plan["track"], "start": plan["start"],
                                         "mode": plan["mode"]})
            return
        lib = self._lib_payload(e.mimeData()) if self.proj else None
        if lib:
            self.drop_hint = None
            pos = e.position() if hasattr(e, "position") else e.pos()
            plan = self.plan_lib_drop(lib, pos.x(), pos.y())
            e.acceptProposedAction()
            self.update()
            if plan["ok"]:
                self.libraryDropped.emit({"cat": lib["cat"], "key": lib["key"], "clips": plan["clips"],
                                          "time": plan["time"]})
            return
        payload = self._payload(e.mimeData()) if self.proj else None
        self.drop_hint = None
        if not payload:
            e.ignore()
            self.update()
            return
        pos = e.position() if hasattr(e, "position") else e.pos()
        plan = self.plan_drop(payload, pos.x(), pos.y(), self.drop_mode_for(e))
        e.acceptProposedAction()
        self.update()
        self.mediaDropped.emit({**payload, "track": plan["track"], "start": plan["start"], "mode": plan["mode"]})

