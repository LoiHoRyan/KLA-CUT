"""30 mẫu chữ 3D Premium — dữ liệu MẪU, tách khỏi thông số của từng đối tượng chữ.
Mỗi mẫu chỉ ghi phần khác text3d.DEFAULTS. resolve(mã) -> params đầy đủ để lưu vào đối tượng chữ."""
from __future__ import annotations

from .text3d import DEFAULTS, merge, metal_env

GROUPS = ["Kim loại", "Neon", "Pha lê", "Gradient", "Luxury", "Hiện đại"]


def _g(c, a, r=0.10):
    return {"amount": a, "color": c, "radius": r}


def _rim(c, a, w=0.016):
    return {"amount": a, "color": c, "width": w}


def _sh(alpha=0.38, dist=0.05, blur=0.07, angle=75.0, color="#000000"):
    return {"on": True, "color": color, "alpha": alpha, "dist": dist, "angle": angle, "blur": blur}


_NO_OL = {"on": False}

PRESETS: dict[str, tuple[str, list[str], dict]] = {
    "t01": ("Vàng Hoàng Gia", ["Kim loại", "Luxury"], dict(
        mat="metal", env=metal_env("#FFE07A", "#E9A21C", "#7A4A00"), side=["#B87A10", "#4A2C00"],
        glow=_g("#FFB300", 0.35), gloss=0.9, rim=_rim("#FFF4C8", 0.35))),
    "t02": ("Bạc Platinum", ["Kim loại"], dict(
        mat="metal", env=metal_env("#F2F5F8", "#A9B4C0", "#3A424C"), side=["#7C8794", "#262C33"],
        gloss=0.95, rim=_rim("#FFFFFF", 0.3))),
    "t03": ("Đỏ Ruby", ["Kim loại", "Luxury"], dict(
        mat="metal", env=metal_env("#FF7A68", "#D8141A", "#5A0006"), side=["#9A0A10", "#3A0004"],
        glow=_g("#FF2A1A", 0.35), gloss=0.95, rim=_rim("#FFC0B8", 0.3))),
    "t04": ("Xanh Neon", ["Neon"], dict(
        mat="tube", face=["#9FF6FF", "#22DDFF", "#00A8E8"], tube={"width": 0.05, "fill": "#06263A", "fill_alpha": 0.35},
        outline=_NO_OL, shadow=_sh(0.0), glow=_g("#00D9FF", 1.0, 0.11))),
    "t05": ("Xanh Lá Emerald", ["Kim loại", "Luxury"], dict(
        mat="metal", env=metal_env("#7CF08C", "#18B03A", "#03420F"), side=["#0C7A24", "#022A0A"],
        glow=_g("#1EDC4A", 0.3), gloss=0.95, rim=_rim("#D8FFDC", 0.3))),
    "t06": ("Tím Amethyst", ["Kim loại", "Luxury"], dict(
        mat="metal", env=metal_env("#C98BFF", "#7C2BE0", "#2A0866"), side=["#5A18B0", "#1C0440"],
        glow=_g("#A044FF", 0.4), gloss=0.95, rim=_rim("#EFD8FF", 0.3))),
    "t07": ("Xanh Dương Sâu", ["Kim loại", "Gradient"], dict(
        mat="metal", env=metal_env("#7FB8FF", "#1660E8", "#04185A"), side=["#0F44B8", "#03123F"],
        glow=_g("#2C7BFF", 0.4), gloss=0.95, rim=_rim("#D8EAFF", 0.3))),
    "t08": ("Cam Rực", ["Gradient", "Luxury"], dict(
        mat="gloss", face=["#FFE14A", "#FFA414", "#FF5A00"], side=["#C23A00", "#4A1200"],
        glow=_g("#FF7A00", 0.55, 0.11), gloss=0.9, rim=_rim("#FFF2B0", 0.4))),
    "t09": ("Hồng Neon", ["Neon"], dict(
        mat="tube", face=["#FFC2E6", "#FF4FB0", "#FF1493"], tube={"width": 0.05, "fill": "#3A0626", "fill_alpha": 0.35},
        outline=_NO_OL, shadow=_sh(0.0), glow=_g("#FF2D95", 1.0, 0.11))),
    "t10": ("Vàng Hồng", ["Kim loại", "Luxury"], dict(
        mat="metal", env=metal_env("#FFD2BE", "#D98A6C", "#6A3020"), side=["#A45A42", "#40190F"],
        glow=_g("#FFB08F", 0.2), gloss=0.9, rim=_rim("#FFF0E8", 0.35))),
    "t11": ("Bạch Kim", ["Kim loại", "Luxury"], dict(
        mat="metal", env=["#FFFFFF", "#F4F7FA", "#D6DDE5", "#FFFFFF", "#5E6875", "#9AA5B2", "#DCE2E9", "#F7F9FB"],
        side=["#9AA4B0", "#3E4650"], gloss=1.0, sparkle=0.3, rim=_rim("#FFFFFF", 0.5))),
    "t12": ("Đen Luxury", ["Luxury"], dict(
        mat="metal", env=["#5A5448", "#2A261E", "#121009", "#6A6150", "#000000", "#14110A", "#2A251A", "#3E382A"],
        side=["#2A2410", "#060500"], outline={"on": True, "color": "#E8B53A", "width": 0.010, "alpha": 1.0},
        rim=_rim("#F2C552", 0.85, 0.012), gloss=1.0, glow=_g("#E8B53A", 0.18, 0.06))),
    "t13": ("Gradient Neon", ["Gradient", "Neon"], dict(
        mat="gloss", face=["#19D3FF", "#3A6BFF", "#8A2BE2", "#FF2DAA"], face_angle=15.0, side=["#3A1A8A", "#0B0630"],
        depth=0.06, rim=_rim("#E9F2FF", 0.85, 0.012), glow=_g("#7A3DFF", 0.75, 0.12), gloss=0.9, shadow=_sh(0.25))),
    "t14": ("Gradient Ấm", ["Gradient"], dict(
        mat="gloss", face=["#FFE14A", "#FF9A12", "#FF4D6D", "#E91E8C"], face_angle=15.0, side=["#B02A3A", "#3A0A18"],
        glow=_g("#FF6A3A", 0.45, 0.11), gloss=0.9, rim=_rim("#FFF3D0", 0.45))),
    "t15": ("Chrome Gương", ["Kim loại", "Hiện đại"], dict(
        mat="chrome", env=["#FFFFFF", "#CFE0F0", "#8FB0D0", "#F8FCFF", "#05080D", "#3B3129", "#9A8A7C", "#E6E0DA"],
        side=["#6F8296", "#121A24"], bevel=0.05, bevel_strength=1.3, gloss=1.0, reflect=1.0, rough=0.0,
        rim=_rim("#FFFFFF", 0.55, 0.012))),
    "t16": ("Kính Trong", ["Pha lê", "Hiện đại"], dict(
        mat="glass", face=["#E6F6FF", "#BFE3F7", "#9BCDEB"], mat_alpha=0.16, side=["#BFE6FF", "#5E8FAF"], side_alpha=0.28,
        outline=_NO_OL, gloss=1.0, reflect=1.0, shadow=_sh(0.18, 0.04, 0.08), glow=_g("#BFE9FF", 0.15, 0.06))),
    "t17": ("Pha Lê", ["Pha lê"], dict(
        mat="crystal", env=["#FFFFFF", "#CFEAFF", "#7CC0FF", "#F4FBFF", "#1F5FB0", "#4F9BEF", "#A8D6FF", "#E8F5FF"],
        mat_alpha=0.5, side=["#5FA8F0", "#123C78"], side_alpha=0.55, gloss=1.0, sparkle=0.5,
        glow=_g("#7CC4FF", 0.35, 0.09), outline=_NO_OL, shadow=_sh(0.25))),
    "t18": ("Băng Giá", ["Pha lê"], dict(
        mat="crystal", env=["#FFFFFF", "#E6F8FF", "#A8E4FF", "#FFFFFF", "#3A8CC0", "#7FCBEF", "#CFF0FF", "#F2FCFF"],
        mat_alpha=0.62, side=["#8FD4F5", "#2A6A90"], side_alpha=0.6, gloss=0.9, rough=0.35, sparkle=0.8,
        glow=_g("#A8F0FF", 0.5, 0.10), outline=_NO_OL, rim=_rim("#FFFFFF", 0.6), shadow=_sh(0.22), seed=11)),
    "t19": ("Đá Quý", ["Pha lê", "Luxury"], dict(
        mat="crystal", env=["#FFD0C8", "#FF5A4A", "#C0101A", "#FF9A8A", "#3A0004", "#8A0A12", "#E0303A", "#FF8070"],
        mat_alpha=0.75, side=["#8A0A12", "#2A0004"], side_alpha=0.8, gloss=1.0, sparkle=0.35,
        glow=_g("#FF2A2A", 0.4, 0.10), outline=_NO_OL, seed=17)),
    "t20": ("Hologram", ["Gradient", "Hiện đại"], dict(
        mat="holo", face=["#FFFFFF", "#E6DEFF", "#CDEBFF"], side=["#8A7AD8", "#2A2060"], gloss=1.0,
        glow=_g("#C9B6FF", 0.3, 0.10), rim=_rim("#FFFFFF", 0.45))),
    "t21": ("Kim Cương", ["Pha lê", "Luxury"], dict(
        mat="diamond", env=["#FFFFFF", "#E8EEF5", "#9FB0C2", "#FFFFFF", "#1A2028", "#6A7888", "#DDE6EF", "#FFFFFF"],
        mat_alpha=0.85, side=["#8E9CAC", "#2E3640"], side_alpha=0.9, gloss=1.0, sparkle=1.0,
        glow=_g("#FFFFFF", 0.25, 0.07), outline=_NO_OL, seed=23)),
    "t22": ("Carbon", ["Hiện đại", "Luxury"], dict(
        mat="carbon", face=["#5A606B", "#2E3238", "#16181C"], side=["#2A2D33", "#08080A"], gloss=0.85, reflect=0.8,
        rim=_rim("#FF2A35", 0.85, 0.010), glow=_g("#FF2A2A", 0.2, 0.06))),
    "t23": ("Kim Loại Xước", ["Kim loại"], dict(
        mat="brushed", env=["#F2F4F6", "#D0D6DC", "#AAB2BC", "#E8ECF0", "#59626D", "#8D96A1", "#C2C9D0", "#DDE2E7"],
        side=["#6E7782", "#22272E"], gloss=0.5, rough=0.6, rim=_rim("#FFFFFF", 0.25))),
    "t24": ("Bóng Đổ Sâu", ["Hiện đại"], dict(
        mat="gloss", face=["#FFFFFF", "#EEF1F5", "#CDD4DC"], side=["#A6AEB9", "#3A414B"], depth=0.13,
        outline=_NO_OL, gloss=0.7, shadow=_sh(0.55, 0.16, 0.12, 60.0))),
    "t25": ("Viền Sáng", ["Neon", "Hiện đại"], dict(
        mat="tube", face=["#FFE08A", "#FFB300", "#FF8A00"], tube={"width": 0.03, "fill": "#120C04", "fill_alpha": 0.85},
        outline=_NO_OL, shadow=_sh(0.3), glow=_g("#FF9A00", 0.85, 0.09))),
    "t26": ("Hiệu Ứng Ánh Sáng", ["Luxury", "Gradient"], dict(
        mat="metal", env=metal_env("#FFE07A", "#E9A21C", "#7A4A00"), side=["#B87A10", "#4A2C00"],
        glow=_g("#FFB000", 0.45, 0.11), gloss=1.0, sweep=0.75, sweep_pos=0.58, sparkle=0.4, swoosh=0.9)),
    "t27": ("Neon Ống", ["Neon"], dict(
        mat="tube", face=["#9FC2FF", "#2D6BFF", "#1744D8"], tube={"width": 0.05, "fill": "#020A2A", "fill_alpha": 0.6},
        outline=_NO_OL, shadow=_sh(0.35, 0.04, 0.05), glow=_g("#2D6BFF", 1.0, 0.16))),
    "t28": ("Phát Sáng Mềm", ["Neon", "Hiện đại"], dict(
        mat="gloss", face=["#FFF4CC", "#FFD677", "#FFB23A"], side=["#E08A10", "#6A3A00"], depth=0.04,
        outline=_NO_OL, glow=_g("#FFB830", 0.9, 0.22), gloss=0.6, shadow=_sh(0.15))),
    "t29": ("Lớp Sóng 3D", ["Gradient", "Hiện đại"], dict(
        mat="wave", face=["#8FE9FF", "#2D8CFF", "#4A3AF0"], face_angle=35.0,
        side=["#2D7CF0", "#3A55E8", "#4A3AD8", "#2A1C9A", "#160C5A"], depth=0.16, extrude_angle=65.0,
        gloss=0.8, rim=_rim("#E0F6FF", 0.5), glow=_g("#3A6CFF", 0.3, 0.10))),
    "t30": ("Hiện Đại Tối Giản", ["Hiện đại"], dict(
        mat="flat", face=["#FFFFFF", "#E9EDF1", "#C9D0D8"], side=["#AEB6C0", "#5A626C"], depth=0.035,
        outline=_NO_OL, gloss=0.35, bevel=0.02, shadow=_sh(0.3, 0.035, 0.05), italic=0.0, weight=800)),
}

ORDER = [f"t{i:02d}" for i in range(1, 31)]

# 5 mẫu chữ 3D CŨ (textart). Dự án cũ KHÔNG bị tự đổi: clip cũ vẫn dùng ảnh / kiểu cũ. Bảng này chỉ dùng khi người dùng
# CHỦ ĐỘNG chọn "nâng cấp" một chữ cũ sang mẫu mới tương ứng.
LEGACY_UPGRADE = {"gold": "t01", "silver": "t02", "red": "t03", "neon": "t04", "green": "t05"}


def name(pid: str) -> str:
    return PRESETS[pid][0]


def groups(pid: str) -> list[str]:
    return PRESETS[pid][1]


def resolve(preset_id: str, **override) -> dict:
    """params đầy đủ của 1 mẫu (+ ghi đè). Bản sao độc lập: sửa params không đụng dữ liệu mẫu."""
    pid = LEGACY_UPGRADE.get(preset_id, preset_id)
    p = merge(merge(DEFAULTS, PRESETS[pid][2]), override)
    p["preset"] = pid
    return p


def _unaccent(s: str) -> str:
    import unicodedata
    s = unicodedata.normalize("NFD", s or "").replace("đ", "d").replace("Đ", "D")
    return "".join(c for c in s if unicodedata.category(c) != "Mn").lower()


def search(query: str = "", group: str | None = None) -> list[str]:
    """Lọc mẫu theo tên (không dấu, không phân biệt hoa thường) và nhóm."""
    q = _unaccent(query).strip()
    out = []
    for pid in ORDER:
        nm, gs, _ = PRESETS[pid]
        if group and group not in gs:
            continue
        if q and q not in _unaccent(nm) and q not in pid:
            continue
        out.append(pid)
    return out
