"""Nền có sẵn cho AI MC: ảnh đơn giản vẽ bằng code (không lấy ảnh có bản quyền). Lưu đệm theo kích thước khung."""
from __future__ import annotations

from pathlib import Path

from ..util import home_dir
from .store import PRESETS


def _grad(img, top, bottom):
    from PIL import ImageDraw
    w, h = img.size
    d = ImageDraw.Draw(img)
    for y in range(h):
        t = y / max(1, h - 1)
        d.line([(0, y), (w, y)], fill=tuple(int(top[i] + (bottom[i] - top[i]) * t) for i in range(3)))


def _glow(img, cx, cy, r, color, strength=0.55):
    from PIL import Image, ImageDraw, ImageFilter
    w, h = img.size
    layer = Image.new("RGB", (w, h), (0, 0, 0))
    ImageDraw.Draw(layer).ellipse([cx - r, cy - r, cx + r, cy + r], fill=color)
    layer = layer.filter(ImageFilter.GaussianBlur(r * 0.5))
    return Image.blend(img, Image.composite(layer, img, layer.convert("L")), strength)


def render_preset(key: str, w: int, h: int) -> Path:
    if key not in PRESETS:
        raise KeyError(key)
    out = home_dir() / "aimc" / "backgrounds" / f"{key}_{w}x{h}_v1.png"
    if out.exists():
        return out
    out.parent.mkdir(parents=True, exist_ok=True)
    from PIL import Image, ImageDraw, ImageFilter
    img = Image.new("RGB", (w, h))
    s = min(w, h)
    if key == "newsroom":
        _grad(img, (8, 26, 64), (3, 10, 28))
        d = ImageDraw.Draw(img)
        for i in range(9):                                  # màn hình LED phía sau
            x0 = int(w * (0.06 + i * 0.1))
            d.rectangle([x0, int(h * 0.12), x0 + int(w * 0.085), int(h * 0.48)], fill=(18, 60, 130))
        img = _glow(img, w // 2, int(h * 0.3), int(s * 0.45), (40, 120, 255), 0.6)
        d = ImageDraw.Draw(img)
        d.rectangle([0, int(h * 0.52), w, int(h * 0.535)], fill=(60, 150, 255))
        d.rectangle([0, int(h * 0.78), w, h], fill=(10, 22, 48))             # bàn dẫn
        d.rectangle([0, int(h * 0.78), w, int(h * 0.79)], fill=(90, 170, 255))
    elif key == "studio":
        _grad(img, (24, 26, 32), (8, 9, 12))
        img = _glow(img, w // 2, int(h * 0.42), int(s * 0.55), (90, 96, 120), 0.7)
        d = ImageDraw.Draw(img)
        d.ellipse([int(w * 0.15), int(h * 0.86), int(w * 0.85), int(h * 1.02)], fill=(30, 32, 40))
    elif key == "office":
        _grad(img, (226, 230, 236), (196, 202, 210))
        d = ImageDraw.Draw(img)
        for i in range(4):                                  # cửa sổ kính
            x0 = int(w * (0.08 + i * 0.22))
            d.rectangle([x0, int(h * 0.1), x0 + int(w * 0.18), int(h * 0.58)], fill=(214, 228, 240),
                        outline=(170, 178, 190), width=max(2, s // 200))
        d.rectangle([0, int(h * 0.74), w, h], fill=(150, 126, 100))
        img = img.filter(ImageFilter.GaussianBlur(s * 0.006))
    elif key == "showroom":
        _grad(img, (70, 44, 28), (26, 16, 10))
        img = _glow(img, int(w * 0.3), int(h * 0.25), int(s * 0.3), (255, 190, 120), 0.5)
        img = _glow(img, int(w * 0.75), int(h * 0.3), int(s * 0.28), (255, 170, 90), 0.45)
        d = ImageDraw.Draw(img)
        for i in range(5):                                  # kệ trưng bày
            y = int(h * (0.2 + i * 0.1))
            d.rectangle([int(w * 0.05), y, int(w * 0.95), y + max(3, s // 150)], fill=(150, 104, 66))
        d.rectangle([0, int(h * 0.8), w, h], fill=(48, 30, 18))
    img.save(out)
    return out
