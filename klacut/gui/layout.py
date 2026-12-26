"""Hinh hoc timeline thuan Python (khong phu thuoc Qt) de test duoc: toa do <-> thoi gian, hit-test, snap."""
from __future__ import annotations

from dataclasses import dataclass

from .. import project as P

# 24/11/2026 — kích thước kiểu Premiere: track mặc định 32 px, thu gọn tới 24 px, đầu track 1 hàng ngang,
# bảng tên track rộng 160–240 px (kéo mép phải để đổi, nhớ sau khi đóng phần mềm).
HEADER_DEFAULT_W = 200
HEADER_MIN_W, HEADER_MAX_W = 160, 240
HEADER_W = HEADER_DEFAULT_W
RULER_H = 28
ROW_H = 32
ROW_GAP = 1
EDGE_PX = 7
CAP_H = 28
MIN_H, MAX_H = 24, 260                 # độ cao track kéo được (px)
CAP_MIN_H = 24
# Độ cao riêng từng track (id -> px), do người dùng kéo mép dưới đầu track; "CAP" = hàng phụ đề.
# Chỉ là cách HIỂN THỊ (không lưu vào dự án, không vào Lịch sử).
TRACK_H: dict[str, int] = {}


def row_h(tid: str) -> int:
    d = CAP_H if tid == "CAP" else ROW_H
    return int(min(MAX_H, max(CAP_MIN_H if tid == "CAP" else MIN_H, TRACK_H.get(tid, d))))


def set_header_w(w) -> int:
    """Đổi bề rộng bảng tên track (kẹp trong 160–240 px). Mọi hàm tọa độ đọc HEADER_W lúc chạy."""
    global HEADER_W
    HEADER_W = int(min(HEADER_MAX_W, max(HEADER_MIN_W, round(float(w)))))
    return HEADER_W


def header_edge_at(x: float, y: float, tol: float = 4.0) -> bool:
    """Mép phải bảng tên track (dưới thước thời gian): kéo để đổi bề rộng."""
    return y >= RULER_H and abs(x - HEADER_W) <= tol


@dataclass
class View:
    pps: float = 60.0          # pixel moi giay
    scroll: float = 0.0        # giay o mep trai vung clip

    def t2x(self, t: float) -> float:
        return HEADER_W + (t - self.scroll) * self.pps

    def x2t(self, x: float) -> float:
        return (x - HEADER_W) / self.pps + self.scroll


def display_order(tracks: list[dict]) -> list[dict]:
    """Thứ tự hiển thị kiểu Premiere (24/11/2026): TEXT (T1…) -> nhóm VIDEO (V3, V2, V1: lớp trên cùng ở trên)
    -> nhóm AUDIO (A1 AUDIO, A2 GIỌNG ĐỌC, A3 SFX, A4 NHẠC NỀN…). Không xen lẫn nhóm. Chỉ đổi cách vẽ; thứ tự lưu
    trong dự án (= thứ tự chồng lớp khi dựng) giữ nguyên."""
    texts = [t for t in tracks if t["kind"] == "text"]
    vids = [t for t in tracks if t["kind"] == "video"][::-1]
    auds = [t for t in tracks if t["kind"] == "audio"]
    rest = [t for t in tracks if t["kind"] not in ("video", "text", "audio")]
    return texts + vids + auds + rest


def rows(proj: dict) -> list[dict]:
    """Hàng CAP (Phụ đề) luôn trên cùng, rồi mỗi track 1 hàng theo display_order."""
    out, y = [], RULER_H
    cap = proj.get("captions") or {}
    h = row_h("CAP")
    out.append({"type": "captions", "id": "CAP", "kind": "captions", "name": "Phụ đề", "y": y, "h": h,
                "track": None, "state": cap})
    y += h + ROW_GAP
    for t in display_order(proj["tracks"]):
        h = row_h(t["id"])
        out.append({"type": "track", "id": t["id"], "kind": t["kind"], "name": t.get("name", t["id"]), "y": y,
                    "h": h, "track": t, "state": t})
        y += h + ROW_GAP
    return out


def row_edge_at(proj: dict, x: float, y: float, tol: float = 3.0) -> dict | None:
    """Mép dưới của đầu track (vùng tên track bên trái) tại (x, y): kéo để đổi độ cao track."""
    if x >= HEADER_W:
        return None
    for r in rows(proj):
        edge = r["y"] + r["h"] + ROW_GAP / 2
        if abs(y - edge) <= tol:
            return r
    return None


def total_height(proj: dict) -> int:
    r = rows(proj)
    return int(r[-1]["y"] + r[-1]["h"] + 10) if r else RULER_H + 10


def clip_rect(view: View, row: dict, clip: dict) -> tuple[float, float, float, float]:
    x = view.t2x(float(clip["start"]))
    w = max(3.0, P.clip_duration(clip) * view.pps)
    return x, row["y"] + 3, w, row["h"] - 6


def hit_test(proj: dict, view: View, x: float, y: float) -> dict:
    """Tra ve {'zone': ruler|header|left|right|body|row|none, 'clip':id?, 'track':id?, 'time':giay}"""
    t = view.x2t(x)
    if y < RULER_H:
        return {"zone": "ruler", "time": t}
    for r in rows(proj):
        if r["y"] <= y < r["y"] + r["h"] + ROW_GAP:
            if x < HEADER_W:
                return {"zone": "header", "track": r["id"], "time": t}
            if r["type"] == "captions":
                for i, it in enumerate(proj["captions"].get("items") or []):
                    if it["start"] <= t <= it["end"]:
                        return {"zone": "caption", "caption": i, "track": r["id"], "time": t}
                return {"zone": "row", "track": r["id"], "time": t}
            for c in reversed(r["track"]["clips"]):
                cx, cy, cw, ch = clip_rect(view, r, c)
                if cx <= x <= cx + cw and cy <= y <= cy + ch:
                    edge = min(EDGE_PX, cw / 3)
                    zone = "left" if x <= cx + edge else "right" if x >= cx + cw - edge else "body"
                    return {"zone": zone, "clip": c["id"], "track": r["id"], "kind": r["kind"], "time": t}
            return {"zone": "row", "track": r["id"], "kind": r["kind"], "time": t}
    return {"zone": "none", "time": t}


def snap_points(proj: dict, exclude: str | None, playhead: float) -> list[float]:
    pts = [0.0, playhead]
    for t in proj["tracks"]:
        for c in t["clips"]:
            if c["id"] == exclude:
                continue
            pts += [float(c["start"]), P.clip_end(c)]
    pts += [float(m["time"]) for m in proj.get("markers", [])]
    return pts


def snap(value: float, points: list[float], view: View, px: float = 8.0) -> float:
    best, bd = value, px / view.pps
    for p in points:
        d = abs(p - value)
        if d <= bd:
            best, bd = p, d
    return best


def snap_move(proj: dict, view: View, clip: dict, new_start: float, playhead: float) -> float:
    """Snap ca mep trai va mep phai cua clip dang keo."""
    pts = snap_points(proj, clip["id"], playhead)
    dur = P.clip_duration(clip)
    a = snap(new_start, pts, view)
    b = snap(new_start + dur, pts, view) - dur
    inf = float("inf")
    da = abs(a - new_start) if abs(a - new_start) > 1e-9 else inf
    db = abs(b - new_start) if abs(b - new_start) > 1e-9 else inf
    if da == inf and db == inf:
        return max(0.0, new_start)
    return max(0.0, a if da <= db else b)


def ruler_step(pps: float) -> float:
    for step in (0.1, 0.25, 0.5, 1, 2, 5, 10, 15, 30, 60, 120, 300, 600):
        if step * pps >= 70:
            return step
    return 900


def zoom_at(view: View, factor: float, anchor_x: float) -> None:
    t = view.x2t(anchor_x)
    view.pps = min(600.0, max(4.0, view.pps * factor))
    view.scroll = max(0.0, t - (anchor_x - HEADER_W) / view.pps)


# Huy hiệu hiệu ứng trên clip (vẽ ở thanh tiêu đề clip) — để biết clip đã áp gì.
BADGE_COLORS = {"lut": "#A855F7", "color": "#14B8A6", "trans": "#F59E0B", "kb": "#3B82F6", "speed": "#EF4444"}


def clip_badges(c: dict) -> list[tuple[str, str, str]]:
    """[(khóa, chữ ngắn, mô tả)] theo thứ tự hiển thị."""
    out = []
    if c.get("trans_in"):
        k = c["trans_in"].get("kind", "")
        try:
            from ..transitions import label
            name = label(k)
        except ImportError:
            name = k
        out.append(("trans", "↔", f"Chuyển cảnh: {name} ({float(c['trans_in'].get('duration', 0)):.2f}s)"))
    if c.get("lut"):
        try:
            from ..luts import label
            name = label(c["lut"].get("name", ""))
        except ImportError:
            name = c["lut"].get("name", "")
        out.append(("lut", "LỌC", f"Bộ lọc: {name} ({round(float(c['lut'].get('strength', 1)) * 100)}%)"))
    ca = c.get("color_adjust") or {}
    if (abs(float(ca.get("brightness", 0))) > 1e-3 or abs(float(ca.get("contrast", 1)) - 1) > 1e-3
            or abs(float(ca.get("saturation", 1)) - 1) > 1e-3):
        out.append(("color", "MÀU", "Đã chỉnh màu (sáng / tương phản / bão hòa)"))
    if c.get("kenburns"):
        out.append(("kb", "KB", f"Chuyển động Ken Burns: {c['kenburns'].get('mode', '')}"))
    sp = float(c.get("speed", 1.0) or 1.0)
    if abs(sp - 1.0) > 1e-3:
        out.append(("speed", f"{sp:g}x", f"Tốc độ {sp:g}x"))
    return out


def gaps_of(track: dict, min_len: float = 0.02) -> list[tuple[float, float]]:
    """Khoảng trống GIỮA 2 clip trên 1 track (giống commands_tracks.gaps_of; không tính đoạn trước clip đầu)."""
    out, end = [], None
    for c in sorted(track["clips"], key=lambda c: (float(c["start"]), c["id"])):
        s, e = float(c["start"]), P.clip_end(c)
        if end is not None and s - end > min_len:
            out.append((end, s))
        end = e if end is None else max(end, e)
    return out


def gap_at(track: dict, t: float) -> tuple[float, float] | None:
    return next(((a, b) for a, b in gaps_of(track) if a - 1e-6 <= t <= b + 1e-6), None)
