"""Engine CHỮ 3D PREMIUM v2 (Pillow + numpy; không cần Internet / GPU / API).

Ảnh RGBA chỉ là KẾT QUẢ RENDER (cache). Dữ liệu gốc của đối tượng chữ là `params` (nội dung, font, cỡ, mã mẫu,
mọi thông số chất liệu) — đổi gì thì vẽ lại từ params.

Chất liệu (mat):
  metal   kim loại phản chiếu môi trường (dải trời / chân trời / mặt đất bẻ cong theo cạnh vát)
  chrome  như metal nhưng tương phản gương, chân trời sắc
  gloss   nhựa / sơn bóng: gradient màu + lớp phủ bóng
  glass   kính trong: thân gần trong suốt, viền Fresnel sáng, vệt phản chiếu
  crystal pha lê: các mặt cắt Voronoi, mỗi mặt nghiêng khác nhau, hơi trong suốt, cạnh mặt cắt sáng
  diamond kim cương: mặt cắt nhỏ, tán sắc cầu vồng nhẹ, lấp lánh
  carbon  sợi carbon dệt + lớp phủ bóng
  brushed kim loại xước (phản chiếu kéo vệt ngang)
  holo    hologram ánh cầu vồng đổi theo góc mặt
  tube    neon ống: lõi trắng + ống màu + quầng sáng nhiều lớp
  wave    nhiều lớp chữ xếp chồng lượn sóng
  flat    tối giản: mặt phẳng nhẹ + bóng mềm
"""
from __future__ import annotations

import colorsys
import copy
import functools
import hashlib
import json
import math
from pathlib import Path

import numpy as np
from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont

VERSION = 2
FONT_DIR = Path(__file__).resolve().parent / "fonts_bundled"
FONT_DEFAULT = FONT_DIR / "Montserrat[wght].ttf"          # SIL OFL 1.1 — được phép đóng gói cùng phần mềm

DEFAULTS: dict = {
    "text": "200K", "font": None, "weight": 900, "size": 320, "italic": 0.16,
    "letter_spacing": 0.0, "line_spacing": 1.0, "align": "center",
    "mat": "metal",
    "face": ["#FFFFFF", "#B8C2CC", "#5F6A75"], "face_angle": 90.0,
    "env": None,                                    # dải môi trường cho metal/chrome (None = tự tạo từ face)
    "side": ["#59626C", "#20252B"], "side_alpha": 1.0, "depth": 0.08, "extrude_angle": 75.0,
    "bevel": 0.045, "bevel_strength": 1.0,
    "gloss": 0.7, "reflect": 0.6, "rough": 0.2,
    "light": 1.0, "light_angle": 120.0, "light_color": "#FFFFFF",
    "opacity": 1.0, "mat_alpha": 1.0,
    "outline": {"on": True, "color": None, "width": 0.012, "alpha": 0.9},    # color None = màu tối nhất của khối
    "rim": {"amount": 0.0, "color": "#FFFFFF", "width": 0.018},             # đường sáng mảnh sát mép trong mặt chữ
    "shadow": {"on": True, "color": "#000000", "alpha": 0.38, "dist": 0.05, "angle": 75.0, "blur": 0.07},
    "glow": {"amount": 0.0, "color": "#FFFFFF", "radius": 0.10},
    "tube": {"width": 0.05, "fill": "#000000", "fill_alpha": 0.0},
    "sparkle": 0.0, "sweep": 0.0, "sweep_pos": 0.35, "swoosh": 0.0, "swoosh_color": "#FFD36B",
    "seed": 7,
}


# ------------------------------------------------------------------ tiện ích chung
def merge(base: dict, over: dict | None) -> dict:
    out = copy.deepcopy(base)
    for k, v in (over or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k].update(copy.deepcopy(v))
        else:
            out[k] = copy.deepcopy(v)
    return out


def _hex(c: str) -> tuple[int, int, int]:
    c = c.lstrip("#")
    return int(c[0:2], 16), int(c[2:4], 16), int(c[4:6], 16)


def _rgb(c) -> np.ndarray:
    return np.array(_hex(c), np.float32)


def _mix(a: str, b: str, k: float) -> str:
    x, y = _rgb(a), _rgb(b)
    v = np.clip(x * (1 - k) + y * k, 0, 255).astype(int)
    return "#%02X%02X%02X" % tuple(v)


def _odd(v: float) -> int:
    n = max(1, int(round(v)))
    return n if n % 2 else n + 1


def _morph(m: Image.Image, k: float, flt) -> Image.Image:
    """Co / giãn theo nhiều bước nhân nhỏ (≤ 7): bộ lọc hạng của Pillow lệch khi nhân lớn."""
    r = (_odd(k) - 1) // 2
    while r > 0:
        step = min(r, 3)
        m = m.filter(flt(step * 2 + 1))
        r -= step
    return m


def _erode(m: Image.Image, k: float) -> Image.Image:
    return _morph(m, k, ImageFilter.MinFilter)


def _dilate(m: Image.Image, k: float) -> Image.Image:
    return _morph(m, k, ImageFilter.MaxFilter)


def _blur(m: Image.Image, r: float) -> Image.Image:
    return m.filter(ImageFilter.GaussianBlur(max(0.1, float(r))))


def _shift(m: Image.Image, dx: float, dy: float) -> Image.Image:
    return ImageChops.offset(m, int(round(dx)), int(round(dy)))


def _arr(m: Image.Image) -> np.ndarray:
    return np.asarray(m, np.float32) / 255.0


def _interp(t: np.ndarray, stops: list[str]) -> np.ndarray:
    cols = np.array([_hex(c) for c in stops], np.float32)
    pos = np.linspace(0, 1, len(cols))
    t = np.clip(t, 0, 1)
    return np.stack([np.interp(t, pos, cols[:, k]) for k in range(3)], axis=-1)


def _layer(W: int, H: int, color, alpha: Image.Image) -> Image.Image:
    im = Image.new("RGBA", (W, H), tuple(int(v) for v in (_hex(color) if isinstance(color, str) else color)) + (0,))
    im.putalpha(alpha)
    return im


def _scale_alpha(m: Image.Image, k: float) -> Image.Image:
    k = float(k)
    return m.point(lambda v: max(0, min(255, int(v * k))))


def metal_env(light: str, mid: str, dark: str) -> list[str]:
    """Dải môi trường 8 nấc (trời -> chân trời sáng -> chân trời tối sắc -> mặt đất) từ 3 màu chủ đạo."""
    return [_mix(light, "#FFFFFF", 0.55), light, mid, _mix(light, "#FFFFFF", 0.75),
            _mix(dark, "#000000", 0.55), dark, mid, _mix(light, mid, 0.4)]


# ------------------------------------------------------------------ font
def _has_glyphs(path: str, text: str) -> bool:
    try:
        f = ImageFont.truetype(path, 48)
    except Exception:
        return False
    miss = f.getmask("\uffff")
    sig_m = (miss.size, bytes(miss))
    for ch in set(text) - set(" \n\t"):
        m = f.getmask(ch)
        if (m.size, bytes(m)) == sig_m:
            return False
    return True


def font_path(font: str | None, text: str = "") -> str:
    """Font của chữ 3D: mặc định Montserrat đóng gói kèm (giống nhau trên mọi máy). Font khác thiếu dấu -> về Montserrat."""
    if font:
        p = Path(font)
        if not p.exists() and not p.is_absolute():
            for d in (FONT_DIR, Path(r"C:\Windows\Fonts")):
                if (d / font).exists():
                    p = d / font
                    break
        if p.exists() and _has_glyphs(str(p), text):
            return str(p)
    if FONT_DEFAULT.exists():
        return str(FONT_DEFAULT)
    for c in (r"C:\Windows\Fonts\ariblk.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"):
        if Path(c).exists():
            return c
    raise RuntimeError("Không tìm thấy font để vẽ chữ 3D (thiếu klacut/fonts_bundled/Montserrat[wght].ttf)")


@functools.lru_cache(maxsize=48)
def _font(path: str, size: int, weight: int, index: int = 0) -> ImageFont.FreeTypeFont:
    f = ImageFont.truetype(path, size, index=index)
    try:
        f.set_variation_by_axes([max(100, min(900, int(weight)))])
    except Exception:
        pass                                            # font không biến thiên: dùng nguyên bản
    return f


# ------------------------------------------------------------------ mặt nạ chữ
def _text_mask(p: dict, size: int) -> tuple[Image.Image, tuple[int, int, int, int], int]:
    f = _font(font_path(p.get("font"), p["text"]), size, int(p.get("weight", 900)), int(p.get("font_index", 0)))
    lines = str(p["text"]).split("\n") or [""]
    sp = float(p.get("letter_spacing", 0)) * size
    asc, desc = f.getmetrics()
    lh = (asc + desc) * float(p.get("line_spacing", 1.0))
    widths = [sum(f.getlength(c) for c in ln) + sp * max(0, len(ln) - 1) if sp else f.getlength(ln) for ln in lines]
    pad = int(size * 1.05)                               # đủ chỗ cho dấu tiếng Việt, khối đùn, quầng sáng, bóng
    W = int(max(widths or [1]) + pad * 2)
    H = int(lh * len(lines) + pad * 2)
    m = Image.new("L", (W, H), 0)
    d = ImageDraw.Draw(m)
    al = p.get("align", "center")
    for i, ln in enumerate(lines):
        x0 = pad + ((max(widths) - widths[i]) / 2 if al == "center" else (max(widths) - widths[i] if al == "right" else 0))
        yb = pad + i * lh + asc
        if not sp:
            d.text((x0, yb), ln, font=f, fill=255, anchor="ls")
        else:
            x = x0
            for ch in ln:
                d.text((x, yb), ch, font=f, fill=255, anchor="ls")
                x += f.getlength(ch) + sp
    sl = float(p.get("italic") or 0)
    if sl is True:
        sl = 0.16
    if sl:
        m = m.transform(m.size, Image.AFFINE, (1, sl, -sl * H * 0.5, 0, 1, 0), Image.BICUBIC)
    bb = m.point(lambda v: 255 if v > 20 else 0).getbbox() or (0, 0, W, H)
    return m, bb, pad


# ------------------------------------------------------------------ hình học bề mặt (vát cạnh) + chiếu sáng
def _surface(mask_crop: np.ndarray, p: dict, size: int) -> dict:
    """Pháp tuyến từ bản đồ độ cao có mặt phẳng trên + cạnh vát (không phải vòm tròn) -> cạnh sắc."""
    br = max(1.5, float(p["bevel"]) * size)
    m = Image.fromarray((mask_crop * 255).astype(np.uint8), "L")
    b = _arr(_blur(m, br * 0.55))
    h = np.clip(b * 2.0 - 0.35, 0, 1)                       # 0 ngoài, dốc ở mép, phẳng bên trong
    h = h * h * (3 - 2 * h)
    gy, gx = np.gradient(h)
    k = 1.6 * br * float(p.get("bevel_strength", 1.0))
    nx, ny = -gx * k, -gy * k
    nz = np.ones_like(h)
    ln = np.sqrt(nx * nx + ny * ny + nz * nz)
    return {"nx": nx / ln, "ny": ny / ln, "nz": nz / ln, "h": h}


def _light_vec(p: dict) -> np.ndarray:
    a = math.radians(float(p["light_angle"]))
    el = math.radians(50)
    return np.array([math.cos(a) * math.cos(el), -math.sin(a) * math.cos(el), math.sin(el)], np.float32)


def _lambert_spec(S: dict, p: dict, shin_hi: float = 140.0) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    L = _light_vec(p)
    lam = np.clip(S["nx"] * L[0] + S["ny"] * L[1] + S["nz"] * L[2], 0, 1)
    Hh = L + np.array([0, 0, 1.0], np.float32)
    Hh /= np.linalg.norm(Hh)
    ndh = np.clip(S["nx"] * Hh[0] + S["ny"] * Hh[1] + S["nz"] * Hh[2], 0, 1)
    r = float(p["rough"])
    sharp = ndh ** (shin_hi * (1 - 0.8 * r) + 8)
    soft = ndh ** 18
    return lam, sharp, soft


# ------------------------------------------------------------------ chất liệu mặt chữ (tính trong vùng chữ cắt sát)
def _env_lookup(S: dict, yy: np.ndarray, xx: np.ndarray, env: list[str], bend: float, wobble: float = 0.04) -> np.ndarray:
    ry = 2 * S["nz"] * S["ny"]
    rx = 2 * S["nz"] * S["nx"]
    t = yy + ry * bend + wobble * np.sin(xx * 2 * math.pi * 1.3 + rx * 2.0)
    return _interp(t, env)


def _voronoi(Wc: int, Hc: int, n: int, seed: int) -> tuple:
    rng = np.random.default_rng(seed)
    px, py = rng.random(n) * Wc, rng.random(n) * Hc
    yy, xx = np.mgrid[0:Hc, 0:Wc].astype(np.float32)
    d1 = np.full((Hc, Wc), 1e12, np.float32)
    d2 = np.full((Hc, Wc), 1e12, np.float32)
    idx = np.zeros((Hc, Wc), np.int32)
    for i in range(n):
        d = (xx - px[i]) ** 2 + (yy - py[i]) ** 2
        closer = d < d1
        d2 = np.where(closer, d1, np.minimum(d2, d))
        d1 = np.where(closer, d, d1)
        idx = np.where(closer, i, idx)
    tilt = rng.uniform(-1, 1, (n, 2)).astype(np.float32)
    return idx, np.sqrt(d1), np.sqrt(d2), tilt, rng.random(n).astype(np.float32), px.astype(np.float32), py.astype(np.float32)


def _face_rgba(p: dict, mcrop: np.ndarray, size: int, seed: int) -> tuple[np.ndarray, np.ndarray]:
    """Trả (rgb float HxWx3, alpha 0..1) của mặt chữ trong vùng cắt."""
    Hc, Wc = mcrop.shape
    mat = p["mat"]
    yy, xx = np.mgrid[0:Hc, 0:Wc].astype(np.float32)
    ys = yy / max(1, Hc - 1)
    xs = xx / max(1, Wc - 1)
    S = _surface(mcrop, p, size)
    lam, sharp, soft = _lambert_spec(S, p)
    lc = _rgb(p["light_color"]) / 255.0
    li = float(p["light"])
    gl = float(p["gloss"])
    rf = float(p["reflect"])
    alpha = mcrop * float(p["mat_alpha"])
    env = p.get("env") or metal_env(*(p["face"] + p["face"][-1:] * 3)[:3])

    if mat in ("crystal", "diamond"):
        dia = mat == "diamond"
        cell = size * (0.075 if dia else 0.20)
        n = int(np.clip(Wc * Hc / cell ** 2, 12, 320))
        idx, d1, d2, tilt, rnd, px, py = _voronoi(Wc, Hc, n, seed)
        k = 0.85 if dia else 0.42
        fx, fy = tilt[idx, 0] * k, tilt[idx, 1] * k
        nx, ny, nz = S["nx"] + fx * S["nz"], S["ny"] + fy * S["nz"], S["nz"]
        ln = np.sqrt(nx * nx + ny * ny + nz * nz)
        S = {"nx": nx / ln, "ny": ny / ln, "nz": nz / ln, "h": S["h"]}
        lam, sharp, soft = _lambert_spec(S, p, 70 if dia else 110)
        base = _env_lookup(S, ys, xs, env, 1.1 if dia else 0.7, 0.05)
        # mỗi mặt cắt có dải sáng tối chạy chéo (không phải ô màu phẳng)
        ang = rnd[idx] * 2 * math.pi
        grad = ((xx - px[idx]) * np.cos(ang) + (yy - py[idx]) * np.sin(ang)) / max(1.0, cell * 0.6)
        tone = np.clip(1.0 + (0.38 if dia else 0.22) * grad, 0.45, 1.6)
        edge = np.clip(1 - (d2 - d1) / max(1.0, size * (0.006 if dia else 0.008)), 0, 1)
        rgb = base * tone[..., None] * (0.62 + 0.5 * lam[..., None])
        if dia:
            disp = np.stack([np.array(colorsys.hsv_to_rgb(h, 0.45, 1.0)) for h in np.linspace(0, 1, 64)])
            tint = disp[(rnd[idx] * 63).astype(int)] * 255
            rgb = rgb * 0.7 + tint * 0.3 * np.clip(tone - 0.6, 0, 1)[..., None]
        rgb = rgb + edge[..., None] * (150 if dia else 110) * (0.5 + 0.5 * lam[..., None])
        rgb = rgb + sharp[..., None] * lc * 255 * gl * li + soft[..., None] * lc * 45 * gl
        a_face = float(p["mat_alpha"])
        bright = np.clip((tone - 1.0) * 1.4, 0, 1)
        alpha = mcrop * np.clip(a_face + (1 - a_face) * (0.7 * edge + 0.9 * sharp + 0.6 * bright
                                                          + 1.6 * (1 - S["nz"])), 0, 1)
    elif mat in ("metal", "chrome", "brushed"):
        bend = 1.25 if mat == "chrome" else 0.85
        base = _env_lookup(S, ys, xs, env, bend, 0.03 if mat == "chrome" else 0.05)
        if mat == "brushed":
            rng = np.random.default_rng(seed)
            n = rng.random((Hc, max(2, Wc // 40))).astype(np.float32)
            n = np.asarray(Image.fromarray((n * 255).astype(np.uint8)).resize((Wc, Hc), Image.BICUBIC), np.float32) / 255
                                                                                    # vệt dài theo chiều ngang
            fine = rng.random((Hc, Wc)).astype(np.float32)
            base = base * (0.86 + 0.22 * n[..., None]) * (0.97 + 0.06 * fine[..., None])
        mix_l = 0.25 if mat == "chrome" else 0.45
        rgb = base * ((1 - mix_l) + mix_l * 1.25 * lam[..., None] * li)
        rgb = rgb + sharp[..., None] * lc * 255 * gl * li + soft[..., None] * lc * 40 * gl * rf
    elif mat in ("gloss", "carbon", "wave", "flat"):
        a = math.radians(float(p["face_angle"]))
        t = (xs - 0.5) * math.cos(a) + (ys - 0.5) * math.sin(a)
        t = t / (abs(math.cos(a)) * 0.5 + abs(math.sin(a)) * 0.5 + 1e-3) * 0.5 + 0.5
        base = _interp(t, p["face"])
        if mat == "carbon":
            s = max(4.0, size * 0.032)
            u, v = (xx + yy) / s, (xx - yy) / s
            w = ((np.floor(u) + np.floor(v)) % 2).astype(np.float32)
            weave = 0.55 + 0.45 * (w * np.abs(np.sin(u * math.pi)) + (1 - w) * np.abs(np.sin(v * math.pi)))
            base = base * weave[..., None]
        amb = 0.62 if mat == "flat" else 0.48
        rgb = base * (amb + (1 - amb) * 1.3 * lam[..., None] * li)
        # lớp phủ bóng: phản chiếu trời mờ phía trên + điểm sáng
        coat = np.clip(1 - (ys + 2 * S["nz"] * S["ny"] * 0.6) * 1.9, 0, 1) ** 2 * 0.28 * rf
        rgb = rgb * (1 - coat[..., None]) + 255 * coat[..., None]
        rgb = rgb + sharp[..., None] * lc * 255 * gl * li + soft[..., None] * lc * 30 * gl
    elif mat == "glass":
        base = _interp(ys, p["face"])
        fres = np.clip((1 - S["nz"]) * 4.0, 0, 1)
        streak = np.exp(-(((xs * 0.55 + ys) - 0.42) / 0.06) ** 2) * 0.9 * rf
        rgb = base * (0.7 + 0.4 * lam[..., None]) + 255 * (0.6 * fres + streak)[..., None]
        rgb = rgb + sharp[..., None] * lc * 255 * gl * li
        a0 = float(p["mat_alpha"])
        alpha = mcrop * np.clip(a0 + 0.75 * fres + 0.6 * streak + 0.9 * sharp, 0, 1)
    elif mat == "holo":
        ry, rx = 2 * S["nz"] * S["ny"], 2 * S["nz"] * S["nx"]
        hue = (xs * 0.9 + ys * 0.6 + rx * 0.5 + ry * 0.7) % 1.0
        r = 0.5 + 0.5 * np.cos(2 * math.pi * (hue + 0.00))
        g = 0.5 + 0.5 * np.cos(2 * math.pi * (hue + 0.33))
        b = 0.5 + 0.5 * np.cos(2 * math.pi * (hue + 0.67))
        irid = np.stack([r, g, b], -1) * 255 * 0.75 + 255 * 0.25                 # pastel
        base = _interp(ys, p["face"])
        rgb = (irid * 0.75 + base * 0.25) * (0.62 + 0.5 * lam[..., None])
        rgb = rgb + sharp[..., None] * lc * 255 * gl + soft[..., None] * 40
    else:
        rgb = _interp(ys, p["face"])
    # vệt sáng quét qua bề mặt
    if float(p.get("sweep", 0)) > 0:
        cx = -0.2 + 1.4 * float(p.get("sweep_pos", 0.35))
        d = ((xs - cx) * Wc + (ys - 0.5) * Hc * 0.6) / (size * 0.16)
        rgb = rgb + (np.exp(-d * d) * float(p["sweep"]) * 210)[..., None]
    return np.clip(rgb, 0, 255), np.clip(alpha, 0, 1)


# ------------------------------------------------------------------ neon ống
def _tube_layers(p: dict, mask: Image.Image, size: int) -> Image.Image:
    W, H = mask.size
    t = p["tube"]
    w = max(2.0, min(float(t.get("width", 0.05)), 0.05) * size)        # dày hơn ~1/4 nét chữ sẽ thành nét đôi
    inner = _erode(mask, w * 2)
    ring = ImageChops.subtract(mask, inner)
    ring = _blur(ring, w * 0.18)
    core = _blur(_erode(ring, max(3, w * 0.4)), max(0.6, w * 0.14))
    col = p["face"][len(p["face"]) // 2]
    out = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    if float(t.get("fill_alpha", 0)) > 0:
        out = Image.alpha_composite(out, _layer(W, H, t.get("fill", "#000000"), _scale_alpha(inner, t["fill_alpha"])))
    out = Image.alpha_composite(out, _layer(W, H, col, ring))
    hot = _mix(col, "#FFFFFF", 0.55)
    out = Image.alpha_composite(out, _layer(W, H, hot, _scale_alpha(_blur(ring, w * 0.08), 0.9)))
    out = Image.alpha_composite(out, _layer(W, H, "#FFFFFF", _scale_alpha(core, 2.2)))
    return out


# ------------------------------------------------------------------ lấp lánh / vệt sáng cong
def _sparkle_layer(p: dict, mask: Image.Image, size: int, seed: int) -> Image.Image | None:
    n = int(round(float(p.get("sparkle", 0)) * 10))
    if n <= 0:
        return None
    W, H = mask.size
    m = np.asarray(mask)
    ys, xs = np.nonzero(m > 230)
    if len(xs) == 0:
        return None
    rng = np.random.default_rng(seed + 99)
    lay = Image.new("L", (W, H), 0)
    d = ImageDraw.Draw(lay)
    for _ in range(n):
        i = int(rng.integers(0, len(xs)))
        x, y = int(xs[i]), int(ys[i])
        r = size * float(rng.uniform(0.04, 0.10))
        lw = max(1, int(size * 0.007))
        d.line([(x - r, y), (x + r, y)], fill=255, width=lw)
        d.line([(x, y - r * 0.9), (x, y + r * 0.9)], fill=255, width=lw)
        d.line([(x - r * 0.3, y - r * 0.3), (x + r * 0.3, y + r * 0.3)], fill=200, width=lw)
        d.line([(x - r * 0.3, y + r * 0.3), (x + r * 0.3, y - r * 0.3)], fill=200, width=lw)
        d.ellipse([x - lw * 1.5, y - lw * 1.5, x + lw * 1.5, y + lw * 1.5], fill=255)
    glow = _scale_alpha(_blur(lay, size * 0.012), 1.6)
    out = _layer(W, H, "#FFFFFF", ImageChops.lighter(lay, glow))
    return out


def _swoosh_layer(p: dict, W: int, H: int, bb, size: int) -> Image.Image | None:
    a = float(p.get("swoosh", 0))
    if a <= 0:
        return None
    m = Image.new("L", (W, H), 0)
    d = ImageDraw.Draw(m)
    x0, y0, x1, y1 = bb
    cx, cy = (x0 + x1) / 2, y1 - (y1 - y0) * 0.05
    rx, ry = (x1 - x0) * 0.62, (y1 - y0) * 0.30
    d.arc([cx - rx, cy - ry, cx + rx, cy + ry], 200, 345, fill=255, width=max(2, int(size * 0.02)))
    sharp = _blur(m, size * 0.004)
    glow = _blur(m, size * 0.035)
    lay = _layer(W, H, p.get("swoosh_color", "#FFD36B"), _scale_alpha(glow, 1.8 * a))
    return Image.alpha_composite(lay, _layer(W, H, "#FFF8E0", _scale_alpha(sharp, a)))


# ------------------------------------------------------------------ vẽ chữ hoàn chỉnh
def render(params: dict, out: str | Path | None = None, size: int | None = None) -> Image.Image:
    """Vẽ chữ 3D từ `params` (thiếu khóa lấy từ DEFAULTS). Trả ảnh RGBA nền trong suốt cắt sát."""
    p = merge(DEFAULTS, params)
    sz = max(8, int(size or p["size"]))
    seed = int(p.get("seed", 7))
    mask, bb, pad = _text_mask(p, sz)
    W, H = mask.size
    mat = p["mat"]
    ea = math.radians(float(p["extrude_angle"]))
    vx, vy = math.cos(ea), math.sin(ea)
    dep = 0 if mat == "tube" else max(0, int(round(float(p["depth"]) * sz)))
    side_cols = p["side"] or ["#333333"]
    # ---- khối đùn (vẽ từ sau ra trước)
    side = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    union = mask
    if dep > 0:
        sa = float(p.get("side_alpha", 1.0))
        L = _light_vec(p)
        facing = 0.75 + 0.35 * max(-1.0, min(1.0, -(vx * L[0] + vy * L[1])))       # mặt khối hướng về đèn sáng hơn
        n_wave = len(side_cols) if mat == "wave" else 0
        for i in range(dep, 0, -1):
            k = i / dep
            if mat == "wave":
                band = min(n_wave - 1, int(k * n_wave))
                col = _rgb(side_cols[band])
                if abs(k * n_wave - round(k * n_wave)) < 0.5 / max(1, dep / n_wave):
                    col = col * 0.45                                              # khe tối giữa các lớp
                dx = math.sin(k * math.pi * 2.0) * sz * 0.025
            else:
                col = _rgb(side_cols[0]) * (1 - k) + _rgb(side_cols[-1]) * k
                col = col * facing * (1.0 + 0.25 * (1 - k) ** 6)                  # mép trước sáng hơn -> cạnh sắc
                dx = 0.0
            mi = _shift(mask, vx * i + dx, vy * i)
            side.paste(_layer(W, H, tuple(int(c) for c in np.clip(col, 0, 255)), _scale_alpha(mi, sa)), (0, 0),
                       _scale_alpha(mi, sa))
            union = ImageChops.lighter(union, mi)
    # ---- mặt chữ
    if mat == "tube":
        face = _tube_layers(p, mask, sz)
    else:
        mg = int(max(4, float(p["bevel"]) * sz * 2))
        cx0, cy0 = max(0, bb[0] - mg), max(0, bb[1] - mg)
        cx1, cy1 = min(W, bb[2] + mg), min(H, bb[3] + mg)
        mcrop = _arr(mask.crop((cx0, cy0, cx1, cy1)))
        rgb, a = _face_rgba(p, mcrop, sz, seed)
        face_c = Image.fromarray(np.dstack([rgb, a * 255]).astype(np.uint8), "RGBA")
        face = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        face.paste(face_c, (cx0, cy0))
    # ---- đường sáng mép trong
    rim = p["rim"]
    rim_l = None
    if float(rim.get("amount", 0)) > 0 and mat != "tube":
        rw = max(1.5, float(rim.get("width", 0.018)) * sz)
        ring = ImageChops.subtract(mask, _erode(mask, rw * 2))
        rim_l = _layer(W, H, rim["color"], _scale_alpha(_blur(ring, rw * 0.35), float(rim["amount"])))
    # ---- viền ngoài mảnh
    ol = p["outline"]
    ow = float(ol.get("width", 0)) * sz if ol.get("on") else 0
    outline_m = _dilate(union, ow * 2 + 1) if ow >= 1 else None
    # ---- ghép lớp: bóng -> quầng -> viền -> khối -> mặt -> mép sáng -> lấp lánh -> vệt cong
    img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    sil = outline_m if outline_m is not None else union
    sh = p["shadow"]
    if sh.get("on") and float(sh.get("alpha", 0)) > 0:
        a = math.radians(float(sh["angle"]))
        dist = float(sh["dist"]) * sz
        sm = _blur(_shift(sil, math.cos(a) * dist, math.sin(a) * dist), float(sh["blur"]) * sz)
        img = Image.alpha_composite(img, _layer(W, H, sh["color"], _scale_alpha(sm, float(sh["alpha"]))))
    g = p["glow"]
    ga = float(g.get("amount", 0))
    if ga > 0:
        src = ImageChops.lighter(sil, mask)
        for rad, k in ((1.0, 0.9), (0.45, 0.8), (0.18, 0.7 if mat == "tube" else 0.0)):
            if k <= 0:
                continue
            gm = _blur(src, float(g["radius"]) * sz * rad)
            img = Image.alpha_composite(img, _layer(W, H, g["color"], _scale_alpha(gm, k * ga * 1.4)))
    if outline_m is not None and mat != "tube":
        oc = ol.get("color") or _mix(side_cols[-1], "#000000", 0.35)
        img = Image.alpha_composite(img, _layer(W, H, oc, _scale_alpha(outline_m, float(ol.get("alpha", 0.9)))))
    img = Image.alpha_composite(img, side)
    img = Image.alpha_composite(img, face)
    if rim_l is not None:
        img = Image.alpha_composite(img, rim_l)
    for extra in (_sparkle_layer(p, mask, sz, seed), _swoosh_layer(p, W, H, bb, sz)):
        if extra is not None:
            img = Image.alpha_composite(img, extra)
    if float(p["opacity"]) < 1:
        img.putalpha(_scale_alpha(img.getchannel("A"), float(p["opacity"])))
    box = img.getchannel("A").point(lambda v: 255 if v > 2 else 0).getbbox()
    if box:
        m2 = 2
        img = img.crop((max(0, box[0] - m2), max(0, box[1] - m2), min(W, box[2] + m2), min(H, box[3] + m2)))
    if out:
        Path(out).parent.mkdir(parents=True, exist_ok=True)
        img.save(out)
    return img


# ------------------------------------------------------------------ cache
def params_key(params: dict) -> str:
    p = merge(DEFAULTS, params)
    return hashlib.md5((json.dumps(p, sort_keys=True, ensure_ascii=False) + f"|v{VERSION}").encode("utf-8")).hexdigest()[:12]


def cache_name(params: dict, size: int | None = None) -> str:
    return f"text3d_{params_key(params)}_{int(size or merge(DEFAULTS, params)['size'])}.png"
