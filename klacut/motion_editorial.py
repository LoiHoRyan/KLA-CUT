"""Motion graphics kiểu "editorial" (tạp chí / agency): chữ xếp tầng hiện từng chữ từ mờ, cụm nhấn in nghiêng
có chân (serif) màu nhấn, cảnh giải thích nền tối có lưới, số khổng lồ, bảng số liệu vẽ dần, icon nét mảnh.

Cú pháp chữ (text) cho editorial / explainer:
    "Ngưng thu | _thuế nhà thầu_ | qua thẻ"     -> 3 tầng; tầng bọc _..._ là chú thích nhỏ in nghiêng
    "Với doanh nghiệp | _nếu có thể_ | *tự kê khai*"  -> *...* = cụm nhấn serif nghiêng, to, màu nhấn
    Dấu | hoặc xuống dòng để tách tầng. Có thể nhấn vài chữ giữa dòng: "sẽ mất thêm *7%*".
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess

from . import motion as M
from .motion import Ctx, _parse_num, _fmt_num, _popin, p_check, p_circle, p_line, p_rect, p_rrect
from .subtitles import ass_color

LIME = "#D4FF3A"
SERIF = "Georgia"

_FP: dict = {}


def _font_file(kind: str) -> str | None:
    """kind: sans (Arial đậm) | serif_bi (Georgia đậm nghiêng) | serif_i (Georgia nghiêng)."""
    if kind in _FP:
        return _FP[kind]
    if kind == "sans":
        _FP[kind] = M._arial_bold_path()
        return _FP[kind]
    win = {"serif_bi": "georgiaz.ttf", "serif_i": "georgiai.ttf"}[kind]
    mac = {"serif_bi": "Georgia Bold Italic.ttf", "serif_i": "Georgia Italic.ttf"}[kind]
    path = None
    for f in (os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts", win),
              "/System/Library/Fonts/Supplemental/" + mac, "/Library/Fonts/" + mac):
        if os.path.exists(f):
            path = f
            break
    if path is None and shutil.which("fc-match"):
        try:
            q = "Georgia:bold:italic" if kind == "serif_bi" else "Georgia:italic"
            path = subprocess.run(["fc-match", "-f", "%{file}", q], capture_output=True, text=True,
                                  timeout=5).stdout.strip() or None
        except Exception:
            path = None
    _FP[kind] = path
    return path


EM = 1 / 1.15      # libass: \\fs = cao dòng (ascent+descent) ~ 1.15 em -> chữ thật nhỏ hơn cỡ Pillow


def tw2(text: str, size: float, kind: str = "sans") -> float:
    size = size * EM
    if kind == "sans":
        return M.tw(text, size)
    path = _font_file(kind)
    if path:
        try:
            from PIL import ImageFont
            key = ("ed", path)
            if key not in _FP:
                _FP[key] = ImageFont.truetype(path, 100)
            return _FP[key].getlength(text) * size / 100.0
        except Exception:
            pass
    return M.tw(text, size) * 0.95


# ------------------------------------------------------------------ bố cục chữ xếp tầng
def parse_stack(text: str) -> list[dict]:
    """-> [{note: bool, runs: [(word, accent)]}]"""
    out = []
    for raw in re.split(r"\s*\|\s*|\n", text or ""):
        raw = raw.strip()
        if not raw:
            continue
        if len(raw) > 2 and raw.startswith("_") and raw.endswith("_"):
            out.append({"note": True, "runs": [(w, False) for w in raw[1:-1].split()]})
            continue
        runs, acc = [], False
        for tok in re.split(r"(\*)", raw):
            if tok == "*":
                acc = not acc
                continue
            runs += [(w, acc) for w in tok.split()]
        out.append({"note": False, "runs": runs})
    return out


def _word_style(m: Ctx, note: bool, accent: bool, f: float) -> tuple[str, float, str, str]:
    """-> (kind đo chữ, cỡ px, tag font ASS, tên font)"""
    if note:
        return "serif_i", f * 0.46, f"\\fn{SERIF}\\b0\\i1", SERIF
    if accent:
        return "serif_bi", f * 1.22, f"\\fn{SERIF}\\b1\\i1", SERIF
    return "sans", f, f"\\fn{m.font}\\b1\\i0", m.font


def stack_text(m: Ctx, p: dict, y_top: float, t_start: float = 0.0, size: float = 92.0,
               color: str = "#FFFFFF", accent: str = LIME, layout: str = "center", stag: float = 0.09,
               x: float = 0.5, layer: int = 6) -> float:
    """Vẽ chữ xếp tầng, mỗi tầng 1 dòng ASS; từng chữ hiện dần (mờ + xám -> rõ) bằng \\t nội dòng,
    nên khoảng cách chữ do libass tự lo (không lệch font). Trả về y đáy khối chữ."""
    W = m.W
    f = m.px(size)
    maxw = W * 0.88
    rows = []
    for ln in parse_stack(p.get("text") or ""):
        cur, cw = [], 0.0
        for w, acc in ln["runs"]:                    # tự xuống dòng nếu quá rộng (ước lượng)
            kind, fs, _, _ = _word_style(m, ln["note"], acc, f)
            ww = tw2(w, fs, kind)
            sp = tw2(" ", fs, kind)
            if cur and cw + sp + ww > maxw:
                rows.append((ln["note"], cur))
                cur, cw = [], 0.0
            cur.append((w, acc, fs))
            cw += (sp if len(cur) > 1 else 0) + ww
        if cur:
            rows.append((ln["note"], cur))
    dark = color.upper() in ("#000000", "#111111", "#141414", "#1A1A1A", "#222222")
    sh = ass_color("#FFFFFF" if dark else "#000000")
    y = y_top
    i = 0
    big_idx = 0
    for note, wl in rows:
        hmax = max(fs for _, _, fs in wl)
        if note:
            y += hmax * 0.05
        if layout == "left":
            an, xx = 7, W * x
        else:
            off = 0.0
            if layout == "stagger" and not note:
                off = (-0.04 if big_idx % 2 == 0 else 0.06) * W
            an, xx = 8, W * x + off
        if not note:
            big_idx += 1
        t_row = t_start + i * stag
        body = []
        for k, (w, acc, fs) in enumerate(wl):
            _, _, ftag, _ = _word_style(m, note, acc, f)
            col = accent if acc else color
            a_ms = int(k * stag * 1000)
            start_col = ass_color("#9A9A9A" if not acc else "#7E8C40")
            seg = (f"{{{ftag}\\fs{int(fs)}\\c{start_col}\\1a&HFF&\\3a&HFF&\\blur10"
                   f"\\t({a_ms},{a_ms + 340},\\1a&H00&\\3a&HB4&\\blur0.6\\c{ass_color(col)})}}")
            body.append(seg + M._esc(w))
            i += 1
        dy = m.px(18)
        tags = (f"\\an{an}\\move({xx:.0f},{y + dy:.0f},{xx:.0f},{y:.0f},0,420)\\q2"
                f"\\bord{m.px(2.4):.1f}\\3c{sh}\\3a&HB4&\\shad0\\fad(0,240)")
        m.ev(layer, t_row, None, tags, " ".join(body))
        y += hmax * (1.0 if not note else 0.9)
        if note:
            y -= f * 0.1
    return y


# ------------------------------------------------------------------ mẫu
def t_editorial(m: Ctx, p: dict):
    """Tiêu đề kiểu tạp chí: chữ đậm xếp tầng, hiện từng chữ từ mờ; _chú thích_ nhỏ nghiêng; *nhấn* serif màu."""
    stack_text(m, p, m.H * float(p.get("y", 0.1)), 0.0, float(p.get("size") or 150),
               p.get("text_color") or "#FFFFFF", p.get("color") or LIME, p.get("layout") or "stagger",
               float(p.get("value") or 0.09), float(p.get("x", 0.5)))


def _backdrop(m: Ctx, p: dict, layer: int = 1):
    W, H = m.W, m.H
    bg = p.get("bg") or "#0A0A0B"
    acc = p.get("color") or LIME
    m.shape(layer, 0.0, None, p_rect(W, H), f"\\an7\\pos(0,0)\\1c{ass_color(bg)}\\fad(220,220)")
    m.shape(layer + 1, 0.0, None, p_circle(W * 0.62),
            f"\\an5\\pos({W / 2:.0f},{-W * 0.18:.0f})\\1c{ass_color(acc)}\\1a&HE4&\\blur{m.px(120):.0f}\\fad(400,220)")
    step = W / 6
    th = max(1.0, m.px(1.6))
    k = 1
    while k * step < H:                                         # lưới mờ
        y = k * step
        m.shape(layer + 1, 0.05, None, p_rect(W, th),
                f"\\an7\\pos(0,{y:.0f})\\1c&HFFFFFF&\\1a&HE4&\\clip(0,0,1,{H})\\t(0,600,\\clip(0,0,{W},{H}))\\fad(0,220)")
        k += 1
    for k in range(1, 6):
        x = k * step
        m.shape(layer + 1, 0.05, None, p_rect(th, H),
                f"\\an7\\pos({x:.0f},0)\\1c&HFFFFFF&\\1a&HE4&\\clip(0,0,{W},1)\\t(0,700,\\clip(0,0,{W},{H}))\\fad(0,220)")
    # mờ dần xuống dưới cho chữ nổi
    for k in range(6):
        hh = H * 0.07
        m.shape(layer + 1, 0.0, None, p_rect(W, hh),
                f"\\an7\\pos(0,{H - hh * (k + 1):.0f})\\1c{ass_color(bg)}\\1a&H{0x40 + k * 0x1A:02X}&\\fad(220,220)")


def t_explainer(m: Ctx, p: dict):
    """Cảnh giải thích toàn khung: nền tối + lưới + quầng sáng màu nhấn, chữ xếp tầng hiện từng chữ.
    Kết hợp thêm bignum / data_table / ảnh (pip) cùng thời điểm để thành 1 slide."""
    _backdrop(m, p)
    if p.get("text"):
        stack_text(m, p, m.H * float(p.get("y", 0.08)), 0.25, float(p.get("size") or 140),
                   p.get("text_color") or "#FFFFFF", p.get("color") or LIME, p.get("layout") or "center",
                   float(p.get("value") or 0.09), float(p.get("x", 0.5)))


def t_bignum(m: Ctx, p: dict):
    """Số khổng lồ (vd. -7%, 11.76%, 2.5M) đếm lên, nhãn nhỏ serif nghiêng màu nhấn đè góc (text2)."""
    W, H = m.W, m.H
    cx, cy = W * float(p.get("x", 0.5)), H * float(p.get("y", 0.3))
    size = float(p.get("size") or 440)
    f = m.px(size)
    f = min(f, W * 0.9 / max(1.0, tw2(p.get("text") or "0", 1.0)))      # vừa khung
    col, acc = p.get("text_color") or "#FFFFFF", p.get("color") or LIME
    target = p.get("text") or "0"
    b, dec, pre, suf = _parse_num(target)
    run = min(max(0.0, m.dur - 0.5), float(p.get("value") or 0.9))
    steps = max(1, int(run * 24)) if b and run > 0.05 else 0
    sh = f"\\bord{m.px(4):.1f}\\3c&H000000&\\3a&HA0&\\shad0"
    for k in range(steps + 1):
        u = k / steps if steps else 1.0
        v = b * (1 - (1 - u) ** 3)
        txt = _fmt_num(v, dec, pre, suf, False) if steps else target
        ta = run * u
        tb = run * (k + 1) / steps if k < steps else None
        tags = f"\\an5\\pos({cx:.0f},{cy:.0f})\\fn{m.font}\\b1\\fs{int(f)}\\c{ass_color(col)}{sh}"
        if k == 0:
            tags += "\\alpha&HFF&\\blur12\\fscx86\\fscy86\\t(0,260,\\alpha&H00&\\blur0\\fscx100\\fscy100)"
        if k == steps:
            tags += "\\fad(0,240)"
        m.ev(5, ta, tb, tags, M._esc(txt))
    if p.get("text2"):
        fs = f * 0.2
        lx = cx + tw2(target, f) * 0.12
        ly = cy + f * 0.36
        m.ev(6, run * 0.6, None,
             f"\\an5\\move({lx:.0f},{ly + m.px(20):.0f},{lx:.0f},{ly:.0f},0,300)\\fn{SERIF}\\b1\\i1\\fs{int(fs)}"
             f"\\c{ass_color(acc)}{sh}\\alpha&HFF&\\blur8\\t(0,300,\\alpha&H00&\\blur0)\\fad(0,240)", M._esc(p["text2"]))


def t_data_table(m: Ctx, p: dict):
    """Bảng số liệu vẽ dần: items=['VAT ADS|+11.76%|ghi chú', 'Phí thẻ|+1.5%'], text=tiêu đề cột giá trị,
    text2=tiêu đề cột nhãn (tùy chọn). Giá trị màu nhấn, tự đếm lên nếu là số."""
    W, H = m.W, m.H
    items = [str(x) for x in (p.get("items") or []) if x]
    rows = [[c.strip() for c in it.split("|")] for it in items if it.strip()]
    if not rows:
        return
    size = float(p.get("size") or 96)
    f = m.px(size)
    w = W * float(p.get("w") or 0.84)
    x0 = W * float(p.get("x", 0.5)) - w / 2
    y0 = H * float(p.get("y", 0.42))
    rh = f * 2.1
    hh = f * 1.5
    c1 = w * 0.44
    col, acc = p.get("text_color") or "#FFFFFF", p.get("color") or LIME
    th = max(1.5, m.px(2.2))
    n = len(rows)
    total_h = hh + rh * n
    line = "#FFFFFF"
    # khung: kẻ ngang chạy từ trái sang, kẻ dọc chạy từ trên xuống
    for k in range(n + 2):
        yy = y0 + (0 if k == 0 else hh + rh * (k - 1))
        m.shape(3, 0.04 * k, None, p_rect(w, th),
                f"\\an7\\pos({x0:.0f},{yy:.0f})\\1c{ass_color(line)}\\1a&H70&"
                f"\\clip({x0:.0f},0,{x0 + 1:.0f},{H})\\t(0,420,\\clip({x0:.0f},0,{x0 + w:.0f},{H}))\\fad(0,240)")
    for xx in (x0, x0 + c1, x0 + w):
        m.shape(3, 0.1, None, p_rect(th, total_h),
                f"\\an7\\pos({xx:.0f},{y0:.0f})\\1c{ass_color(line)}\\1a&H70&"
                f"\\clip(0,{y0:.0f},{W},{y0 + 1:.0f})\\t(0,520,\\clip(0,{y0:.0f},{W},{y0 + total_h:.0f}))\\fad(0,240)")
    sh = f"\\bord{m.px(2):.1f}\\3c&H000000&\\3a&HB0&\\shad0"
    reveal = "\\alpha&HFF&\\blur8\\t(0,280,\\alpha&H00&\\blur0)\\fad(0,240)"
    if p.get("text"):
        m.ev(5, 0.35, None, f"\\an5\\pos({x0 + c1 + (w - c1) / 2:.0f},{y0 + hh / 2:.0f})\\fn{m.font}\\b1"
                            f"\\fs{int(f * 0.82)}\\c{ass_color(acc)}{sh}{reveal}", M._esc(p["text"]))
    if p.get("text2"):
        m.ev(5, 0.35, None, f"\\an5\\pos({x0 + c1 / 2:.0f},{y0 + hh / 2:.0f})\\fn{m.font}\\b1"
                            f"\\fs{int(f * 0.82)}\\c{ass_color(col)}{sh}{reveal}", M._esc(p["text2"]))
    stag = float(p.get("value") or 0.45)
    for k, r in enumerate(rows):
        t = 0.55 + k * stag
        cy = y0 + hh + rh * k + rh / 2
        m.ev(5, t, None, f"\\an4\\pos({x0 + m.px(26):.0f},{cy:.0f})\\fn{m.font}\\b1\\fs{int(f * 0.78)}"
                         f"\\c{ass_color(col)}{sh}{reveal}", M._esc(r[0]))
        if len(r) < 2:
            continue
        vx = x0 + c1 + (w - c1) / 2
        vy = cy - (f * 0.18 if len(r) > 2 else 0)
        b, dec, pre, suf = _parse_num(r[1])
        steps = 10 if b else 0
        for s in range(steps + 1):
            u = s / steps if steps else 1.0
            txt = _fmt_num(b * (1 - (1 - u) ** 3), dec, pre, suf, False) if steps else r[1]
            ta = t + 0.12 + 0.45 * u
            tb = t + 0.12 + 0.45 * (s + 1) / steps if s < steps else None
            tags = f"\\an5\\pos({vx:.0f},{vy:.0f})\\fn{m.font}\\b1\\fs{int(f * 1.05)}\\c{ass_color(acc)}{sh}"
            if s == 0:
                tags += "\\alpha&HFF&\\t(0,120,\\alpha&H00&)"
            if s == steps:
                tags += "\\fscx112\\fscy112\\t(0,180,\\fscx100\\fscy100)\\fad(0,240)"
            m.ev(5, ta, tb, tags, M._esc(txt))
        if len(r) > 2 and r[2]:
            m.ev(5, t + 0.5, None, f"\\an5\\pos({vx:.0f},{vy + f * 0.78:.0f})\\fn{m.font}\\b0\\fs{int(f * 0.4)}"
                                   f"\\c{ass_color(acc)}{sh}{reveal}", M._esc(r[2]))


ICONS = ["ban", "doc", "money", "card", "chart", "check", "bell", "cart"]


def t_icon(m: Ctx, p: dict):
    """Icon nét mảnh bật ra cạnh người nói: ban (vòng cấm), doc (giấy tờ, text=nhãn vd. VAT), money, card,
    chart (cột tăng), check, bell, cart. color mặc định trắng (ban: đỏ)."""
    W, H = m.W, m.H
    kind = p.get("icon") if p.get("icon") in ICONS else "doc"
    cx, cy = W * float(p.get("x", 0.8)), H * float(p.get("y", 0.45))
    s = m.px(float(p.get("size") or 170))
    col = p.get("color") or ("#FF3B3B" if kind == "ban" else "#FFFFFF")
    th = s * 0.065
    C = ass_color(col)
    anim = f"\\frz-14\\t(0,320,\\frz0){_popin(200, 116)}\\fad(0,240)"
    stroke = f"\\1a&HFF&\\bord{th:.1f}\\3c{C}\\3a&H00&"
    fill = f"\\1c{C}"
    lay = 6

    def shp(a, path, tags):
        m.ev(lay, a, None, "\\bord0\\shad0\\p1" + tags, path + "{\\p0}")

    def label(txt, x, y, fs, color=col, bold=True):
        m.ev(lay + 1, 0.05, None, f"\\an5\\pos({x:.0f},{y:.0f})\\fn{m.font}\\b{1 if bold else 0}\\fs{int(fs)}"
                                  f"\\c{ass_color(color)}\\bord0\\shad0{anim}", M._esc(txt))
    if kind == "ban":
        shp(0, p_circle(s * 0.5), f"\\an5\\pos({cx:.0f},{cy:.0f}){stroke}\\bord{th * 1.4:.1f}{anim}")
        r = s * 0.5 * 0.70
        shp(0, p_line(-r, -r, r, r, th * 1.4), f"\\an7\\pos({cx:.0f},{cy:.0f}){fill}{anim}")
        if p.get("text"):
            label(p["text"], cx, cy + s * 0.78, s * 0.24)
    elif kind == "doc":
        w, h = s * 0.76, s
        shp(0, p_rrect(w, h, s * 0.08), f"\\an5\\pos({cx:.0f},{cy:.0f}){stroke}{anim}")
        for k in range(3):
            yy = cy - h * 0.28 + k * h * 0.14
            shp(0, p_rect(w * (0.56 if k < 2 else 0.36), th), f"\\an4\\pos({cx - w * 0.3:.0f},{yy:.0f}){fill}{anim}")
        label(p.get("text") or "VAT", cx, cy + h * 0.2, s * 0.24)
    elif kind == "money":
        w, h = s * 1.3, s * 0.72
        shp(0, p_rrect(w, h, s * 0.08), f"\\an5\\pos({cx:.0f},{cy:.0f}){stroke}{anim}")
        shp(0, p_circle(h * 0.26), f"\\an5\\pos({cx:.0f},{cy:.0f}){stroke}{anim}")
        label(p.get("text") or "$", cx, cy, h * 0.36)
        shp(0, p_rrect(w, h, s * 0.08), f"\\an5\\pos({cx + s * 0.16:.0f},{cy - s * 0.16:.0f}){stroke}\\3a&H90&{anim}")
    elif kind == "card":
        w, h = s * 1.3, s * 0.84
        shp(0, p_rrect(w, h, s * 0.1), f"\\an5\\pos({cx:.0f},{cy:.0f}){stroke}{anim}")
        shp(0, p_rect(w, h * 0.16), f"\\an5\\pos({cx:.0f},{cy - h * 0.18:.0f}){fill}{anim}")
        shp(0, p_rrect(s * 0.24, s * 0.17, s * 0.03), f"\\an5\\pos({cx - w * 0.28:.0f},{cy + h * 0.16:.0f}){stroke}{anim}")
        if p.get("text"):
            label(p["text"], cx + w * 0.12, cy + h * 0.17, s * 0.18)
    elif kind == "chart":
        bw = s * 0.22
        for k, hh in enumerate((0.38, 0.62, 0.95)):
            x = cx - s * 0.36 + k * s * 0.34
            shp(0.08 * k, p_rect(bw, s * hh), f"\\an2\\pos({x:.0f},{cy + s * 0.5:.0f}){fill}\\fscy0\\t(0,{300 + 80 * k},\\fscy100)\\fad(0,240)")
        shp(0, p_rect(s * 1.1, th), f"\\an5\\pos({cx:.0f},{cy + s * 0.5:.0f}){fill}\\fad(120,240)")
    elif kind == "check":
        shp(0, p_circle(s * 0.5), f"\\an5\\pos({cx:.0f},{cy:.0f}){stroke}{anim}")
        shp(0, p_check(s), f"\\an5\\pos({cx:.0f},{cy:.0f}){fill}{anim}")
    elif kind == "bell":
        shp(0, f"m {-s * 0.34:.0f} {s * 0.28:.0f} b {-s * 0.3:.0f} {-s * 0.42:.0f} {s * 0.3:.0f} {-s * 0.42:.0f} "
               f"{s * 0.34:.0f} {s * 0.28:.0f} l {s * 0.46:.0f} {s * 0.4:.0f} l {-s * 0.46:.0f} {s * 0.4:.0f}",
            f"\\an7\\pos({cx:.0f},{cy:.0f}){stroke}\\t(320,420,\\frz12)\\t(420,520,\\frz-10)\\t(520,620,\\frz0){_popin(200, 116)}\\fad(0,240)")
        shp(0, p_circle(s * 0.08), f"\\an5\\pos({cx:.0f},{cy + s * 0.52:.0f}){fill}{anim}")
    elif kind == "cart":
        pts = [(-0.5, -0.36), (-0.34, -0.36), (-0.2, 0.2), (0.38, 0.2), (0.48, -0.22), (-0.26, -0.22)]
        for (x1, y1), (x2, y2) in zip(pts, pts[1:]):
            shp(0, p_line(x1 * s, y1 * s, x2 * s, y2 * s, th * 1.2), f"\\an7\\pos({cx:.0f},{cy:.0f}){fill}{anim}")
        for xx in (-0.12, 0.3):
            shp(0, p_circle(s * 0.07), f"\\an5\\pos({cx + xx * s:.0f},{cy + s * 0.34:.0f}){fill}{anim}")


NEW = {
    "editorial": (t_editorial, 3.0, "Tiêu đề kiểu tạp chí: chữ đậm xếp tầng hiện từng chữ từ mờ. text='Ngưng thu | _thuế nhà thầu_ | "
                                   "qua thẻ' (| tách tầng, _chú thích nhỏ nghiêng_, *cụm nhấn serif màu*); layout=stagger|center|left."),
    "explainer": (t_explainer, 4.0, "Cảnh giải thích toàn khung nền tối + lưới + quầng sáng màu nhấn (mặc định xanh chanh), chữ xếp tầng "
                                    "như editorial ở trên cùng. Đặt cùng lúc với bignum/data_table để thành 1 slide."),
    "bignum": (t_bignum, 2.5, "Số khổng lồ đếm lên (text='-7%', '11.76%', '2.5M'), text2=nhãn nhỏ serif nghiêng màu nhấn đè góc."),
    "data_table": (t_data_table, 4.0, "Bảng số liệu vẽ dần: items=['VAT ADS|+11.76%|ghi chú','Phí thẻ|+1.5%'], text=tiêu đề cột giá trị, "
                                      "text2=tiêu đề cột nhãn; giá trị màu nhấn tự đếm lên."),
    "icon": (t_icon, 2.0, "Icon nét mảnh bật ra cạnh người nói: icon=ban|doc|money|card|chart|check|bell|cart; text=nhãn (doc: 'VAT')."),
}
M.TEMPLATES.update(NEW)
