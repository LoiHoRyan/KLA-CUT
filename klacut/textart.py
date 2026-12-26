"""Chữ nghệ thuật dạng ảnh PNG nền trong suốt: vàng 3D, bạc, đỏ, neon... (dùng cho giá tiền, % giảm, tiêu đề lớn).

Vẽ bằng Pillow: mặt chữ kim loại có dải sáng, viền tối, khối 3D đùn xuống, vát cạnh sáng/tối, bóng đổ.
"""
from __future__ import annotations

import hashlib
import os
from pathlib import Path

from .util import load_config

STYLES = {
    # mặt chữ (gradient trên -> dưới), màu khối 3D (trên, dưới), viền, ánh sáng vát
    "gold": {"face": ["#FFF7D1", "#F7D774", "#D9A021", "#A8700A", "#F3CF6A", "#FFE9A8", "#B77A0E"],
             "side": ("#8A5A06", "#3E2600"), "outline": "#3A2300", "hi": "#FFFFFF", "lo": "#4A2E00"},
    "silver": {"face": ["#FFFFFF", "#E8EDF2", "#B8C2CC", "#7F8A96", "#D5DCE3", "#F4F7FA", "#8C96A0"],
               "side": ("#59626C", "#20252B"), "outline": "#1C2026", "hi": "#FFFFFF", "lo": "#2A3038"},
    "red": {"face": ["#FFD1C9", "#FF6B57", "#E8261B", "#A50E0E", "#F2443A", "#FF8A7A", "#9C0B0B"],
            "side": ("#6E0606", "#2B0000"), "outline": "#2A0000", "hi": "#FFFFFF", "lo": "#3D0000"},
    "neon": {"face": ["#E9FFFF", "#7DF9FF", "#00D9FF", "#0098D6", "#22E5FF", "#B5FBFF", "#0077B6"],
             "side": ("#004E7A", "#001A2E"), "outline": "#00111F", "hi": "#FFFFFF", "lo": "#002138"},
    "green": {"face": ["#E8FFE9", "#86F28E", "#25C53A", "#0E8A22", "#41D957", "#A8F7B0", "#0B6E1B"],
              "side": ("#06501A", "#002108"), "outline": "#001A06", "hi": "#FFFFFF", "lo": "#00260B"},
}

FONT_CANDIDATES = [
    r"C:\Windows\Fonts\ariblk.ttf",          # Arial Black (có tiếng Việt)
    r"C:\Windows\Fonts\arialbd.ttf",
    r"C:\Windows\Fonts\segoeuib.ttf",
    "/System/Library/Fonts/Supplemental/Arial Black.ttf",
    "/usr/share/fonts/truetype/google-fonts/Poppins-Bold.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
]


def _has_glyphs(path: str, text: str) -> bool:
    """True nếu font vẽ được mọi ký tự (so với hình ô vuông của ký tự không tồn tại)."""
    from PIL import ImageFont
    try:
        f = ImageFont.truetype(path, 64)
    except Exception:
        return False
    def sig(ch):
        m = f.getmask(ch)
        return m.size, bytes(m)
    missing = sig("\uffff")
    for ch in set(text) - set(" "):
        if sig(ch) == missing:
            return False
    return True


def find_font(font: str | None = None, text: str = "") -> str:
    cands = ([font] if font else []) + ([load_config().get("textart_font")] if load_config().get("textart_font") else []) \
        + FONT_CANDIDATES
    found = []
    for f in cands:
        if not f:
            continue
        if os.name == "nt" and not Path(f).exists() and Path(r"C:\Windows\Fonts", f).exists():
            f = str(Path(r"C:\Windows\Fonts", f))
        if Path(f).exists():
            found.append(f)
            if _has_glyphs(f, text):          # font thiếu dấu tiếng Việt -> thử font kế tiếp
                return f
    if found:
        return found[0]
    raise RuntimeError("Không tìm thấy font đậm (Arial Black). Đặt 'textart_font' trong ~/.klacut/config.json")


def _hex(c: str) -> tuple[int, int, int]:
    c = c.lstrip("#")
    return int(c[0:2], 16), int(c[2:4], 16), int(c[4:6], 16)


def _vgrad(w: int, h: int, stops: list[str], y0: int = 0, y1: int | None = None):
    """Ảnh RGB gradient dọc qua nhiều mốc màu, trải trong khoảng [y0, y1]."""
    import numpy as np
    from PIL import Image
    y1 = h if y1 is None else y1
    cols = np.array([_hex(s) for s in stops], dtype=np.float32)
    pos = np.linspace(0, 1, len(stops))
    t = np.clip((np.arange(h) - y0) / max(1, (y1 - y0)), 0, 1)
    rgb = np.stack([np.interp(t, pos, cols[:, k]) for k in range(3)], axis=1)
    arr = np.repeat(rgb[:, None, :], w, axis=1).astype(np.uint8)
    return Image.fromarray(arr, "RGB")


def render(text: str, out: str | Path, style: str = "gold", size: int = 260, font: str | None = None,
           depth: float = 0.09, italic: bool = False) -> Path:
    """Vẽ chữ nghệ thuật ra PNG RGBA (đã cắt sát). size = chiều cao chữ (px)."""
    import numpy as np
    from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont
    st = STYLES.get(style, STYLES["gold"])
    f = ImageFont.truetype(find_font(font, text), size)
    l, t, r, b = f.getbbox(text)
    tw, th = r - l, b - t
    pad = int(size * 0.35)
    dep = max(2, int(size * depth))
    ol = max(2, int(size * 0.045))
    W, H = tw + pad * 2, th + pad * 2 + dep
    ox, oy = pad - l, pad - t

    def mask_at(dx=0, dy=0):
        m = Image.new("L", (W, H), 0)
        ImageDraw.Draw(m).text((ox + dx, oy + dy), text, font=f, fill=255)
        return m

    face_m = mask_at()
    if italic:
        sh = 0.18
        face_m = face_m.transform(face_m.size, Image.AFFINE, (1, sh, -sh * H * 0.5, 0, 1, 0), Image.BICUBIC)
    # khối 3D: đùn mặt chữ xuống dưới theo từng lớp, màu tối dần
    side = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    c0, c1 = np.array(_hex(st["side"][0])), np.array(_hex(st["side"][1]))
    for i in range(dep, 0, -1):
        k = i / dep
        col = tuple(int(v) for v in (c0 * (1 - k) + c1 * k))
        layer = Image.new("RGBA", (W, H), col + (255,))
        side.paste(layer, (0, 0), ImageChops.offset(face_m, 0, i))
    # viền tối bao cả mặt chữ + khối
    full = ImageChops.lighter(face_m, ImageChops.offset(face_m, 0, dep))
    for i in range(1, dep):
        full = ImageChops.lighter(full, ImageChops.offset(face_m, 0, i))
    outline_m = full.filter(ImageFilter.MaxFilter(ol * 2 + 1))
    # bóng đổ mềm
    shadow_m = outline_m.filter(ImageFilter.GaussianBlur(size * 0.06))
    shadow = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    shadow.paste(Image.new("RGBA", (W, H), (0, 0, 0, 150)), (int(size * 0.04), int(size * 0.07)), shadow_m)
    # mặt chữ: gradient kim loại theo chiều cao chữ
    face = _vgrad(W, H, st["face"], oy + t, oy + b).convert("RGBA")
    # vát cạnh: sáng phía trên-trái, tối phía dưới-phải
    blur = face_m.filter(ImageFilter.GaussianBlur(max(1.5, size * 0.018)))
    a = np.asarray(blur, dtype=np.float32)
    up = np.roll(np.roll(a, 2, axis=0), 2, axis=1)
    dn = np.roll(np.roll(a, -2, axis=0), -2, axis=1)
    bevel = (dn - up) / 255.0                                        # >0 cạnh trên-trái, <0 cạnh dưới-phải
    fa = np.asarray(face, dtype=np.float32)
    hi, lo = np.array(_hex(st["hi"]), np.float32), np.array(_hex(st["lo"]), np.float32)
    pos = np.clip(bevel * 2.2, 0, 1)[..., None]
    neg = np.clip(-bevel * 2.2, 0, 1)[..., None]
    rgb = fa[..., :3] * (1 - pos) + hi * pos
    rgb = rgb * (1 - neg) + lo * neg
    # vệt bóng loáng chéo
    yy, xx = np.mgrid[0:H, 0:W]
    band = np.exp(-(((xx * 0.35 + yy) - (oy + t + th * 0.28) - W * 0.08) / (th * 0.07)) ** 2) * 0.35
    rgb = rgb * (1 - band[..., None]) + 255 * band[..., None]
    face = Image.fromarray(np.dstack([np.clip(rgb, 0, 255), fa[..., 3]]).astype(np.uint8), "RGBA")
    # ghép: bóng -> viền -> khối -> mặt
    img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    img = Image.alpha_composite(img, shadow)
    olc = Image.new("RGBA", (W, H), _hex(st["outline"]) + (255,))
    tmp = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    tmp.paste(olc, (0, 0), outline_m)
    img = Image.alpha_composite(img, tmp)
    img = Image.alpha_composite(img, side)
    tmp = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    tmp.paste(face, (0, 0), face_m)
    img = Image.alpha_composite(img, tmp)
    bbox = img.getchannel("A").point(lambda v: 255 if v > 8 else 0).getbbox()
    if bbox:
        img = img.crop((max(0, bbox[0] - 4), max(0, bbox[1] - 4), min(W, bbox[2] + 4), min(H, bbox[3] + 4)))
    out = Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    img.save(out)
    return out


def cache_name(text: str, style: str, font: str | None, italic: bool) -> str:
    h = hashlib.md5(f"{text}|{style}|{font}|{italic}|v1".encode("utf-8")).hexdigest()[:10]
    return f"textart_{style}_{h}.png"
