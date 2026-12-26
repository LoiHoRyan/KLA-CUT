"""Hình học chỉnh chữ trực tiếp trên khung Chương trình — thuần Python (test được không cần Qt).

Hai hệ tọa độ:
  - VIDEO: pixel của khung dự án (W x H) — dữ liệu lưu trong dự án luôn ở hệ này (chia W/H thành 0-1).
  - MÀN HÌNH: pixel của widget khung Chương trình. Chuyển đổi qua `Fit` (video đặt giữa, giữ tỷ lệ, có viền đen).
Không bao giờ lưu tọa độ màn hình -> đổi cỡ panel / DPI / màn dọc không làm lệch chữ.
"""
from __future__ import annotations

import math
from dataclasses import dataclass

HANDLE_PX = 9            # cỡ ô điều khiển trên màn hình
ROT_OFFSET_PX = 28       # điểm xoay nằm trên cạnh trên bao nhiêu px màn hình
MIN_BOX_PX = 12          # hộp chữ nhỏ nhất (px video)
CORNERS = ("tl", "tr", "br", "bl")
EDGES = ("t", "r", "b", "l")
# hướng (theo trục cục bộ của hộp, -1/0/1) của từng điểm điều khiển
DIRS = {"tl": (-1, -1), "t": (0, -1), "tr": (1, -1), "r": (1, 0), "br": (1, 1), "b": (0, 1), "bl": (-1, 1), "l": (-1, 0)}


@dataclass
class Fit:
    """Video W x H đặt vừa trong widget ww x wh (giữ tỷ lệ, căn giữa)."""
    ww: float
    wh: float
    W: int
    H: int

    @property
    def s(self) -> float:
        return min(self.ww / max(1, self.W), self.wh / max(1, self.H)) or 1e-6

    @property
    def ox(self) -> float:
        return (self.ww - self.W * self.s) / 2.0

    @property
    def oy(self) -> float:
        return (self.wh - self.H * self.s) / 2.0

    def to_screen(self, x: float, y: float) -> tuple[float, float]:
        return self.ox + x * self.s, self.oy + y * self.s

    def to_video(self, sx: float, sy: float) -> tuple[float, float]:
        return (sx - self.ox) / self.s, (sy - self.oy) / self.s

    def inside(self, sx: float, sy: float) -> bool:
        x, y = self.to_video(sx, sy)
        return 0 <= x <= self.W and 0 <= y <= self.H


@dataclass
class Box:
    """Hộp chữ trong pixel VIDEO: tâm, rộng, cao (đã tính cỡ thật của chữ), góc xoay (độ, chiều kim đồng hồ)."""
    cx: float
    cy: float
    w: float
    h: float
    rot: float = 0.0

    def local(self, x: float, y: float) -> tuple[float, float]:
        """Điểm video -> tọa độ cục bộ của hộp (gốc ở tâm, trục theo hộp đã xoay)."""
        a = math.radians(self.rot)
        dx, dy = x - self.cx, y - self.cy
        return dx * math.cos(a) + dy * math.sin(a), -dx * math.sin(a) + dy * math.cos(a)

    def world(self, lx: float, ly: float) -> tuple[float, float]:
        a = math.radians(self.rot)
        return self.cx + lx * math.cos(a) - ly * math.sin(a), self.cy + lx * math.sin(a) + ly * math.cos(a)

    def contains(self, x: float, y: float, pad: float = 0.0) -> bool:
        lx, ly = self.local(x, y)
        return abs(lx) <= self.w / 2 + pad and abs(ly) <= self.h / 2 + pad

    def corners(self) -> list[tuple[float, float]]:
        return [self.world(dx * self.w / 2, dy * self.h / 2) for dx, dy in (DIRS[k] for k in CORNERS)]

    def handle_pos(self, key: str) -> tuple[float, float]:
        dx, dy = DIRS[key]
        return self.world(dx * self.w / 2, dy * self.h / 2)

    def rot_handle(self, fit: Fit) -> tuple[float, float]:
        """Điểm xoay: cách cạnh trên ROT_OFFSET_PX px MÀN HÌNH (không phụ thuộc mức thu phóng)."""
        return self.world(0, -self.h / 2 - ROT_OFFSET_PX / fit.s)


def hit(box: Box, fit: Fit, sx: float, sy: float, editable: bool = True, show_edges: bool = True) -> str | None:
    """Điểm màn hình (sx, sy) trúng: 'rot' | góc | cạnh | 'body' | None."""
    if editable:
        rx, ry = fit.to_screen(*box.rot_handle(fit))
        if math.hypot(sx - rx, sy - ry) <= HANDLE_PX:
            return "rot"
        for k in CORNERS + (EDGES if show_edges else ()):
            hx, hy = fit.to_screen(*box.handle_pos(k))
            if abs(sx - hx) <= HANDLE_PX * 0.8 and abs(sy - hy) <= HANDLE_PX * 0.8:
                return k
    x, y = fit.to_video(sx, sy)
    return "body" if box.contains(x, y, pad=3 / fit.s) else None


def move(box: Box, dx: float, dy: float) -> Box:
    return Box(box.cx + dx, box.cy + dy, box.w, box.h, box.rot)


def scale_corner(box: Box, key: str, x: float, y: float, keep_center: bool = False) -> tuple[Box, float]:
    """Kéo GÓC: phóng to / thu nhỏ ĐỀU, giữ góc đối diện đứng yên (Alt = giữ tâm). Trả (hộp mới, tỷ lệ)."""
    dx, dy = DIRS[key]
    lx, ly = box.local(x, y)
    if keep_center:
        ref = math.hypot(box.w / 2, box.h / 2)
        k = math.hypot(lx, ly) / max(ref, 1e-6)
        k = max(k, MIN_BOX_PX / max(min(box.w, box.h), 1e-6))
        return Box(box.cx, box.cy, box.w * k, box.h * k, box.rot), k
    ox, oy = -dx * box.w / 2, -dy * box.h / 2               # góc đối diện (cục bộ)
    # chiếu vector (con trỏ - góc đối diện) lên đường chéo -> tỷ lệ đều
    diag = (dx * box.w, dy * box.h)
    dl = math.hypot(*diag) or 1e-6
    proj = ((lx - ox) * diag[0] + (ly - oy) * diag[1]) / dl
    k = max(proj / dl, MIN_BOX_PX / max(min(box.w, box.h), 1e-6))
    nw, nh = box.w * k, box.h * k
    ncx, ncy = box.world(ox + dx * nw / 2, oy + dy * nh / 2)
    return Box(ncx, ncy, nw, nh, box.rot), k


def resize_edge(box: Box, key: str, x: float, y: float) -> Box:
    """Kéo CẠNH: đổi rộng (trái / phải) hoặc cao (trên / dưới) của vùng chữ, giữ cạnh đối diện đứng yên."""
    dx, dy = DIRS[key]
    lx, ly = box.local(x, y)
    if dx:
        far = -dx * box.w / 2
        nw = max(MIN_BOX_PX, (lx - far) * dx)
        ncx, ncy = box.world(far + dx * nw / 2, 0)
        return Box(ncx, ncy, nw, box.h, box.rot)
    far = -dy * box.h / 2
    nh = max(MIN_BOX_PX, (ly - far) * dy)
    ncx, ncy = box.world(0, far + dy * nh / 2)
    return Box(ncx, ncy, box.w, nh, box.rot)


def rotate(box: Box, start_angle: float, x: float, y: float, rot0: float, step: float = 0.0) -> Box:
    """Xoay theo góc con trỏ quanh tâm. step > 0 (giữ Shift) = bám từng `step` độ; luôn hít 0 / ±90 / 180 trong 2°."""
    a = math.degrees(math.atan2(y - box.cy, x - box.cx))
    r = rot0 + (a - start_angle)
    if step:
        r = round(r / step) * step
    else:
        for s in (-180, -90, 0, 90, 180):
            if abs(r - s) < 2.0:
                r = s
    r = ((r + 180.0) % 360.0) - 180.0
    return Box(box.cx, box.cy, box.w, box.h, r)


def angle_of(box: Box, x: float, y: float) -> float:
    return math.degrees(math.atan2(y - box.cy, x - box.cx))


def to_style(box: Box, W: int, H: int, auto_w: bool, auto_h: bool) -> dict:
    """Hộp (px video) -> trường style lưu dự án (0-1). Hộp tự co giữ w/h = 0 (không ép xuống dòng)."""
    return {"x": round(box.cx / W, 5), "y": round(box.cy / H, 5),
            "w": 0 if auto_w else round(box.w / W, 5), "h": 0 if auto_h else round(box.h / H, 5),
            "rot": round(box.rot, 2)}


def nudge(box: Box, key: str, big: bool = False) -> Box:
    """Phím mũi tên: dịch 1 px VIDEO (Shift = 10 px)."""
    d = 10.0 if big else 1.0
    dx, dy = {"left": (-d, 0), "right": (d, 0), "up": (0, -d), "down": (0, d)}[key]
    return move(box, dx, dy)


def draw_rect(fit: Fit, x0: float, y0: float, x1: float, y1: float) -> tuple[float, float, float, float]:
    """Kéo vẽ vùng chữ (màn hình) -> (cx, cy, w, h) px VIDEO, đã kẹp trong khung."""
    a = fit.to_video(min(x0, x1), min(y0, y1))
    b = fit.to_video(max(x0, x1), max(y0, y1))
    ax, ay = max(0.0, min(fit.W, a[0])), max(0.0, min(fit.H, a[1]))
    bx, by = max(0.0, min(fit.W, b[0])), max(0.0, min(fit.H, b[1]))
    return (ax + bx) / 2, (ay + by) / 2, bx - ax, by - ay


# ================================================================== căn chỉnh thông minh (đợt 3)
# Safe Zone: vùng giao diện của nền tảng che mất (nút, tên kênh, chú thích) — px theo khung dọc 1080 x 1920,
# (trái, trên, phải, dưới). Số liệu ước lượng theo hướng dẫn phổ biến của từng nền tảng (11/2026), không phải
# thông số chính thức; chỉ để căn chỉnh, KHÔNG bao giờ vào video xuất.
SAFE_ZONES = {
    "tiktok": ("TikTok", (60, 160, 140, 480)),
    "shorts": ("YouTube Shorts", (60, 200, 140, 400)),
    "reels": ("Reels", (60, 250, 120, 380)),
}
SNAP_PX = 7              # khoảng hít (px MÀN HÌNH)


def safe_rect(name: str | None, W: int, H: int) -> tuple[float, float, float, float] | None:
    """Vùng an toàn (x0, y0, x1, y1) px khung dự án; khung không phải 1080x1920 thì co theo tỷ lệ."""
    if not name or name not in SAFE_ZONES:
        return None
    l, t, r, b = SAFE_ZONES[name][1]
    sx, sy = W / 1080.0, H / 1920.0
    return l * sx, t * sy, W - r * sx, H - b * sy


def aabb(box: Box) -> tuple[float, float, float, float]:
    xs, ys = zip(*box.corners())
    return min(xs), min(ys), max(xs), max(ys)


def snap_move(box: Box, W: int, H: int, tol: float, others=(), safe=None) -> tuple[Box, list]:
    """Hít nam châm khi dời: mép trái / tâm / mép phải (và trên / giữa / dưới) của hộp đang kéo bám vào
    tâm khung, mép khung, mép Safe Zone và mép / tâm các chữ, mẫu khác. Trả (hộp đã hít, [('v', x) | ('h', y)])."""
    x0, y0, x1, y1 = aabb(box)
    cand_x, cand_y = [0.0, W / 2.0, float(W)], [0.0, H / 2.0, float(H)]
    if safe:
        cand_x += [safe[0], safe[2]]
        cand_y += [safe[1], safe[3]]
    for o in others:
        a = aabb(o)
        cand_x += [a[0], (a[0] + a[2]) / 2, a[2]]
        cand_y += [a[1], (a[1] + a[3]) / 2, a[3]]

    def best(refs, cands):
        hit = None
        for r in refs:
            for c in cands:
                d = c - r
                if abs(d) <= tol and (hit is None or abs(d) < abs(hit[0])):
                    hit = (d, c)
        return hit
    gx = best((x0, (x0 + x1) / 2, x1), cand_x)
    gy = best((y0, (y0 + y1) / 2, y1), cand_y)
    dx = gx[0] if gx else 0.0
    dy = gy[0] if gy else 0.0
    guides = ([("v", gx[1])] if gx else []) + ([("h", gy[1])] if gy else [])
    return move(box, dx, dy), guides
