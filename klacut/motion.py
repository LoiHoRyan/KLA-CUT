"""Motion graphics (đồ họa chuyển động) vẽ bằng ASS: thanh tên, tiêu đề pop, callout, thẻ giá,
sao đánh giá, danh sách ưu/nhược điểm, huy hiệu, khung nhấn, mũi tên, thanh tiến trình.

Mọi thứ là vector (không cần ảnh/PNG) nên sắc nét ở mọi độ phân giải và render cùng lúc với phụ đề.
"""
from __future__ import annotations

import math

from .subtitles import _esc, _t, ass_color

DEFAULT_ACCENT = "#FFD400"


# ------------------------------------------------------------------ hình vẽ ASS
def p_rect(w, h):
    return f"m 0 0 l {w:.0f} 0 {w:.0f} {h:.0f} 0 {h:.0f}"


def p_rrect(w, h, r):
    r = min(r, w / 2, h / 2)
    k = r * (1 - 0.5523)
    return (f"m {r:.0f} 0 l {w - r:.0f} 0 b {w - k:.0f} 0 {w:.0f} {k:.0f} {w:.0f} {r:.0f} "
            f"l {w:.0f} {h - r:.0f} b {w:.0f} {h - k:.0f} {w - k:.0f} {h:.0f} {w - r:.0f} {h:.0f} "
            f"l {r:.0f} {h:.0f} b {k:.0f} {h:.0f} 0 {h - k:.0f} 0 {h - r:.0f} "
            f"l 0 {r:.0f} b 0 {k:.0f} {k:.0f} 0 {r:.0f} 0")


def p_circle(r):
    k = r * 0.5523
    d = 2 * r
    return (f"m 0 {r:.0f} b 0 {r - k:.0f} {r - k:.0f} 0 {r:.0f} 0 b {r + k:.0f} 0 {d:.0f} {r - k:.0f} {d:.0f} {r:.0f} "
            f"b {d:.0f} {r + k:.0f} {r + k:.0f} {d:.0f} {r:.0f} {d:.0f} b {r - k:.0f} {d:.0f} 0 {r + k:.0f} 0 {r:.0f}")


def p_star(R):
    pts = []
    for i in range(10):
        a = math.radians(-90 + 36 * i)
        rr = R if i % 2 == 0 else R * 0.4
        pts.append((R + rr * math.cos(a), R + rr * math.sin(a)))
    return "m " + " l ".join(f"{x:.0f} {y:.0f}" for x, y in pts)


def p_check(s):
    pts = [(0.18, 0.52), (0.30, 0.40), (0.43, 0.54), (0.72, 0.22), (0.84, 0.34), (0.43, 0.78)]
    return "m " + " l ".join(f"{x * s:.0f} {y * s:.0f}" for x, y in pts)


def p_cross(s):
    a, b = 0.24, 0.34
    pts = [(a, a + 0.1), (a + 0.1, a), (0.5, 0.40), (1 - a - 0.1, a), (1 - a, a + 0.1), (0.6, 0.5),
           (1 - a, 1 - a - 0.1), (1 - a - 0.1, 1 - a), (0.5, 0.6), (a + 0.1, 1 - a), (a, 1 - a - 0.1), (0.4, 0.5)]
    return "m " + " l ".join(f"{x * s:.0f} {y * s:.0f}" for x, y in pts)


def p_arrow(w, h):
    sh = w * 0.34
    x0 = (w - sh) / 2
    hh = h * 0.45
    return (f"m {x0:.0f} 0 l {x0 + sh:.0f} 0 {x0 + sh:.0f} {h - hh:.0f} {w:.0f} {h - hh:.0f} {w / 2:.0f} {h:.0f} "
            f"0 {h - hh:.0f} {x0:.0f} {h - hh:.0f}")


def p_line(x1, y1, x2, y2, th):
    dx, dy = x2 - x1, y2 - y1
    L = math.hypot(dx, dy) or 1.0
    nx, ny = -dy / L * th / 2, dx / L * th / 2
    return (f"m {x1 + nx:.0f} {y1 + ny:.0f} l {x2 + nx:.0f} {y2 + ny:.0f} {x2 - nx:.0f} {y2 - ny:.0f} "
            f"{x1 - nx:.0f} {y1 - ny:.0f}")


_FONT_CACHE: dict = {}


def _arial_bold_path() -> str | None:
    if "path" in _FONT_CACHE:
        return _FONT_CACHE["path"]
    import os
    import shutil
    import subprocess
    path = None
    for f in (r"C:\Windows\Fonts\arialbd.ttf", "/System/Library/Fonts/Supplemental/Arial Bold.ttf"):
        if os.path.exists(f):
            path = f
            break
    if path is None and shutil.which("fc-match"):          # Linux: font mà libass thực sự dùng cho "Arial"
        try:
            path = subprocess.run(["fc-match", "-f", "%{file}", "Arial:bold"], capture_output=True, text=True,
                                  timeout=5).stdout.strip() or None
        except Exception:
            path = None
    _FONT_CACHE["path"] = path
    return path


def tw(text: str, size: float) -> float:
    """Bề rộng chữ Arial đậm: đo thật bằng Pillow nếu có font, không thì ước lượng."""
    path = _arial_bold_path()
    if path:
        try:
            from PIL import ImageFont
            key = (path, 100)
            if key not in _FONT_CACHE:
                _FONT_CACHE[key] = ImageFont.truetype(path, 100)
            return _FONT_CACHE[key].getlength(text) * size / 100.0
        except Exception:
            pass
    return sum(0.62 if c.isupper() else (0.30 if c in " .,;:!|il'" else 0.56) for c in text) * size


# ------------------------------------------------------------------ trình dựng sự kiện
class Ctx:
    def __init__(self, W: int, H: int, start: float, dur: float, p: dict):
        self.W, self.H, self.t0, self.dur, self.p = W, H, start, dur, p
        self.s = min(W, H) / 1080.0
        self.lines: list[str] = []
        self.font = p.get("font") or "Arial"

    def px(self, v):
        return v * self.s

    def col(self, key: str, default: str) -> str:
        return ass_color(self.p.get(key) or default)

    def ev(self, layer: int, a: float, b: float | None, tags: str, body: str):
        b = self.dur if b is None else min(b, self.dur)
        a = max(0.0, a)
        if b - a < 0.02:
            return
        self.lines.append(f"Dialogue: {layer},{_t(self.t0 + a)},{_t(self.t0 + b)},MG,,0,0,0,,{{{tags}}}{body}")

    def shape(self, layer, a, b, path, tags):
        self.ev(layer, a, b, "\\bord0\\shad0\\p1" + tags, path + "{\\p0}")

    def text(self, layer, a, b, txt, tags, size, color, bold=True, border=0, bcolor="#000000", suffix=""):
        t = (f"\\fn{self.font}\\fs{int(self.px(size))}\\b{1 if bold else 0}\\c{ass_color(color)}"
             f"\\bord{self.px(border):.1f}\\3c{ass_color(bcolor)}\\shad0" + tags)
        self.ev(layer, a, b, t, _esc(txt) + suffix)


def _fad(i=220, o=250):
    return f"\\fad({i},{o})"


def _popin(ms=180, over=115):
    return f"\\fscx0\\fscy0\\t(0,{ms},\\fscx{over}\\fscy{over})\\t({ms},{ms + 110},\\fscx100\\fscy100)"


# ------------------------------------------------------------------ các mẫu
def t_lower_third(m: Ctx, p: dict):
    W, H = m.W, m.H
    x0, y0 = W * float(p.get("x", 0.06)), H * float(p.get("y", 0.72))
    t1, t2 = p.get("text") or "", p.get("text2") or ""
    size = float(p.get("size") or 54)
    f1, f2 = m.px(size), m.px(size * 0.58)
    bar = m.px(12)
    w = max(tw(t1, f1), tw(t2, f2)) + m.px(56)
    h = f1 * 1.3 + (f2 * 1.35 if t2 else 0) + m.px(26)
    acc, bg = p.get("color") or DEFAULT_ACCENT, p.get("bg") or "#101820"
    d = m.dur
    # nền: lộ ra từ trái sang phải
    bx = x0 + bar
    m.shape(3, 0.12, None,  p_rrect(w, h, m.px(12)),
            f"\\an7\\pos({bx:.0f},{y0:.0f})\\1c{ass_color(bg)}\\1a&H30&"
            f"\\clip({bx:.0f},{y0 - 4:.0f},{bx + 1:.0f},{y0 + h + 4:.0f})"
            f"\\t(0,380,\\clip({bx:.0f},{y0 - 4:.0f},{bx + w + 4:.0f},{y0 + h + 4:.0f}))\\fad(0,250)")
    # thanh màu: mọc từ dưới lên
    m.shape(4, 0.0, None, p_rect(bar, h),
            f"\\an1\\pos({x0:.0f},{y0 + h:.0f})\\1c{ass_color(acc)}\\fscy0\\t(0,300,\\fscy100)\\fad(0,250)")
    tx = bx + m.px(26)
    m.text(5, 0.2, None, t1, f"\\an4\\move({tx - m.px(70):.0f},{y0 + f1 * 0.72:.0f},{tx:.0f},{y0 + f1 * 0.72:.0f},0,380)\\fad(200,250)",
           size, p.get("text_color") or "#FFFFFF")
    if t2:
        m.text(5, 0.3, None, t2, f"\\an4\\move({tx - m.px(70):.0f},{y0 + f1 * 1.3 + f2 * 0.62:.0f},{tx:.0f},{y0 + f1 * 1.3 + f2 * 0.62:.0f},0,380)\\fad(200,250)",
               size * 0.58, acc, bold=False)


def t_title_pop(m: Ctx, p: dict):
    W, H = m.W, m.H
    cx, cy = W * float(p.get("x", 0.5)), H * float(p.get("y", 0.3))
    txt = p.get("text") or ""
    size = float(p.get("size") or 88)
    f = m.px(size)
    acc = p.get("color") or DEFAULT_ACCENT
    if p.get("bg"):
        w, h = tw(txt, f) + m.px(90), f * 1.5
        m.shape(3, 0.0, None, p_rrect(w, h, m.px(26)),
                f"\\an5\\pos({cx:.0f},{cy:.0f})\\1c{ass_color(p['bg'])}{_popin()}\\fad(0,200)")
    m.text(5, 0.05, None, txt, f"\\an5\\pos({cx:.0f},{cy:.0f}){_popin(200, 118)}\\fad(0,220)",
           size, p.get("text_color") or "#FFFFFF", border=6)
    if p.get("text2"):
        m.text(5, 0.25, None, p["text2"], f"\\an5\\pos({cx:.0f},{cy + f * 0.95:.0f})\\fad(250,220)",
               size * 0.5, acc, bold=False, border=3)
    uw = min(tw(txt, f) * 0.7, W * 0.8)
    m.shape(4, 0.15, None, p_rect(uw, m.px(10)),
            f"\\an5\\pos({cx:.0f},{cy + f * (0.62 if not p.get('text2') else 1.55):.0f})\\1c{ass_color(acc)}"
            f"\\fscx0\\t(0,420,\\fscx100)\\fad(0,200)")


def t_callout(m: Ctx, p: dict):
    W, H = m.W, m.H
    cx, cy = W * float(p.get("x", 0.5)), H * float(p.get("y", 0.3))
    txt = p.get("text") or ""
    size = float(p.get("size") or 44)
    f = m.px(size)
    acc = p.get("color") or "#FF3B30"
    bw, bh = tw(txt, f) + m.px(60), f * 1.0 + m.px(40)
    if p.get("tx") is not None and p.get("ty") is not None:
        tx, ty = W * float(p["tx"]), H * float(p["ty"])
        m.shape(3, 0.1, None, p_line(cx, cy, tx, ty, m.px(7)),
                f"\\an7\\pos(0,0)\\1c{ass_color(acc)}\\fad(200,250)")
        r = m.px(15)
        m.shape(4, 0.2, None, p_circle(r),
                f"\\an5\\pos({tx:.0f},{ty:.0f})\\1c{ass_color(acc)}\\3c&HFFFFFF&\\bord{m.px(4):.1f}{_popin(160)}\\fad(0,250)")
        # vòng sóng lan ra lặp lại
        t = 0.45
        while t < m.dur - 0.1:
            m.shape(4, t, t + 0.9, p_circle(r),
                    f"\\an5\\pos({tx:.0f},{ty:.0f})\\1a&HFF&\\3c{ass_color(acc)}\\3a&H00&\\bord{m.px(5):.1f}"
                    f"\\t(0,900,\\fscx260\\fscy260\\3a&HFF&)")
            t += 1.0
    m.shape(5, 0.0, None, p_rrect(bw, bh, m.px(20)),
            f"\\an5\\pos({cx:.0f},{cy:.0f})\\1c{ass_color(acc)}\\3c&HFFFFFF&\\bord{m.px(4):.1f}{_popin()}\\fad(0,220)")
    m.text(6, 0.0, None, txt, f"\\an5\\pos({cx:.0f},{cy:.0f}){_popin()}\\fad(0,220)", size, p.get("text_color") or "#FFFFFF")


def t_price_tag(m: Ctx, p: dict):
    W, H = m.W, m.H
    cx, cy = W * float(p.get("x", 0.5)), H * float(p.get("y", 0.62))
    price, old = p.get("text") or "", p.get("text2") or ""
    size = float(p.get("size") or 84)
    f = m.px(size)
    acc = p.get("color") or "#E63946"
    w = max(tw(price, f), tw(old, f * 0.5)) + m.px(100)
    h = f * 1.35 + (f * 0.6 if old else 0)
    org = f"\\org({cx:.0f},{cy:.0f})"
    wig = "\\frz-5\\t(0,140,\\frz-9)\\t(140,300,\\frz-2)\\t(300,460,\\frz-6)\\t(460,600,\\frz-5)"
    m.shape(4, 0.0, None, p_rrect(w, h, m.px(30)),
            f"\\an5\\pos({cx:.0f},{cy:.0f}){org}\\1c{ass_color(acc)}\\3c&HFFFFFF&\\bord{m.px(6):.1f}{_popin(170, 122)}{wig}\\fad(0,220)")
    py = cy + (f * 0.22 if old else 0)
    m.text(5, 0.0, None, price, f"\\an5\\pos({cx:.0f},{py:.0f}){org}{_popin(170, 122)}{wig}\\fad(0,220)",
           size, p.get("text_color") or "#FFFFFF")
    if old:
        m.text(5, 0.0, None, "{\\s1}" if False else old,
               f"\\an5\\pos({cx:.0f},{cy - f * 0.62:.0f}){org}\\s1{_popin(170, 122)}{wig}\\fad(0,220)", size * 0.5, "#FFE0E0", bold=False)


def t_rating(m: Ctx, p: dict):
    W, H = m.W, m.H
    cx, cy = W * float(p.get("x", 0.5)), H * float(p.get("y", 0.5))
    val = max(0.0, min(5.0, float(p.get("value", 5))))
    R = m.px(float(p.get("size") or 38))
    gap = R * 0.35
    total = 5 * 2 * R + 4 * gap
    x0 = cx - total / 2
    acc = p.get("color") or "#FFC107"
    if p.get("text"):
        m.text(5, 0.0, None, p["text"], f"\\an5\\pos({cx:.0f},{cy - R * 1.9:.0f})\\fad(200,250)", R * 1.1 / m.s,
               p.get("text_color") or "#FFFFFF", border=3)
    for i in range(5):
        xs = x0 + i * (2 * R + gap)
        t = 0.1 + 0.13 * i
        ctr = f"\\an5\\pos({xs + R:.0f},{cy:.0f})"
        m.shape(4, t, None, p_star(R),
                f"{ctr}\\1c&H707070&\\3c&H202020&\\bord{m.px(3):.1f}{_popin(150, 125)}\\fad(0,250)")
        fill = max(0.0, min(1.0, val - i))
        if fill >= 0.99:
            m.shape(5, t, None, p_star(R), f"{ctr}\\1c{ass_color(acc)}\\3c&H202020&\\bord{m.px(3):.1f}{_popin(150, 125)}\\fad(0,250)")
        elif fill > 0.05:
            top = cy - R
            m.shape(5, t + 0.15, None, p_star(R),
                    f"{ctr}\\1c{ass_color(acc)}\\bord0\\clip({xs:.0f},{top - 2:.0f},{xs + 2 * R * fill:.0f},{top + 2 * R + 2:.0f})\\fad(150,250)")
    if p.get("text2"):
        m.text(5, 0.7, None, p["text2"], f"\\an5\\pos({cx:.0f},{cy + R * 2.0:.0f})\\fad(250,250)", R * 1.2 / m.s, acc, border=3)


def t_bullets(m: Ctx, p: dict):
    W, H = m.W, m.H
    x0, y0 = W * float(p.get("x", 0.07)), H * float(p.get("y", 0.28))
    items = [s.strip() for s in (p.get("text2") or "").split("|") if s.strip()]
    head = p.get("text") or ""
    size = float(p.get("size") or 46)
    f = m.px(size)
    icon = p.get("icon") or "check"
    acc = p.get("color") or ("#E74C3C" if icon == "cross" else "#2ECC71")
    row = f * 1.75
    hh = f * 1.6 if head else 0
    iw = max([tw(t, f) for t in items] + [tw(head, f * 1.1)]) if (items or head) else 100
    w = iw + m.px(150)
    h = hh + row * len(items) + m.px(30)
    m.shape(3, 0.0, None, p_rrect(w, h, m.px(26)),
            f"\\an7\\pos({x0:.0f},{y0:.0f})\\1c{ass_color(p.get('bg') or '#101820')}\\1a&H38&{_popin(200, 103)}\\fad(0,250)")
    if head:
        m.text(5, 0.1, None, head, f"\\an4\\pos({x0 + m.px(36):.0f},{y0 + hh / 2 + m.px(8):.0f})\\fad(200,250)", size * 1.1,
               p.get("text_color") or "#FFFFFF")
        m.shape(4, 0.1, None, p_rect(w - m.px(72), m.px(5)),
                f"\\an7\\pos({x0 + m.px(36):.0f},{y0 + hh - m.px(2):.0f})\\1c{ass_color(acc)}\\fscx0\\t(0,400,\\fscx100)\\fad(0,250)")
    for i, it in enumerate(items):
        t = 0.4 + 0.5 * i
        cy = y0 + hh + row * i + row / 2 + m.px(12)
        r = f * 0.62
        ix = x0 + m.px(36)
        m.shape(4, t, None, p_circle(r), f"\\an4\\pos({ix:.0f},{cy:.0f})\\1c{ass_color(acc)}{_popin(150, 125)}\\fad(0,250)")
        if icon in ("check", "cross"):
            s = r * 2
            m.shape(5, t, None, p_check(s) if icon == "check" else p_cross(s),
                    f"\\an4\\pos({ix:.0f},{cy:.0f})\\1c&HFFFFFF&{_popin(150, 125)}\\fad(0,250)")
        tx = ix + r * 2 + m.px(22)
        m.text(5, t, None, it, f"\\an4\\move({tx - m.px(40):.0f},{cy:.0f},{tx:.0f},{cy:.0f},0,260)\\fad(200,250)", size,
               p.get("text_color") or "#FFFFFF", bold=False)


def t_badge(m: Ctx, p: dict):
    W, H = m.W, m.H
    cx, cy = W * float(p.get("x", 0.82)), H * float(p.get("y", 0.2))
    r = m.px(float(p.get("size") or 96))
    acc = p.get("color") or "#FF3B30"
    org = f"\\org({cx:.0f},{cy:.0f})"
    rot = "\\frz30\\t(0,300,\\frz-8)\\t(300,460,\\frz4)\\t(460,600,\\frz0)"
    m.shape(4, 0.0, None, p_circle(r),
            f"\\an5\\pos({cx:.0f},{cy:.0f}){org}\\1c{ass_color(acc)}\\3c&HFFFFFF&\\bord{m.px(7):.1f}{_popin(220, 125)}{rot}\\fad(0,220)")
    txt = p.get("text") or "MỚI"
    fs = (r * 2 * 0.78) / max(2.2, tw(txt, 1.0))
    fs = min(fs, r * 0.95) / m.s
    m.text(5, 0.0, None, txt, f"\\an5\\pos({cx:.0f},{cy - (r * 0.12 if p.get('text2') else 0):.0f}){org}{_popin(220, 125)}{rot}\\fad(0,220)",
           fs, p.get("text_color") or "#FFFFFF")
    if p.get("text2"):
        m.text(5, 0.0, None, p["text2"], f"\\an5\\pos({cx:.0f},{cy + r * 0.5:.0f}){org}{_popin(220, 125)}{rot}\\fad(0,220)",
               fs * 0.42, p.get("text_color") or "#FFFFFF", bold=False)


def t_highlight_box(m: Ctx, p: dict):
    W, H = m.W, m.H
    cx, cy = W * float(p.get("x", 0.5)), H * float(p.get("y", 0.5))
    bw, bh = W * float(p.get("w", 0.4)), H * float(p.get("h", 0.2))
    acc = p.get("color") or DEFAULT_ACCENT
    th = m.px(7)
    t = 0.0
    k = 0
    while t < m.dur:
        a, b = t, min(t + 0.5, m.dur)
        s0, s1 = (112, 100) if k == 0 else ((100, 105) if k % 2 else (105, 100))
        m.shape(4, a, b, p_rrect(bw, bh, m.px(18)),
                f"\\an5\\pos({cx:.0f},{cy:.0f})\\1a&HFF&\\3c{ass_color(acc)}\\bord{th:.1f}\\fscx{s0}\\fscy{s0}"
                f"\\t(0,{int((b - a) * 1000)},\\fscx{s1}\\fscy{s1})" + (_fad(150, 0) if k == 0 else "")
                + (_fad(0, 250) if b >= m.dur - 1e-3 else ""))
        t += 0.5
        k += 1
    if p.get("text"):
        f = m.px(float(p.get("size") or 38))
        lw, lh = tw(p["text"], f) + m.px(36), f * 1.0 + m.px(22)
        lx, ly = cx - bw / 2, cy - bh / 2 - lh - m.px(8)
        m.shape(5, 0.15, None, p_rrect(lw, lh, m.px(12)), f"\\an7\\pos({lx:.0f},{ly:.0f})\\1c{ass_color(acc)}\\fad(200,250)")
        m.text(6, 0.15, None, p["text"], f"\\an4\\pos({lx + m.px(18):.0f},{ly + lh / 2:.0f})\\fad(200,250)",
               float(p.get("size") or 38), p.get("text_color") or "#101820")


def t_arrow(m: Ctx, p: dict):
    W, H = m.W, m.H
    cx, cy = W * float(p.get("x", 0.5)), H * float(p.get("y", 0.5))
    w, h = m.px(float(p.get("size") or 80)), m.px(float(p.get("size") or 80)) * 1.5
    acc = p.get("color") or DEFAULT_ACCENT
    d = (p.get("dir") or "down").lower()
    rot, (dx, dy) = {"down": (0, (0, 1)), "right": (90, (1, 0)), "up": (180, (0, -1)), "left": (270, (-1, 0))}.get(d, (0, (0, 1)))
    amp = m.px(34)
    t, k = 0.0, 0
    while t < m.dur:
        a, b = t, min(t + 0.4, m.dur)
        s, e = (0, 1) if k % 2 == 0 else (1, 0)
        x1, y1 = cx - dx * amp * 0.5 + dx * amp * s, cy - dy * amp * 0.5 + dy * amp * s
        x2, y2 = cx - dx * amp * 0.5 + dx * amp * e, cy - dy * amp * 0.5 + dy * amp * e
        m.shape(4, a, b, p_arrow(w, h),
                f"\\an5\\move({x1:.0f},{y1:.0f},{x2:.0f},{y2:.0f})\\frz{rot}\\1c{ass_color(acc)}\\3c&H101010&\\bord{m.px(5):.1f}"
                + (_fad(150, 0) if k == 0 else "") + (_fad(0, 220) if b >= m.dur - 1e-3 else ""))
        t += 0.4
        k += 1


def t_progress_bar(m: Ctx, p: dict):
    W, H = m.W, m.H
    th = m.px(float(p.get("size") or 12))
    y = H * float(p.get("y", 0.985 if (p.get("position") or "bottom") == "bottom" else 0.0))
    if (p.get("position") or "bottom") == "bottom":
        y = H - th - H * 0.004 if p.get("y") is None else y
    acc = p.get("color") or DEFAULT_ACCENT
    m.shape(3, 0.0, None, p_rect(W, th), f"\\an7\\pos(0,{y:.0f})\\1c&H000000&\\1a&H90&")
    d = int(m.dur * 1000)
    m.shape(4, 0.0, None, p_rect(W, th), f"\\an7\\pos(0,{y:.0f})\\1c{ass_color(acc)}\\fscx0\\t(0,{d},\\fscx100)")


# ------------------------------------------------------------------ mẫu mới (dance / tự sự / khám phá / intro)
def t_flash(m: Ctx, p: dict):
    """Chớp sáng toàn khung (đặt đúng beat)."""
    a0 = int(255 * (1 - max(0.05, min(1.0, float(p.get("value", 0.85))))))
    d = int(m.dur * 1000)
    m.shape(8, 0.0, None, p_rect(m.W + 4, m.H + 4),
            f"\\an7\\pos(-2,-2)\\1c{ass_color(p.get('color') or '#FFFFFF')}\\1a&H{a0:02X}&\\t(0,{d},\\1a&HFF&)")


def _layout_words(m: Ctx, words: list[str], f: float, maxw: float) -> list[list[tuple[str, float]]]:
    lines, cur, cw = [], [], 0.0
    sp = tw(" ", f)
    for w in words:
        ww = tw(w, f)
        if cur and cw + sp + ww > maxw:
            lines.append(cur)
            cur, cw = [], 0.0
        cur.append((w, ww))
        cw += (sp if len(cur) > 1 else 0) + ww
    if cur:
        lines.append(cur)
    return lines


def t_kinetic(m: Ctx, p: dict):
    """Chữ động: từng chữ rơi vào có nảy + mờ chuyển động; từ khóa (text2 'a|b') đổi màu, to hơn."""
    W, H = m.W, m.H
    txt = p.get("text") or ""
    if p.get("upper", True):
        txt = txt.upper()
    keys = {k.strip().upper() for k in (p.get("text2") or "").split("|") if k.strip()}
    size = float(p.get("size") or 96)
    f = m.px(size)
    lines = _layout_words(m, txt.split(), f, W * 0.84)
    lh = f * 1.18
    y0 = H * float(p.get("y", 0.4)) - lh * (len(lines) - 1) / 2
    acc = p.get("color") or DEFAULT_ACCENT
    stag = float(p.get("value", 0.12)) if p.get("value") else 0.12
    i = 0
    for li, ln in enumerate(lines):
        total = sum(w for _, w in ln) + tw(" ", f) * (len(ln) - 1)
        x = W * float(p.get("x", 0.5)) - total / 2
        y = y0 + li * lh
        for w, ww in ln:
            key = w.strip(".,!?").upper() in keys
            cx = x + ww / 2
            t = i * stag
            col = acc if key else (p.get("text_color") or "#FFFFFF")
            sc = 118 if key else 100
            m.text(5, t, None, w, f"\\an5\\move({cx:.0f},{y - m.px(90):.0f},{cx:.0f},{y:.0f},0,230)"
                                  f"\\fscx{sc}\\fscy{int(sc * 1.45)}\\blur6\\t(0,230,\\fscy{sc}\\blur0)\\fad(100,220)",
                   size, col, border=6)
            x += ww + tw(" ", f)
            i += 1


def t_glitch(m: Ctx, p: dict):
    """Chữ glitch tách màu RGB + lát cắt giật (công nghệ, gaming, chuyển cảnh mạnh)."""
    import random
    W, H = m.W, m.H
    txt = p.get("text") or ""
    size = float(p.get("size") or 100)
    cx, cy = W * float(p.get("x", 0.5)), H * float(p.get("y", 0.42))
    f = m.px(size)
    R = random.Random(hash(txt) & 0xFFFF)
    m.text(5, 0.0, None, txt, f"\\an5\\pos({cx:.0f},{cy:.0f})\\fad(60,200)", size, p.get("text_color") or "#FFFFFF", border=0)
    t, step = 0.0, 0.06
    while t < m.dur - 0.05:
        burst = (t < 0.5) or (int(t / 1.0) != int((t - step) / 1.0) or (t % 1.0) < 0.18)
        a, b = t, min(t + step, m.dur)
        dx = m.px(R.uniform(8, 26)) if burst else m.px(3)
        dy = m.px(R.uniform(-6, 6)) if burst else 0
        m.text(4, a, b, txt, f"\\an5\\pos({cx - dx:.0f},{cy + dy:.0f})\\1a&H50&", size, "#FF1E3C", border=0)
        m.text(4, a, b, txt, f"\\an5\\pos({cx + dx:.0f},{cy - dy:.0f})\\1a&H50&", size, "#00E5FF", border=0)
        if burst:
            for _ in range(2):
                y1 = cy - f * 0.6 + R.random() * f * 1.0
                y2 = y1 + f * R.uniform(0.08, 0.22)
                sx = m.px(R.uniform(-40, 40))
                m.text(6, a, b, txt, f"\\an5\\pos({cx + sx:.0f},{cy:.0f})\\clip(0,{y1:.0f},{W},{y2:.0f})", size,
                       p.get("text_color") or "#FFFFFF", border=0)
        t += step


def _typed(m: Ctx, layer: int, t0: float, txt: str, x: float, y: float, size: float, color: str, cps: float,
           cursor_color: str, end: float | None = None, bold: bool = True, an: int = 4):
    """Gõ chữ từng ký tự kèm con trỏ khối; xong thì con trỏ nhấp nháy."""
    n = len(txt)
    dt = 1.0 / max(4.0, cps)
    end = m.dur if end is None else end
    for i in range(1, n + 1):
        a = t0 + (i - 1) * dt
        b = t0 + i * dt if i < n else end
        if a >= end:
            break
        cur = "{\\c" + ass_color(cursor_color) + "}▌"
        if i == n:   # nhấp nháy
            tt = a
            on = True
            while tt < b:
                bb = min(tt + 0.45, b)
                m.text(layer, tt, bb, txt, f"\\an{an}\\pos({x:.0f},{y:.0f})", size, color, bold=bold,
                       suffix=cur if on else "{\\alpha&HFF&}▌")
                on, tt = not on, bb
        else:
            m.text(layer, a, b, txt[:i], f"\\an{an}\\pos({x:.0f},{y:.0f})", size, color, bold=bold, suffix=cur)


def t_typewriter(m: Ctx, p: dict):
    """Gõ chữ có con trỏ (tự sự, trích dẫn, câu hỏi mở đầu)."""
    W, H = m.W, m.H
    txt = p.get("text") or ""
    size = float(p.get("size") or 64)
    f = m.px(size)
    x = W * float(p.get("x", 0.5)) - min(tw(txt, f), W * 0.9) / 2
    _typed(m, 5, 0.1, txt, x, H * float(p.get("y", 0.5)), size, p.get("text_color") or "#FFFFFF",
           float(p.get("value") or 16), p.get("color") or DEFAULT_ACCENT)


def t_logo_reveal(m: Ctx, p: dict):
    """Kết video: tên thương hiệu hiện từ mờ, gạch kẻ chạy ra, slogan gõ chữ."""
    W, H = m.W, m.H
    cx, cy = W * float(p.get("x", 0.5)), H * float(p.get("y", 0.45))
    name = p.get("text") or ""
    size = float(p.get("size") or 110)
    f = m.px(size)
    acc = p.get("color") or DEFAULT_ACCENT
    m.text(5, 0.0, None, name, f"\\an5\\pos({cx:.0f},{cy:.0f})\\blur18\\fscx112\\fscy112\\alpha&HFF&"
                               f"\\t(0,450,\\blur0\\fscx100\\fscy100\\alpha&H00&)\\fad(0,300)",
           size, p.get("text_color") or "#FFFFFF", border=0)
    lw = min(tw(name, f) * 0.9, W * 0.8)
    m.shape(4, 0.45, None, p_rect(lw, m.px(6)), f"\\an4\\pos({cx - lw / 2:.0f},{cy + f * 0.68:.0f})\\1c{ass_color(acc)}"
                                                f"\\fscx0\\t(0,380,\\fscx100)\\fad(0,300)")
    tag = p.get("text2") or ""
    if tag:
        ts = size * 0.36
        _typed(m, 5, 0.85, tag, cx - min(tw(tag, m.px(ts)), W * 0.9) / 2, cy + f * 1.05, ts,
               p.get("text_color") or "#FFFFFF", 22, acc, bold=False)


def t_hud_frame(m: Ctx, p: dict):
    """Khung HUD kiểu máy quay: góc ngắm, tiêu đề, REC nhấp nháy, timecode chạy (vlog, khám phá)."""
    W, H = m.W, m.H
    col = p.get("text_color") or "#FFFFFF"
    mono = p.get("font") or "Consolas"
    mg_, L, th = m.px(46), m.px(70), m.px(5)
    corners = [(mg_, mg_, 1, 1), (W - mg_, mg_, -1, 1), (mg_, H - mg_, 1, -1), (W - mg_, H - mg_, -1, -1)]
    for x, y, sx, sy in corners:
        path = (f"m 0 0 l {L * sx:.0f} 0 {L * sx:.0f} {th * sy:.0f} {th * sx:.0f} {th * sy:.0f} "
                f"{th * sx:.0f} {L * sy:.0f} 0 {L * sy:.0f}")
        m.shape(4, 0.0, None, path, f"\\an7\\pos({x:.0f},{y:.0f})\\1c{ass_color(col)}\\fad(250,250)")
    fs = float(p.get("size") or 30)
    old = m.font
    m.font = mono
    if p.get("text"):
        m.text(5, 0.0, None, p["text"].upper(), f"\\an7\\pos({mg_ + m.px(20):.0f},{mg_ + m.px(22):.0f})\\fad(250,250)", fs, col)
    if p.get("text2"):
        m.text(5, 0.0, None, p["text2"].upper(), f"\\an9\\pos({W - mg_ - m.px(20):.0f},{mg_ + m.px(22):.0f})\\fad(250,250)",
               fs * 0.8, col, bold=False)
    # REC nhấp nháy
    t, on = 0.0, True
    while t < m.dur:
        b = min(t + 0.6, m.dur)
        if on:
            m.shape(5, t, b, p_circle(m.px(11)), f"\\an5\\pos({W - mg_ - m.px(150):.0f},{mg_ + m.px(80):.0f})\\1c&H3C1EFF&")
        t, on = b, not on
    m.text(5, 0.0, None, "REC", f"\\an4\\pos({W - mg_ - m.px(128):.0f},{mg_ + m.px(80):.0f})\\fad(250,250)", fs, col)
    # timecode chạy
    step = 0.1 if m.dur <= 30 else 1.0
    t = 0.0
    t0 = float(p.get("value") or 0.0)
    while t < m.dur - 1e-6:
        b = min(t + step, m.dur)
        tc = t0 + m.t0 + t
        hh, rem = divmod(int(tc), 3600)
        mm, ss = divmod(rem, 60)
        ff = int((tc - int(tc)) * 30)
        m.text(5, t, b, f"{hh:02d}:{mm:02d}:{ss:02d}:{ff:02d}", f"\\an1\\pos({mg_ + m.px(20):.0f},{H - mg_ - m.px(18):.0f})",
               fs * 0.9, col, bold=False)
        t = b
    m.font = old


def t_chapter(m: Ctx, p: dict):
    """Nhãn chương lớn: số + tên chương (tự sự, khám phá, hướng dẫn nhiều phần)."""
    W, H = m.W, m.H
    x0, y0 = W * float(p.get("x", 0.07)), H * float(p.get("y", 0.2))
    num = p.get("text2") or "01"
    title = (p.get("text") or "").upper()
    size = float(p.get("size") or 64)
    acc = p.get("color") or DEFAULT_ACCENT
    fn = m.px(size * 2.2)
    m.text(4, 0.0, None, num, f"\\an7\\move({x0 - m.px(60):.0f},{y0:.0f},{x0:.0f},{y0:.0f},0,300)\\1a&HFF&\\3c{ass_color(acc)}"
                              f"\\bord{m.px(4):.1f}\\fad(150,250)", size * 2.2, acc)
    bx = x0 + tw(num, fn) + m.px(26)
    m.shape(4, 0.15, None, p_rect(m.px(8), fn * 0.9), f"\\an7\\pos({bx:.0f},{y0 + fn * 0.12:.0f})\\1c{ass_color(acc)}"
                                                       f"\\fscy0\\t(0,260,\\fscy100)\\fad(0,250)")
    m.text(5, 0.25, None, title, f"\\an4\\move({bx + m.px(10):.0f},{y0 + fn * 0.57:.0f},{bx + m.px(34):.0f},{y0 + fn * 0.57:.0f},0,300)"
                                 f"\\fad(200,250)", size, p.get("text_color") or "#FFFFFF", border=4)


# ------------------------------------------------------------------ nét vẽ tay & bộ đếm
def _noise(seed: int):
    import random
    R = random.Random(seed)
    a = [(R.uniform(0.5, 1.5), R.uniform(0, 6.28), R.uniform(0.02, 0.06)) for _ in range(3)]
    return lambda t: sum(amp * math.sin(f * t * 6.28 + ph) for f, ph, amp in a)


def scribble_points(shape: str, w: float, h: float, seed: int = 1) -> list[tuple[float, float]]:
    """Điểm của nét vẽ tay (gốc toạ độ = tâm). Có rung nhẹ cho giống tay vẽ."""
    nz = _noise(seed)
    pts = []
    if shape == "circle":
        n = 64
        for i in range(n + 1):
            t = -0.15 + (2 * math.pi + 0.55) * i / n
            k = 1 + nz(i / n) * 1.5 + 0.06 * (i / n)
            pts.append((w / 2 * k * math.cos(t), h / 2 * k * math.sin(t) - h * 0.03 * (i / n)))
    elif shape == "underline":
        n = 30
        for i in range(n + 1):
            u = i / n
            pts.append((-w / 2 + w * u, h * (0.04 * math.sin(u * 3.1) + nz(u) * 0.6)))
    elif shape == "double":
        n = 30
        for i in range(n + 1):
            u = i / n
            pts.append((-w / 2 + w * u, h * (0.03 * math.sin(u * 3.1) + nz(u) * 0.5)))
        for i in range(n + 1):
            u = 1 - i / n
            pts.append((-w * 0.45 + w * 0.92 * u, h * 0.35 + h * nz(u + 0.3) * 0.5))
    elif shape == "cross":
        n = 16
        for i in range(n + 1):
            u = i / n
            pts.append((-w / 2 + w * u, -h / 2 + h * u + h * nz(u) * 0.5))
        for i in range(n + 1):
            u = i / n
            pts.append((w / 2 - w * u, -h / 2 + h * u + h * nz(u + 1) * 0.5))
    elif shape == "box":
        c = [(-w / 2, -h / 2), (w / 2, -h / 2), (w / 2, h / 2), (-w / 2, h / 2), (-w / 2 - w * 0.02, -h / 2 + h * 0.08)]
        for (x1, y1), (x2, y2) in zip(c, c[1:]):
            for i in range(10):
                u = i / 10
                pts.append((x1 + (x2 - x1) * u + w * nz(u) * 0.2, y1 + (y2 - y1) * u + h * nz(u + 2) * 0.3))
    elif shape == "arrow":
        n = 24
        for i in range(n + 1):
            u = i / n
            pts.append((-w / 2 + w * u, h / 2 - h * u + h * 0.25 * math.sin(u * math.pi)))
        tip = pts[-1]
        pts += [(tip[0] - w * 0.18, tip[1] + h * 0.02), tip, (tip[0] - w * 0.02, tip[1] + h * 0.22)]
    return pts


def p_stroke(pts: list[tuple[float, float]], th: float, ox: float = 0, oy: float = 0) -> str:
    """Biến đường gấp khúc thành đa giác nét bút (đầu cuối thon)."""
    if len(pts) < 2:
        return ""
    left, right = [], []
    n = len(pts)
    for i, (x, y) in enumerate(pts):
        x0, y0 = pts[max(0, i - 1)]
        x1, y1 = pts[min(n - 1, i + 1)]
        dx, dy = x1 - x0, y1 - y0
        L = math.hypot(dx, dy) or 1.0
        taper = min(1.0, 0.35 + 0.65 * min(i, n - 1 - i) / max(1, n * 0.15))
        nx, ny = -dy / L * th / 2 * taper, dx / L * th / 2 * taper
        left.append((ox + x + nx, oy + y + ny))
        right.append((ox + x - nx, oy + y - ny))
    poly = left + right[::-1]
    return "m " + " l ".join(f"{x:.0f} {y:.0f}" for x, y in poly)


def draw_scribble(m: "Ctx", layer: int, t0: float, shape: str, cx: float, cy: float, w: float, h: float, color: str,
                  th: float, draw_ms: int = 350, seed: int = 1, end: float | None = None):
    """Vẽ dần nét bút theo đường đi (như tay đang vẽ), sau đó giữ nguyên tới end."""
    pts = scribble_points(shape, w, h, seed)
    steps = max(4, int(draw_ms / 1000 * 30))
    for k in range(1, steps + 1):
        a = t0 + (k - 1) / 30.0
        b = t0 + k / 30.0 if k < steps else (m.dur if end is None else end)
        sub = pts[:max(2, int(len(pts) * k / steps))]
        m.shape(layer, a, b, p_stroke(sub, th, cx, cy), f"\\an7\\pos(0,0)\\1c{ass_color(color)}" + ("\\fad(0,200)" if k == steps else ""))


def t_scribble(m: Ctx, p: dict):
    """Nét vẽ tay: khoanh tròn / gạch chân / gạch chéo / mũi tên / khung, vẽ dần ra."""
    W, H = m.W, m.H
    shape = p.get("shape") or "circle"
    w, h = W * float(p.get("w", 0.45)), H * float(p.get("h", 0.07))
    draw_scribble(m, 6, 0.0, shape, W * float(p.get("x", 0.5)), H * float(p.get("y", 0.5)), w, h,
                  p.get("color") or "#FF3B6B", m.px(float(p.get("size") or 9)), int(float(p.get("value") or 0.35) * 1000),
                  seed=int(abs(hash(shape + str(p.get("x")))) % 997))


def _parse_num(s: str) -> tuple[float, int, str, str]:
    """'2.3M' -> (2.3, 1 chữ số thập phân, tiền tố '', hậu tố 'M'); '1.250.000đ' -> (1250000, 0, '', 'đ')."""
    import re
    s = (s or "0").strip()
    mt = re.match(r"^(\D*?)([\d.,]+)(.*)$", s)
    if not mt:
        return 0.0, 0, "", s
    pre, num, suf = mt.groups()
    if num.count(".") > 1 or (num.count(".") == 1 and len(num.split(".")[1]) == 3 and suf.strip().lower() in ("đ", "d", "vnd", "")):
        val, dec = float(num.replace(".", "").replace(",", ".")), 0           # 1.250.000 kiểu Việt
        if "," in num:
            dec = len(num.split(",")[1])
    else:
        num2 = num.replace(",", ".")
        val = float(num2)
        dec = len(num2.split(".")[1]) if "." in num2 else 0
    return val, dec, pre, suf


def _fmt_num(v: float, dec: int, pre: str, suf: str, viet: bool) -> str:
    if viet and dec == 0:
        body = f"{int(round(v)):,}".replace(",", ".")
    else:
        body = f"{v:.{dec}f}"
    return f"{pre}{body}{suf}"


def p_eye(r):
    k = r * 0.5523
    return (f"m 0 {r * 0.55:.0f} b {r * 0.5:.0f} {-r * 0.05:.0f} {r * 1.5:.0f} {-r * 0.05:.0f} {2 * r:.0f} {r * 0.55:.0f} "
            f"b {r * 1.5:.0f} {r * 1.15:.0f} {r * 0.5:.0f} {r * 1.15:.0f} 0 {r * 0.55:.0f}")


def p_heart(r):
    return (f"m {r:.0f} {r * 1.8:.0f} b {r * 0.2:.0f} {r * 1.2:.0f} 0 {r * 0.7:.0f} 0 {r * 0.5:.0f} "
            f"b 0 {r * 0.1:.0f} {r * 0.35:.0f} 0 {r * 0.55:.0f} 0 b {r * 0.75:.0f} 0 {r * 0.95:.0f} {r * 0.15:.0f} {r:.0f} {r * 0.35:.0f} "
            f"b {r * 1.05:.0f} {r * 0.15:.0f} {r * 1.25:.0f} 0 {r * 1.45:.0f} 0 b {r * 1.65:.0f} 0 {2 * r:.0f} {r * 0.1:.0f} {2 * r:.0f} {r * 0.5:.0f} "
            f"b {2 * r:.0f} {r * 0.7:.0f} {r * 1.8:.0f} {r * 1.2:.0f} {r:.0f} {r * 1.8:.0f}")


def t_counter(m: Ctx, p: dict):
    """Bộ đếm số chạy từ text -> text2 (view, like, đơn hàng, giá, %), kèm icon."""
    W, H = m.W, m.H
    cx, cy = W * float(p.get("x", 0.78)), H * float(p.get("y", 0.25))
    a, dec_a, pre, suf = _parse_num(p.get("text") or "0")
    b, dec_b, pre2, suf2 = _parse_num(p.get("text2") or p.get("text") or "0")
    dec = max(dec_a, dec_b)
    viet = "." in (p.get("text2") or "") and dec == 0
    size = float(p.get("size") or 80)
    col = p.get("text_color") or "#FFFFFF"
    acc = p.get("color") or "#FFFFFF"
    icon = p.get("icon") or "eye"
    r = m.px(size * 0.42)
    if icon != "none":
        iy = cy - m.px(size * 0.95)
        if icon == "eye":
            m.shape(4, 0.0, None, p_eye(r), f"\\an5\\pos({cx:.0f},{iy:.0f})\\1c{ass_color(acc)}{_popin(180, 120)}\\fad(0,220)")
            m.shape(5, 0.0, None, p_circle(r * 0.32), f"\\an5\\pos({cx:.0f},{iy:.0f})\\1c&H202020&{_popin(180, 120)}\\fad(0,220)")
        elif icon == "heart":
            m.shape(4, 0.0, None, p_heart(r), f"\\an5\\pos({cx:.0f},{iy:.0f})\\1c{ass_color(p.get('color') or '#FF3B5C')}"
                                              f"{_popin(180, 125)}\\t(400,550,\\fscx115\\fscy115)\\t(550,700,\\fscx100\\fscy100)\\fad(0,220)")
        elif icon == "star":
            m.shape(4, 0.0, None, p_star(r), f"\\an5\\pos({cx:.0f},{iy:.0f})\\1c{ass_color(p.get('color') or '#FFC107')}{_popin(180, 125)}\\fad(0,220)")
        elif icon == "up":
            m.shape(4, 0.0, None, p_arrow(r * 1.3, r * 1.8), f"\\an5\\pos({cx:.0f},{iy:.0f})\\frz180\\1c{ass_color(p.get('color') or '#2ECC71')}"
                                                            f"{_popin(180, 125)}\\fad(0,220)")
    run = min(m.dur - 0.3, float(p.get("value") or 1.4))
    steps = max(2, int(run * 20))
    for k in range(steps + 1):
        u = k / steps
        e = 1 - (1 - u) ** 3                        # chậm dần về cuối
        v = a + (b - a) * e
        ta = 0.15 + run * u
        tb = 0.15 + run * (k + 1) / steps if k < steps else m.dur
        txt = _fmt_num(v, dec, pre or pre2, suf2 or suf, viet)
        tags = f"\\an5\\pos({cx:.0f},{cy:.0f})"
        if k == steps:
            tags += "\\fscx118\\fscy118\\t(0,160,\\fscx100\\fscy100)\\fad(0,220)"
        m.text(5, ta, tb, txt, tags, size, col, border=5, bcolor="#000000")


TEMPLATES = {
    "lower_third": (t_lower_third, 4.0, "Thanh tên/tiêu đề góc dưới trái (text=tên, text2=chức danh/mô tả)."),
    "title_pop": (t_title_pop, 2.5, "Tiêu đề/chương nảy ra giữa khung, có gạch chân (text, text2 tùy chọn, bg tùy chọn)."),
    "callout": (t_callout, 3.0, "Hộp chú thích chỉ vào 1 điểm trên hình (x,y = hộp; tx,ty = điểm cần chỉ)."),
    "price_tag": (t_price_tag, 3.0, "Thẻ giá nảy ra, lắc nhẹ (text=giá mới, text2=giá cũ gạch ngang)."),
    "rating": (t_rating, 3.0, "Chấm sao 0-5 (value=4.5, text=tiêu chí, text2=ghi chú vd. 4.5/5)."),
    "bullets": (t_bullets, 5.0, "Danh sách ưu/nhược điểm hiện từng dòng (text=tiêu đề, text2='ý 1|ý 2|ý 3', icon=check|cross|dot)."),
    "badge": (t_badge, 2.5, "Huy hiệu tròn xoay nảy (text='MỚI', '-30%', 'HOT'; text2 tùy chọn)."),
    "highlight_box": (t_highlight_box, 2.5, "Khung nhấn quanh 1 vùng trên hình (x,y tâm; w,h kích thước theo tỷ lệ khung; text=nhãn)."),
    "arrow": (t_arrow, 2.5, "Mũi tên nảy chỉ vào chi tiết (dir=down|up|left|right)."),
    "progress_bar": (t_progress_bar, 10.0, "Thanh tiến trình chạy từ trái sang phải suốt clip (position=top|bottom)."),
    "flash": (t_flash, 0.25, "Chớp sáng toàn khung, đặt đúng beat (color, value=độ mạnh 0-1)."),
    "kinetic": (t_kinetic, 2.5, "Chữ động: từng chữ rơi vào có nảy; text2='từ khóa|từ khóa' đổi màu nhấn (hook, câu chốt)."),
    "glitch": (t_glitch, 2.0, "Chữ glitch tách màu RGB + lát cắt giật (công nghệ, gaming, chuyển đoạn mạnh)."),
    "typewriter": (t_typewriter, 3.0, "Gõ chữ từng ký tự có con trỏ nhấp nháy (tự sự, trích dẫn, câu hỏi mở đầu; value=ký tự/giây)."),
    "logo_reveal": (t_logo_reveal, 3.5, "Kết video: tên thương hiệu hiện từ mờ + gạch kẻ + slogan gõ chữ (text, text2)."),
    "hud_frame": (t_hud_frame, 10.0, "Khung HUD máy quay: góc ngắm, tiêu đề, REC nhấp nháy, timecode (vlog, khám phá)."),
    "chapter": (t_chapter, 2.5, "Nhãn chương: số lớn viền (text2='01') + tên chương (text) trượt vào."),
    "scribble": (t_scribble, 2.0, "Nét vẽ tay vẽ dần: shape=circle|underline|double|cross|arrow|box; x,y tâm; w,h kích thước; color."),
    "counter": (t_counter, 3.0, "Bộ đếm số chạy text -> text2 (vd. 2.3M -> 5.7M, 0 -> 1.250 đơn); icon=eye|heart|star|up|none."),
}


def mg_events(clip: dict, W: int, H: int, theme: dict | None = None) -> list[str]:
    spec = clip.get("mg") or {}
    name = spec.get("template")
    if theme and theme.get("accent") and not spec.get("color") and name != "flash":
        spec = {**spec, "color": theme["accent"]}      # màu chủ đạo dự án (theme_set) khi mẫu không tự đặt màu
    if name not in TEMPLATES:
        return []
    m = Ctx(W, H, float(clip["start"]), float(clip["duration"]), spec)
    TEMPLATES[name][0](m, spec)
    # 24/11 (đợt 2): dời / phóng to / xoay cả khối + thứ tự lớp — xem mg_transform.py (không có tf: y như cũ)
    from . import mg_transform as MT
    lines = MT.apply(m.lines, MT.tf_of(spec), W, H)
    return MT.layer_shift(lines, int(spec.get("z") or 0))


def style_line(W: int, H: int) -> str:
    return ("Style: MG,Arial,40,&H00FFFFFF,&H00FFFFFF,&H00000000,&H00000000,-1,0,0,0,100,100,0,0,1,0,0,5,0,0,0,1")


from . import motion_editorial  # noqa: E402,F401  (đăng ký thêm mẫu editorial/explainer/bignum/...)
from . import motion_scene  # noqa: E402,F401  (icon nét mảnh tự vẽ, cảnh sơ đồ, khung hình-trong-hình)
