"""Bộ 50 STICKER (ảnh PNG nền trong suốt) — dùng như chữ 3D: clip kind "stk" trên track TEXT, đặt / kéo / co giãn /
xoay trực tiếp trên khung Chương trình. Muốn ảnh nét hơn: thả PNG cùng tên (vd. s01.png) vào ~/.klacut/stickers/
(ưu tiên trước bộ có sẵn)."""
from __future__ import annotations

from pathlib import Path

PACK_DIR = Path(__file__).resolve().parent / "sticker_pack"
GROUPS = ["Cảm xúc", "Hoạt hình", "Meme", "Đồ vật", "Chữ / Biểu tượng"]
NAMES = ["Cười lớn", "Cười xỉu", "Haha", "Thích quá", "Dễ thương", "Ngạc nhiên", "Wow", "Sốc", "Khóc cười",
         "Buồn ngủ", "Mệt quá", "Hết hồn", "Xấu hổ", "Ngại ngùng", "Tức giận", "Cáu gắt", "Bó tay", "Suy nghĩ",
         "Hmm...", "Thật sao?", "Đồng ý", "Không", "OK", "Like", "Tuyệt vời", "100 điểm", "Ngôi sao", "Trái tim",
         "Tim bay", "Bùng nổ", "Tiền", "Giàu rồi", "Mua ngay", "Giảm giá", "Khuyến mãi", "Quà tặng", "Chuông",
         "Mũi tên", "Nhấn vào", "Đăng ký", "Mèo cười", "Mèo ngạc nhiên", "Chó hài", "Gấu cute", "Thỏ dễ thương",
         "Vịt ngáo", "Gà ngơ", "Cá mập cười", "Khủng long vui", "Phi hành gia"]
_G = {"Cảm xúc": [1, 2, 4, 5, 9, 10, 11, 13, 14, 17], "Meme": [6, 8, 12, 15, 16, 18, 23, 24, 30, 39],
      "Đồ vật": [25, 27, 28, 29, 31, 32, 33, 36, 37, 38], "Chữ / Biểu tượng": [3, 7, 19, 20, 21, 22, 26, 34, 35, 40],
      "Hoạt hình": list(range(41, 51))}
IDS = [f"s{i:02d}" for i in range(1, 51)]


def name(sid: str) -> str:
    return NAMES[int(sid[1:]) - 1]


def group(sid: str) -> str:
    n = int(sid[1:])
    return next(g for g, ns in _G.items() if n in ns)


def path(sid: str) -> Path:
    from .util import home_dir
    if sid not in IDS:
        raise KeyError(f"Không có sticker {sid}")
    user = home_dir() / "stickers" / f"{sid}.png"
    return user if user.exists() else PACK_DIR / f"{sid}.png"


def search(query: str = "", grp: str | None = None) -> list[str]:
    from .text3d_presets import _unaccent
    q = _unaccent(query or "").strip()
    return [s for s in IDS if (not grp or group(s) == grp) and (not q or q in _unaccent(name(s)) or q in s)]
