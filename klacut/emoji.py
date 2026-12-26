"""Emoji/sticker màu dạng PNG nền trong suốt.

Nguồn ảnh (theo thứ tự): bộ Noto Emoji của Google (PNG 512px, giấy phép Apache 2.0, tải 1 lần rồi lưu
~/.klacut/emoji/) -> font emoji màu có sẵn trong máy (Windows: Segoe UI Emoji).
"""
from __future__ import annotations

import urllib.request
from pathlib import Path

from .util import home_dir

NAMES = {
    # tiếng Việt / tiếng Anh -> emoji
    "sốc": "🤯", "mind_blown": "🤯", "nổ_não": "🤯", "wow": "😮", "ngạc_nhiên": "😲",
    "cười": "😂", "laugh": "😂", "haha": "🤣", "mê": "😍", "heart_eyes": "😍", "yêu": "❤️", "heart": "❤️",
    "lửa": "🔥", "fire": "🔥", "hot": "🔥", "100": "💯", "tiền": "💰", "money": "💰", "đô": "💵", "giá": "🏷️",
    "sale": "🏷️", "quà": "🎁", "gift": "🎁", "tiệc": "🎉", "party": "🎉", "pháo_hoa": "🎆",
    "like": "👍", "ok": "👌", "vỗ_tay": "👏", "clap": "👏", "mắt": "👀", "eyes": "👀", "sao": "⭐", "star": "⭐",
    "lấp_lánh": "✨", "sparkles": "✨", "tên_lửa": "🚀", "rocket": "🚀", "đúng": "✅", "check": "✅", "sai": "❌",
    "cảnh_báo": "⚠️", "chỉ_xuống": "👇", "chỉ_lên": "👆", "chỉ_phải": "👉", "chỉ_trái": "👈", "cơ_bắp": "💪",
    "suy_nghĩ": "🤔", "think": "🤔", "khóc": "😭", "cry": "😭", "ngầu": "😎", "cool": "😎", "giỏ_hàng": "🛒",
    "cart": "🛒", "điện_thoại": "📱", "máy_ảnh": "📸", "camera": "📸", "nhạc": "🎵", "music": "🎵", "cúp": "🏆",
    "trophy": "🏆", "cầu_lông": "🏸", "badminton": "🏸", "bóng_chuyền": "🏐", "áo": "👕", "shirt": "👕",
    "đồng_hồ": "⏰", "mặt_trời": "☀️", "bản_đồ": "🗺️", "máy_bay": "✈️", "ăn": "😋", "yum": "😋", "cà_phê": "☕",
}

URLS = [
    "https://raw.githubusercontent.com/googlefonts/noto-emoji/main/png/512/emoji_u{cp}.png",
    "https://cdn.jsdelivr.net/gh/googlefonts/noto-emoji@main/png/512/emoji_u{cp}.png",
]
FONTS = [r"C:\Windows\Fonts\seguiemj.ttf", "/System/Library/Fonts/Apple Color Emoji.ttc",
         "/usr/share/fonts/truetype/noto/NotoColorEmoji.ttf"]


def resolve(name: str) -> str:
    key = name.strip().lower().replace(" ", "_")
    return NAMES.get(key, name.strip())


def codepoints(ch: str) -> str:
    return "_".join(f"{ord(c):04x}" for c in ch if ord(c) != 0xFE0F)


def _render_font(ch: str, out: Path) -> Path | None:
    from PIL import Image, ImageDraw, ImageFont
    for f in FONTS:
        if not Path(f).exists():
            continue
        for size in (300, 160, 109):          # Noto Color Emoji (CBDT) chỉ nhận cỡ 109
            try:
                font = ImageFont.truetype(f, size)
                im = Image.new("RGBA", (size * 2, size * 2), (0, 0, 0, 0))
                ImageDraw.Draw(im).text((size // 3, size // 3), ch, font=font, embedded_color=True)
                bb = im.getbbox()
                if not bb:
                    continue
                im = im.crop(bb)
                if max(im.size) < 400:
                    k = 512 / max(im.size)
                    im = im.resize((int(im.width * k), int(im.height * k)), Image.LANCZOS)
                im.save(out)
                return out
            except Exception:
                continue
    return None


def get_png(name: str) -> Path:
    ch = resolve(name)
    cp = codepoints(ch)
    if not cp:
        raise KeyError(f"Không nhận ra emoji '{name}'")
    d = home_dir() / "emoji"
    d.mkdir(parents=True, exist_ok=True)
    out = d / f"{cp}.png"
    if out.exists():
        return out
    for u in URLS:
        try:
            req = urllib.request.Request(u.format(cp=cp), headers={"User-Agent": "klacut"})
            data = urllib.request.urlopen(req, timeout=15).read()
            if data[:4] == b"\x89PNG":
                out.write_bytes(data)
                return out
        except Exception:
            continue
    if _render_font(ch, out):
        return out
    raise RuntimeError(f"Không lấy được emoji '{name}' (không có mạng và máy không có font emoji màu)")
