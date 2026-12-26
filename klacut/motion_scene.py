"""Đồ họa kiểu explainer (giống video mẫu "KLACUT_2026-11-28"): icon nét mảnh phát sáng tự vẽ dần, CẢNH SƠ ĐỒ dựng
từ nhiều thành phần (chuỗi bước nối nhau, trục thời gian, so sánh 2 cột, checklist, lưới ô có ô nhấn, hàng icon),
khung trang trí cho hình-trong-hình (thẻ / vòng xoay / điện thoại). Tất cả là vector ASS (cùng đường với motion.py):
sắc nét mọi độ phân giải, Hoàn tác được, màu nhấn mặc định lấy từ chủ đề dự án (theme_set).

Mẹo ASS: nét mở = đường đi tới rồi đi lùi (diện tích 0) + \\bord => nét đều, đầu tròn; vẽ dần = mỗi khung 1 đoạn dài hơn."""
from __future__ import annotations

import math

from . import motion as M
from .motion import Ctx, p_circle, p_rect, p_rrect
from .subtitles import ass_color

ACCENT = "#FF7A1A"          # cam như video mẫu khi dự án chưa đặt màu chủ đạo
DARK = "#0B0B0D"


# ------------------------------------------------------------------ hình học icon (hệ toạ độ đơn vị, tâm 0,0, y xuống)
def _arc(cx, cy, r, a0, a1, n=None, rx=None, ry=None):
    rx, ry = rx or r, ry or r
    n = n or max(8, int(abs(a1 - a0) / 12))
    return [(cx + rx * math.cos(math.radians(a0 + (a1 - a0) * i / n)),
             cy + ry * math.sin(math.radians(a0 + (a1 - a0) * i / n))) for i in range(n + 1)]


def _circ(cx, cy, r):
    return _arc(cx, cy, r, -90, 270, 36)


def _rr(x, y, w, h, r=0.0):
    if r <= 0:
        return [(x, y), (x + w, y), (x + w, y + h), (x, y + h), (x, y)]
    pts = []
    for (cx, cy, a0) in ((x + w - r, y + r, -90), (x + w - r, y + h - r, 0), (x + r, y + h - r, 90), (x + r, y + r, 180)):
        pts += _arc(cx, cy, r, a0, a0 + 90, 5)
    return pts + [pts[0]]


def _star(R=0.45, r=0.19):
    pts = [(math.cos(math.radians(-90 + 36 * i)) * (R if i % 2 == 0 else r),
            math.sin(math.radians(-90 + 36 * i)) * (R if i % 2 == 0 else r)) for i in range(10)]
    return pts + [pts[0]]


def _heart():
    pts = []
    for i in range(41):
        t = math.pi * 2 * i / 40
        x = 16 * math.sin(t) ** 3
        y = 13 * math.cos(t) - 5 * math.cos(2 * t) - 2 * math.cos(3 * t) - math.cos(4 * t)
        pts.append((x / 36, -y / 36 + 0.04))
    return pts


def _gear():
    pts = []
    for i in range(48):
        a = math.radians(i * 7.5)
        tooth = (i // 3) % 2 == 0
        r = 0.42 if tooth else 0.33
        pts.append((r * math.cos(a), r * math.sin(a)))
    return pts + [pts[0]]


def _person(dx=0.0, k=1.0):
    return [[(dx + x * k, y * k) for x, y in _circ(0, -0.2, 0.15)],
            [(dx + x * k, y * k) for x, y in _arc(0, 0.44, 0.33, 180, 360, 18)]]


# mỗi icon: (danh sách nét, danh sách chấm (cx, cy, r))
ICONS: dict[str, tuple[list, list]] = {
    "person": (_person(), []),
    "people": (_person(-0.18, 0.8) + _person(0.2, 0.8), []),
    "calendar": ([_rr(-0.4, -0.32, 0.8, 0.72, 0.07), [(-0.4, -0.12), (0.4, -0.12)], [(-0.2, -0.42), (-0.2, -0.24)],
                  [(0.2, -0.42), (0.2, -0.24)]], [(x, y, 0.035) for y in (0.04, 0.2) for x in (-0.22, 0, 0.22)]),
    "camera": ([_rr(-0.46, -0.24, 0.62, 0.48, 0.07), [(0.16, -0.06), (0.44, -0.22), (0.44, 0.22), (0.16, 0.06)],
                _circ(-0.15, 0, 0.11)], []),
    "photo": ([_rr(-0.45, -0.24, 0.9, 0.6, 0.08), [(-0.16, -0.24), (-0.1, -0.36), (0.1, -0.36), (0.16, -0.24)],
               _circ(0, 0.06, 0.17)], [(0.32, -0.12, 0.03)]),
    "eye": ([_arc(0, 0.32, 0.56, 214, 326, 16), _arc(0, -0.32, 0.56, 34, 146, 16), _circ(0, 0, 0.13)], [(0, 0, 0.055)]),
    "scissors": ([_circ(-0.22, 0.26, 0.12), _circ(0.22, 0.26, 0.12), [(-0.14, 0.17), (0.32, -0.42)],
                  [(0.14, 0.17), (-0.32, -0.42)]], []),
    "check": ([_circ(0, 0, 0.42), [(-0.2, 0.0), (-0.05, 0.15), (0.22, -0.14)]], []),
    "cross": ([_circ(0, 0, 0.42), [(-0.15, -0.15), (0.15, 0.15)], [(0.15, -0.15), (-0.15, 0.15)]], []),
    "play": ([_rr(-0.45, -0.32, 0.9, 0.64, 0.12), [(-0.08, -0.14), (0.14, 0), (-0.08, 0.14), (-0.08, -0.14)]], []),
    "idea": ([_arc(0, -0.1, 0.29, 140, 400, 26), [(-0.14, 0.12), (-0.12, 0.3), (0.12, 0.3), (0.14, 0.12)],
              [(-0.08, 0.41), (0.08, 0.41)]], []),
    "clock": ([_circ(0, 0, 0.42), [(0, -0.24), (0, 0), (0.17, 0.1)]], []),
    "gear": ([_gear(), _circ(0, 0, 0.12)], []),
    "phone": ([_rr(-0.22, -0.43, 0.44, 0.86, 0.07), [(-0.06, 0.32), (0.06, 0.32)]], []),
    "monitor": ([_rr(-0.44, -0.34, 0.88, 0.56, 0.04), [(-0.08, 0.22), (-0.12, 0.38)], [(0.08, 0.22), (0.12, 0.38)],
                 [(-0.2, 0.38), (0.2, 0.38)]], []),
    "prompt": ([_rr(-0.3, -0.4, 0.6, 0.8, 0.05), [(-0.3, -0.24), (0.3, -0.24)], [(-0.18, -0.08), (0.18, -0.08)],
                [(-0.18, 0.06), (0.18, 0.06)], [(-0.18, 0.2), (0.06, 0.2)]], []),
    "chat": ([_rr(-0.42, -0.32, 0.84, 0.52, 0.1)[:-1] + [(-0.1, 0.2), (-0.24, 0.36), (-0.22, 0.2), (-0.32, 0.2)],
              [(-0.22, -0.1), (0.22, -0.1)], [(-0.22, 0.04), (0.08, 0.04)]], []),
    "question": ([[(-0.17, -0.17), (-0.13, -0.3), (0, -0.36), (0.13, -0.31), (0.18, -0.18), (0.12, -0.07), (0.02, 0.0),
                   (0, 0.14)]], [(0, 0.31, 0.045)]),
    "star": ([_star()], []),
    "heart": ([_heart()], []),
    "flag": ([[(-0.3, 0.45), (-0.3, -0.4)], [(-0.3, -0.4), (0.36, -0.28), (0.1, -0.15), (0.36, -0.02), (-0.3, -0.08)]], []),
    "target": ([_circ(0, 0, 0.42), _circ(0, 0, 0.27)], [(0, 0, 0.09)]),
    "arrow": ([[(-0.42, 0), (0.42, 0)], [(0.2, -0.2), (0.42, 0), (0.2, 0.2)]], []),
    "trend": ([[(-0.42, -0.42), (-0.42, 0.42), (0.42, 0.42)], [(-0.3, 0.2), (-0.08, -0.04), (0.08, 0.1), (0.36, -0.26)],
               [(0.18, -0.26), (0.36, -0.26), (0.36, -0.08)]], []),
    "film": ([_rr(-0.46, -0.3, 0.92, 0.6, 0.04), [(-0.46, -0.16), (0.46, -0.16)], [(-0.46, 0.16), (0.46, 0.16)],
              [(-0.12, -0.16), (-0.12, 0.16)], [(0.18, -0.16), (0.18, 0.16)]],
             [(x, y, 0.025) for y in (-0.23, 0.23) for x in (-0.36, -0.18, 0, 0.18, 0.36)]),
    "mic": ([_rr(-0.12, -0.42, 0.24, 0.5, 0.12), _arc(0, 0.0, 0.25, 0, 180, 14), [(0, 0.25), (0, 0.4)],
             [(-0.15, 0.4), (0.15, 0.4)]], []),
    "music": ([[(-0.12, 0.3), (-0.12, -0.34), (0.3, -0.42), (0.3, 0.2)], [(-0.12, -0.2), (0.3, -0.28)],
               _circ(-0.22, 0.3, 0.1), _circ(0.2, 0.2, 0.1)], []),
    "home": ([[(-0.44, 0.02), (0, -0.38), (0.44, 0.02)], [(-0.3, -0.1), (-0.3, 0.4), (0.3, 0.4), (0.3, -0.1)],
              [(-0.08, 0.4), (-0.08, 0.14), (0.08, 0.14), (0.08, 0.4)]], []),
    "shop": ([[(-0.42, -0.36), (0.42, -0.36), (0.46, -0.12), (-0.46, -0.12), (-0.42, -0.36)],
              [(-0.38, -0.12), (-0.38, 0.4), (0.38, 0.4), (0.38, -0.12)], [(-0.1, 0.4), (-0.1, 0.12), (0.1, 0.12), (0.1, 0.4)]],
             []),
    "truck": ([_rr(-0.46, -0.22, 0.52, 0.42, 0.03), [(0.06, -0.08), (0.28, -0.08), (0.44, 0.06), (0.44, 0.2), (0.06, 0.2)],
               _circ(-0.26, 0.28, 0.08), _circ(0.28, 0.28, 0.08)], []),
    "box": ([[(0, -0.42), (0.4, -0.22), (0.4, 0.24), (0, 0.44), (-0.4, 0.24), (-0.4, -0.22), (0, -0.42)],
             [(-0.4, -0.22), (0, -0.02), (0.4, -0.22)], [(0, -0.02), (0, 0.44)]], []),
    "tag": ([[(-0.42, -0.06), (-0.06, -0.42), (0.38, -0.42), (0.42, -0.38), (0.42, 0.06), (0.06, 0.42), (-0.42, -0.06)]],
            [(0.22, -0.22, 0.05)]),
    "percent": ([_circ(-0.2, -0.2, 0.1), _circ(0.2, 0.2, 0.1), [(0.3, -0.32), (-0.3, 0.32)]], []),
    "wrench": ([[(-0.36, 0.36), (0.08, -0.08)], _arc(0.18, -0.18, 0.17, 135, 405, 20)], []),
    "hammer": ([_rr(-0.36, -0.42, 0.56, 0.2, 0.03), [(-0.08, -0.22), (-0.08, 0.44)]], []),
    "shirt": ([[(-0.14, -0.4), (-0.42, -0.26), (-0.33, -0.04), (-0.22, -0.1), (-0.22, 0.42), (0.22, 0.42), (0.22, -0.1),
                (0.33, -0.04), (0.42, -0.26), (0.14, -0.4)], _arc(0, -0.4, 0.14, 0, 180, 10)], []),
    "racket": ([_arc(0, -0.16, 0, 0, 360, 36, rx=0.22, ry=0.27), [(0, 0.11), (0, 0.46)], [(-0.12, -0.36), (-0.12, 0.04)],
                [(0.12, -0.36), (0.12, 0.04)], [(-0.2, -0.16), (0.2, -0.16)], [(0, -0.42), (0, 0.11)]], []),
    "shuttle": ([[(-0.08, 0.2), (-0.32, -0.42), (0.32, -0.42), (0.08, 0.2)], [(-0.1, -0.42), (-0.03, 0.2)],
                 [(0.1, -0.42), (0.03, 0.2)], _arc(0, 0.2, 0.1, 0, 180, 10), [(-0.1, 0.2), (0.1, 0.2)]], []),
    "bearing": ([_circ(0, 0, 0.44), _circ(0, 0, 0.17)] + [_circ(0.3 * math.cos(math.radians(a)), 0.3 * math.sin(math.radians(a)), 0.06)
                                                         for a in range(0, 360, 45)], []),
    "lock": ([_rr(-0.3, -0.04, 0.6, 0.46, 0.06), _arc(0, -0.04, 0.19, 180, 360, 14)], [(0, 0.18, 0.05)]),
    "bolt": ([[(0.1, -0.45), (-0.22, 0.05), (0.04, 0.05), (-0.1, 0.45), (0.26, -0.08), (0.0, -0.08), (0.1, -0.45)]], []),
    "search": ([_circ(-0.08, -0.08, 0.28), [(0.13, 0.13), (0.42, 0.42)]], []),
    "warning": ([[(0, -0.42), (0.45, 0.38), (-0.45, 0.38), (0, -0.42)], [(0, -0.12), (0, 0.12)]], [(0, 0.25, 0.04)]),
    "factory": ([[(-0.46, 0.4), (-0.46, -0.06), (-0.2, 0.08), (-0.2, -0.06), (0.06, 0.08), (0.06, -0.42), (0.26, -0.42),
                  (0.26, 0.4), (-0.46, 0.4)], [(0.26, 0.4), (0.46, 0.4)]], []),
    "rocket": ([[(0, -0.46), (0.16, -0.18), (0.16, 0.2), (-0.16, 0.2), (-0.16, -0.18), (0, -0.46)], _circ(0, -0.1, 0.06),
                [(-0.16, 0.06), (-0.3, 0.26), (-0.16, 0.2)], [(0.16, 0.06), (0.3, 0.26), (0.16, 0.2)],
                [(-0.06, 0.26), (0, 0.42), (0.06, 0.26)]], []),
    "money2": ([_rr(-0.46, -0.26, 0.92, 0.52, 0.06), _circ(0, 0, 0.14)], [(-0.32, 0, 0.03), (0.32, 0, 0.03)]),
    "like": ([[(-0.42, -0.02), (-0.24, -0.02), (-0.24, 0.42), (-0.42, 0.42), (-0.42, -0.02)],
              [(-0.24, 0.0), (-0.06, -0.18), (0.0, -0.42), (0.1, -0.4), (0.08, -0.14), (0.38, -0.14), (0.42, -0.06),
               (0.32, 0.4), (-0.24, 0.4)]], []),
}
from .motion_editorial import ICONS as _OLD_ICONS  # noqa: E402

OLD = set(_OLD_ICONS)                       # icon cũ (ban/doc/money/card/chart/bell/cart) vẫn vẽ như cũ


def icon_names() -> list[str]:
    return sorted(set(ICONS) | OLD)


def _seg_path(pts, s, ox, oy) -> str:
    """Nét mở: đi tới rồi lùi về (diện tích 0) để \\bord vẽ thành nét đều."""
    if len(pts) < 2:
        return ""
    fw = [(ox + x * s, oy + y * s) for x, y in pts]
    seq = fw + fw[-2::-1]
    return "m " + " l ".join(f"{x:.1f} {y:.1f}" for x, y in seq)


def _cut(strokes: list, frac: float) -> list:
    """Phần đã vẽ khi tiến độ = frac (theo tổng chiều dài, nét nối tiếp nét)."""
    lens = [sum(math.dist(a, b) for a, b in zip(st, st[1:])) for st in strokes]
    tot = sum(lens) or 1.0
    left = tot * max(0.0, min(1.0, frac))
    out = []
    for st, L in zip(strokes, lens):
        if left <= 0:
            break
        if left >= L:
            out.append(st)
            left -= L
            continue
        part, acc = [st[0]], 0.0
        for a, b in zip(st, st[1:]):
            d = math.dist(a, b)
            if acc + d >= left:
                u = (left - acc) / (d or 1)
                part.append((a[0] + (b[0] - a[0]) * u, a[1] + (b[1] - a[1]) * u))
                break
            part.append(b)
            acc += d
        out.append(part)
        left = 0
    return out


def draw_strokes(m: Ctx, layer: int, t0: float, strokes: list, dots: list, cx: float, cy: float, s: float, color: str,
                 th: float, draw_ms: int = 520, glow: bool = True, end: float | None = None, fade_out: int = 220,
                 dot_color: str | None = None):
    """Vẽ dần các nét (đơn vị -> px: *s quanh cx,cy), rồi giữ tới end. glow = quầng sáng mờ phía sau."""
    C = ass_color(color)
    steps = max(1, int(draw_ms / 1000 * 25)) if draw_ms > 0 else 1
    endt = m.dur if end is None else end
    for k in range(1, steps + 1):
        a = t0 + (k - 1) / 25.0
        b = t0 + k / 25.0 if k < steps else endt
        if b <= a:
            continue
        part = _cut(strokes, k / steps)
        path = " ".join(p for p in (_seg_path(st, s, 0, 0) for st in part) if p)
        if not path:
            continue
        fo = f"\\fad(0,{fade_out})" if k == steps else ""
        if glow:
            m.ev(layer, a, b, f"\\an7\\pos({cx:.1f},{cy:.1f})\\p1\\1a&HFF&\\bord{th * 2.6:.1f}\\3c{C}\\3a&HB8&"
                              f"\\blur{th * 2.2:.1f}\\shad0{fo}", path + "{\\p0}")
        m.ev(layer + 1, a, b, f"\\an7\\pos({cx:.1f},{cy:.1f})\\p1\\1a&HFF&\\bord{th / 2:.1f}\\3c{C}\\3a&H00&\\shad0{fo}",
             path + "{\\p0}")
    if dots:
        ta = t0 + draw_ms / 1000 * 0.7
        D = ass_color(dot_color or color)
        for (dx, dy, r) in dots:
            m.ev(layer + 1, ta, endt, f"\\an5\\pos({cx + dx * s:.1f},{cy + dy * s:.1f})\\p1\\bord0\\shad0\\1c{D}"
                                    f"{M._popin(160, 125)}\\fad(0,{fade_out})", p_circle(max(1.5, r * s)) + "{\\p0}")


def draw_icon(m: Ctx, name: str, t0: float, cx: float, cy: float, size: float, color: str, glow: bool = True,
              draw_ms: int = 520, end: float | None = None, layer: int = 7):
    """Icon nét mảnh tự vẽ dần. size = cạnh ô icon (px)."""
    if name not in ICONS:
        name = "question"
    strokes, dots = ICONS[name]
    draw_strokes(m, layer, t0, strokes, dots, cx, cy, size, color, max(2.0, size * 0.055), draw_ms, glow, end)


# ------------------------------------------------------------------ thành phần dùng chung
def backdrop(m: Ctx, p: dict, acc: str, layer: int = 1):
    """Nền tối + 2 quầng sáng màu nhấn trôi chậm (như video mẫu). bg='none' -> không nền (đè lên cảnh quay)."""
    bg = p.get("bg") or DARK
    if str(bg).lower() == "none":
        return
    W, H = m.W, m.H
    A = ass_color(acc)
    m.shape(layer, 0.0, None, p_rect(W, H), f"\\an7\\pos(0,0)\\1c{ass_color(bg)}\\fad(200,200)")
    d = int(m.dur * 1000)
    for (x0, y0, x1, y1, r, a) in ((0.12, 0.2, 0.2, 0.28, 0.42, "D8"), (0.9, 0.85, 0.8, 0.76, 0.36, "E0")):
        m.shape(layer + 1, 0.0, None, p_circle(min(W, H) * r),
                f"\\an5\\move({W * x0:.0f},{H * y0:.0f},{W * x1:.0f},{H * y1:.0f},0,{d})\\1c{A}\\1a&H{a}&"
                f"\\blur{m.px(110):.0f}\\fad(500,200)")


def pill(m: Ctx, t0: float, cx: float, cy: float, txt: str, color: str, fs: float, filled: bool = False,
         layer: int = 9, end: float | None = None):
    """Nhãn bo tròn kiểu 'CODEX' / 'CLAUDE CODE'."""
    w = M.tw(txt, fs) + fs * 1.4
    h = fs * 1.7
    C = ass_color(color)
    body = (f"\\1c{C}\\1a&H00&" if filled else f"\\1c&H101010&\\1a&H30&") + f"\\bord{max(1.5, fs * 0.08):.1f}\\3c{C}"
    m.ev(layer, t0, end, f"\\an5\\pos({cx:.0f},{cy:.0f})\\p1\\shad0{body}{M._popin(170, 112)}\\fad(0,200)",
         p_rrect(w, h, h / 2) + "{\\p0}")
    m.ev(layer + 1, t0 + 0.05, end, f"\\an5\\pos({cx:.0f},{cy:.0f})\\fn{m.font}\\b1\\fs{fs:.0f}"
                                     f"\\c{'&H101010&' if filled else '&HFFFFFF&'}\\bord0\\shad0{M._popin(170, 112)}\\fad(0,200)",
         M._esc(txt.upper()))
    return w, h


def label(m: Ctx, t0: float, x: float, y: float, txt: str, fs: float, color: str = "#FFFFFF", an: int = 5,
          bold: bool = True, layer: int = 10, end: float | None = None):
    if not txt:
        return
    m.ev(layer, t0, end, f"\\an{an}\\pos({x:.0f},{y:.0f})\\fn{m.font}\\b{1 if bold else 0}\\fs{fs:.0f}"
                          f"\\c{ass_color(color)}\\bord0\\shad0\\fad(220,200)\\frx70\\t(0,260,\\frx0)", M._esc(txt))


def line_draw(m: Ctx, t0: float, x1, y1, x2, y2, color: str, th: float, ms: int = 400, glow: bool = True,
              layer: int = 5, end: float | None = None, alpha: str = "00"):
    """Đường kẻ vẽ dần từ (x1,y1) tới (x2,y2) — dùng chung cơ chế nét icon (đơn vị = px, s=1)."""
    draw_strokes(m, layer, t0, [[(x1, y1), (x2, y2)]], [], 0, 0, 1.0, color, th, ms, glow, end)


def _items(p: dict) -> list[str]:
    """Sơ đồ: chỉ đọc items (text2 có nghĩa riêng: cột B / nhãn CUỐI)."""
    it = p.get("items")
    if isinstance(it, list):
        return [str(x) for x in it if str(x).strip()]
    if isinstance(it, str) and it.strip():
        return [x.strip() for x in it.split(";") if x.strip()]
    return []


def _icon_label(s: str) -> tuple[str, str]:
    """'person:Bạn' -> ('person', 'Bạn'); 'Bạn' -> ('', 'Bạn')."""
    if ":" in s:
        a, b = s.split(":", 1)
        if a.strip().lower() in ICONS or a.strip().lower() in OLD:
            return a.strip().lower(), b.strip()
    return "", s.strip()


def _box(m: Ctx, t0, cx, cy, w, h, color, layer=6, glow=False, r=None, alpha="30", end=None, th=None):
    th = th or max(1.5, m.px(2.4))
    C = ass_color(color)
    rr = r if r is not None else min(w, h) * 0.14
    if glow:
        m.ev(layer - 1, t0, end, f"\\an5\\pos({cx:.0f},{cy:.0f})\\p1\\1a&HFF&\\bord{th * 3:.1f}\\3c{C}\\3a&HA0&"
                                 f"\\blur{th * 3:.1f}\\shad0{M._popin(200, 108)}\\fad(0,200)", p_rrect(w, h, rr) + "{\\p0}")
    m.ev(layer, t0, end, f"\\an5\\pos({cx:.0f},{cy:.0f})\\p1\\1c&H141414&\\1a&H{alpha}&\\bord{th:.1f}\\3c{C}\\shad0"
                         f"{M._popin(200, 108)}\\fad(0,200)", p_rrect(w, h, rr) + "{\\p0}")


# ------------------------------------------------------------------ mẫu: icon (mở rộng mẫu cũ)
_OLD_ICON = M.TEMPLATES["icon"][0]


def t_icon(m: Ctx, p: dict):
    name = (p.get("icon") or "doc").lower()
    if name in OLD and name not in ICONS:
        return _OLD_ICON(m, p)
    W, H = m.W, m.H
    cx, cy = W * float(p.get("x", 0.8)), H * float(p.get("y", 0.45))
    s = m.px(float(p.get("size") or 170))
    col = p.get("color") or "#FFFFFF"
    draw_icon(m, name, 0.0, cx, cy, s, col, p.get("glow", True) is not False, int(float(p.get("value") or 0.55) * 1000))
    if p.get("text"):
        label(m, 0.3, cx, cy + s * 0.72, p["text"], s * 0.2, p.get("text_color") or "#FFFFFF")


# ------------------------------------------------------------------ mẫu: diagram (cảnh sơ đồ)
def _flow(m: Ctx, p: dict, acc: str):
    W, H = m.W, m.H
    nodes = [_icon_label(x) for x in _items(p)] or [("idea", "Ý tưởng"), ("prompt", "Kịch bản"), ("camera", "Quay"),
                                                    ("film", "Dựng")]
    n = len(nodes)
    vertical = W < H and n > 4
    cy0 = H * float(p.get("y", 0.5))
    span_w, span_h = W * 0.8, H * 0.62
    if vertical:
        b = min(m.px(240), span_h / (n * 1.45))
        pos = [(W * float(p.get("x", 0.36)), cy0 - span_h / 2 + span_h * (i + 0.5) / n) for i in range(n)]
    else:
        b = min(m.px(260), span_w / (n * 1.45))
        pos = [(W * 0.1 + span_w * (i + 0.5) / n, cy0) for i in range(n)]
    step = min(0.55, max(0.3, m.dur * 0.6 / n))
    th = max(2.0, b * 0.035)
    for i, ((ic, lab), (x, y)) in enumerate(zip(nodes, pos)):
        t = 0.25 + i * step
        if i:
            px_, py_ = pos[i - 1]
            if vertical:
                line_draw(m, t - step * 0.55, px_, py_ + b * 0.62, x, y - b * 0.62, acc, th, int(step * 500))
            else:
                line_draw(m, t - step * 0.55, px_ + b * 0.62, py_, x - b * 0.62, y, acc, th, int(step * 500))
        _box(m, t, x, y, b, b, acc, glow=True)
        draw_icon(m, ic or "check", t + 0.08, x, y, b * 0.62, acc if i == n - 1 else "#FFFFFF", True, 420)
        if vertical:
            label(m, t + 0.15, x + b * 0.75, y, lab, b * 0.24, an=4)
        else:
            label(m, t + 0.15, x, y + b * 0.84, lab, b * 0.2)
    if p.get("text"):
        ty = (pos[0][1] - b * 0.5 - m.px(110)) if vertical else (cy0 - b * 0.5 - m.px(110))
        pill(m, 0.1, W / 2, ty, p["text"], acc, m.px(44))


def _timeline(m: Ctx, p: dict, acc: str):
    W, H = m.W, m.H
    y = H * float(p.get("y", 0.55))
    x1, x2 = W * 0.12, W * 0.88
    th = max(2.0, m.px(5))
    line_draw(m, 0.15, x1, y, x2, y, "#3A3A3A", th, 450, glow=False, layer=4)
    line_draw(m, 0.35, x1, y, x2, y, acc, th, int(max(0.6, m.dur * 0.75) * 1000), layer=5)
    for x in (x1, x2):
        m.ev(6, 0.15, None, f"\\an5\\pos({x:.0f},{y:.0f})\\p1\\bord0\\shad0\\1c{ass_color(acc)}{M._popin(180, 125)}"
                            f"\\fad(0,200)", p_rect(th * 1.2, m.px(56)) + "{\\p0}")
    label(m, 0.3, x1, y + m.px(64), p.get("text") or "BẮT ĐẦU", m.px(36), acc)
    label(m, 0.3, x2, y + m.px(64), p.get("text2") or "CUỐI", m.px(36), acc)
    its = [_icon_label(x) for x in _items(p)]
    n = len(its)
    for i, (ic, lab) in enumerate(its):
        x = x1 + (x2 - x1) * (i + 1) / (n + 1)
        t = 0.35 + max(0.6, m.dur * 0.75) * (i + 1) / (n + 1)
        r = m.px(22)
        m.ev(7, t, None, f"\\an5\\pos({x:.0f},{y:.0f})\\p1\\1c&H0B0B0B&\\bord{th:.1f}\\3c{ass_color(acc)}\\shad0"
                         f"{M._popin(180, 130)}\\fad(0,200)", p_circle(r) + "{\\p0}")
        up = i % 2 == 0
        if ic:
            draw_icon(m, ic, t + 0.05, x, y - m.px(130) if up else y + m.px(160), m.px(105), "#FFFFFF", True, 380)
            label(m, t + 0.15, x, y - m.px(215) if up else y + m.px(245), lab, m.px(34))
        else:
            label(m, t + 0.1, x, y - m.px(60) if up else y + m.px(100), lab, m.px(36))


def _cell(s: str) -> tuple[str, str]:
    s = s.strip()
    if s[:1] in "+✓✔":
        return "check", s[1:].strip()
    if s[:1] in "-✗✘x" and (len(s) == 1 or s[1:2] == " "):
        return "cross", s[1:].strip()
    return "", s


def _compare(m: Ctx, p: dict, acc: str):
    W, H = m.W, m.H
    rows = [[r.partition("|")[0], r.partition("|")[2]] for r in _items(p)]
    n = max(1, len(rows))
    cw = W * 0.44
    xs = (W * 0.265, W * 0.735)
    rh = min(m.px(150), H * 0.55 / n)
    ch = rh * n + m.px(70)
    top = H * float(p.get("y", 0.5)) - (ch + m.px(60)) / 2
    for k, (x, head) in enumerate(zip(xs, (p.get("text") or "A", p.get("text2") or "B"))):
        pill(m, 0.1 + k * 0.12, x, top, head, acc if k == 0 else "#FFFFFF", m.px(40), filled=(k == 0))
        _box(m, 0.25 + k * 0.12, x, top + m.px(60) + ch / 2, cw, ch, "#3A3A3A", layer=5, r=m.px(18), alpha="20")
    step = min(0.5, max(0.25, m.dur * 0.6 / n))
    for i, r in enumerate(rows):
        y = top + m.px(95) + rh * (i + 0.5)
        for k, cell in enumerate(r[:2]):
            ic, txt = _cell(cell)
            t = 0.5 + i * step + k * 0.12
            x0 = xs[k] - cw / 2 + m.px(24)
            if ic:
                draw_icon(m, ic, t, x0 + rh * 0.22, y, rh * 0.42, acc if ic == "check" else "#FF4A4A", True, 300)
            label(m, t + 0.05, x0 + (rh * 0.5 if ic else 0), y, txt, min(m.px(42), rh * 0.3), an=4)


def _checklist(m: Ctx, p: dict, acc: str):
    W, H = m.W, m.H
    its = _items(p)
    n = max(1, len(its))
    rh = min(m.px(170), H * 0.55 / n)
    top = H * float(p.get("y", 0.5)) - rh * n / 2
    if p.get("text"):
        pill(m, 0.1, W / 2, top - m.px(100), p["text"], acc, m.px(44), filled=True)
    w = W * 0.84
    step = min(0.55, max(0.3, m.dur * 0.65 / n))
    for i, txt in enumerate(its):
        y = top + rh * (i + 0.5)
        t = 0.3 + i * step
        _box(m, t, W / 2, y, w, rh * 0.8, "#3A3A3A", layer=5, r=m.px(14), alpha="20")
        draw_icon(m, "check", t + 0.2, W / 2 - w / 2 + rh * 0.45, y, rh * 0.55, acc, True, 320)
        label(m, t + 0.1, W / 2 - w / 2 + rh * 0.85, y, txt, min(m.px(46), rh * 0.3), an=4)


def _grid(m: Ctx, p: dict, acc: str):
    W, H = m.W, m.H
    n = max(2, min(30, int(float(p.get("value") or 12))))
    cols = 4 if W >= H else 3
    rows = math.ceil(n / cols)
    pick = int(float(p.get("pick") or (n // 2 + 1))) - 1
    gw, gh = W * 0.84, H * (0.6 if W >= H else 0.5)
    cw, chh = gw / cols, min(gh / rows, gw / cols * 0.62)
    x0 = (W - gw) / 2
    y0 = H * float(p.get("y", 0.5)) - chh * rows / 2
    for i in range(n):
        r, c = divmod(i, cols)
        x, y = x0 + cw * (c + 0.5), y0 + chh * (r + 0.5)
        t = 0.1 + 0.035 * i
        hot = i == pick
        _box(m, t, x, y, cw * 0.86, chh * 0.82, acc if hot else "#2E2E2E", layer=6 if hot else 5, glow=hot,
             r=m.px(10), alpha="10" if hot else "40")
        if hot:
            draw_icon(m, (p.get("icon") or "question"), t + 0.5, x, y, chh * 0.5, acc, True, 360)
        else:
            draw_icon(m, "play", t + 0.05, x, y, chh * 0.32, "#555555", False, 0, layer=7)
    if p.get("text"):
        label(m, 0.6, W / 2, y0 + chh * rows + m.px(80), p["text"], m.px(54))


def _icons(m: Ctx, p: dict, acc: str):
    W, H = m.W, m.H
    its = [_icon_label(x) for x in _items(p)] or [("person", "Bạn")]
    n = len(its)
    y = H * float(p.get("y", 0.45))
    b = min(m.px(260), W * 0.8 / (n * 1.2))
    for i, (ic, lab) in enumerate(its):
        x = W / 2 + (i - (n - 1) / 2) * b * 1.25
        t = 0.15 + i * 0.3
        draw_icon(m, ic or "person", t, x, y, b, acc if i == 0 else "#FFFFFF", True, 480)
        label(m, t + 0.25, x, y + b * 0.75, lab, max(m.px(36), b * 0.15))
    if p.get("text"):
        label(m, 0.15 + n * 0.3, W / 2, y + b * 1.2, p["text"], m.px(72), "#FFFFFF")


LAYOUTS = {"flow": _flow, "timeline": _timeline, "compare": _compare, "checklist": _checklist, "grid": _grid,
           "icons": _icons}


def t_diagram(m: Ctx, p: dict):
    acc = p.get("color") or ACCENT
    backdrop(m, p, acc)
    LAYOUTS.get(p.get("layout") or "flow", _flow)(m, p, acc)


# ------------------------------------------------------------------ mẫu: frame (khung trang trí cho hình-trong-hình)
def t_frame(m: Ctx, p: dict):
    """Khung quanh vùng x,y (tâm) w,h (tỷ lệ khung): shape=card (viền bo + quầng) | ring (vòng tròn + 2 cung xoay) |
    phone (viền điện thoại)."""
    W, H = m.W, m.H
    acc = p.get("color") or ACCENT
    cx, cy = W * float(p.get("x", 0.5)), H * float(p.get("y", 0.5))
    w, h = W * float(p.get("w", 0.6)), H * float(p.get("h", 0.3))
    shape = p.get("shape") or "card"
    th = max(2.0, m.px(float(p.get("size") or 5)))
    C = ass_color(acc)
    d = int(m.dur * 1000)
    if shape == "ring":
        R = max(w, h) / 2 * 1.02 + m.px(30)
        m.ev(5, 0.0, None, f"\\an5\\pos({cx:.0f},{cy:.0f})\\p1\\1a&HFF&\\bord{th * 0.4:.1f}\\3c{C}\\3a&H70&\\shad0"
                           f"\\fad(300,200)", p_circle(R) + "{\\p0}")
        for k, (a0, a1) in enumerate(((-150, -40), (30, 140))):
            arc = _arc(0, 0, R, a0, a1, 24)
            path = _seg_path(arc, 1.0, 0, 0)
            m.ev(6, 0.1, None, f"\\an7\\pos({cx:.0f},{cy:.0f})\\org({cx:.0f},{cy:.0f})\\p1\\1a&HFF&\\bord{th:.1f}\\3c{C}"
                               f"\\shad0\\t(0,{d},\\frz{-360 if k else -300})\\fad(300,200)", path + "{\\p0}")
            m.ev(5, 0.1, None, f"\\an7\\pos({cx:.0f},{cy:.0f})\\org({cx:.0f},{cy:.0f})\\p1\\1a&HFF&\\bord{th * 3:.1f}"
                               f"\\3c{C}\\3a&HB0&\\blur{th * 3:.1f}\\shad0\\t(0,{d},\\frz{-360 if k else -300})\\fad(300,200)",
                 path + "{\\p0}")
        for i in range(8):                                          # chấm tiến độ dưới khung
            m.ev(7, 0.3 + i * 0.12, None, f"\\an5\\pos({cx - w * 0.2 + i * w * 0.4 / 7:.0f},{cy + max(w, h) / 2 + m.px(70):.0f})"
                                          f"\\p1\\bord0\\shad0\\1c{C}\\fad(120,200)", p_circle(m.px(5)) + "{\\p0}")
    elif shape == "phone":
        pw, ph = w * 1.08, h * 1.1
        _box(m, 0.0, cx, cy, pw, ph, acc, layer=6, glow=True, r=m.px(46), alpha="FF", th=th)
        m.ev(7, 0.1, None, f"\\an5\\pos({cx:.0f},{cy - ph / 2 + m.px(26):.0f})\\p1\\bord0\\shad0\\1c{C}\\fad(200,200)",
             p_rrect(m.px(110), m.px(14), m.px(7)) + "{\\p0}")
    else:
        _box(m, 0.0, cx, cy, w * 1.03, h * 1.04, acc, layer=6, glow=True, r=m.px(22), alpha="FF", th=th)
    if p.get("text"):
        top = (max(w, h) / 2 * 1.02 + m.px(30)) if shape == "ring" else h / 2 * 1.1
        pill(m, 0.2, cx, cy - top - m.px(50), p["text"], acc, m.px(40), filled=True)


NEW = {
    "icon": (t_icon, 2.0, "Icon nét mảnh tự vẽ dần + phát sáng: icon=" + "|".join(sorted(ICONS)) + " (và mẫu cũ "
                          "ban|doc|money|card|chart|bell|cart); x,y tâm; size; color; text=nhãn dưới icon."),
    "diagram": (t_diagram, 4.0, "CẢNH SƠ ĐỒ kiểu explainer (nền tối + quầng sáng màu nhấn; bg='none' để đè lên cảnh "
                                "quay). layout=flow (items=['idea:Ý tưởng','camera:Quay','film:Dựng'] chuỗi bước nối "
                                "nhau, text=nhãn trên) | timeline (trục BẮT ĐẦU→CUỐI, items=mốc 'icon:nhãn') | compare "
                                "(text=cột A, text2=cột B, items=['+ có|- không', ...] dấu ✓/✗) | checklist (text=tiêu "
                                "đề, items=các dòng tick lần lượt) | grid (value=số ô, pick=ô được nhấn, icon, text) | "
                                "icons (items=['person:Bạn','people:Khách'], text=câu lớn). Màu nhấn = chủ đề dự án."),
    "frame": (t_frame, 4.0, "Khung trang trí cho hình-trong-hình (dùng pip_frame để đặt clip + khung cùng lúc): "
                            "shape=card|ring|phone; x,y tâm; w,h (0-1); text=nhãn trên khung."),
}
M.TEMPLATES.update(NEW)
