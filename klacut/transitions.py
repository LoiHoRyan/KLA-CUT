"""Danh mục chuyển cảnh.

- IN_ONLY: chuyển cảnh VÀO clip, không cần clip trước (mờ, lia, giật zoom, chớp trắng, từ đen) — dựng trong render.trans_chain.
- XFADE: chuyển cảnh GIỮA 2 clip liền nhau trên V1 bằng bộ lọc xfade của FFmpeg. Để timeline KHÔNG bị co lại
  (giọng, nhạc, phụ đề vẫn đúng chỗ), khung cuối của clip trước được giữ thêm đúng thời lượng chuyển cảnh và
  clip sau bắt đầu đúng vị trí của nó. Clip đầu / sau khoảng trống: hiện dần từ đen (từ trắng với "Lóe trắng")."""
from __future__ import annotations

IN_ONLY = {
    "blur": "Mờ + zoom", "whip": "Lia ngang nhòe", "zoom": "Giật zoom", "flash": "Chớp trắng", "dip": "Từ đen",
}

# khóa: (tên bộ lọc xfade, nhãn tiếng Việt, nhóm)
XFADE = {
    "x_fade": ("fade", "Hòa tan", "Mờ"),
    "x_dissolve": ("dissolve", "Tan hạt", "Mờ"),
    "x_fadeblack": ("fadeblack", "Qua đen", "Mờ"),
    "x_fadewhite": ("fadewhite", "Lóe trắng", "Mờ"),
    "x_hblur": ("hblur", "Nhòe ngang", "Mờ"),
    "x_pixelize": ("pixelize", "Vỡ điểm ảnh", "Mờ"),
    "x_wipeleft": ("wipeleft", "Gạt sang trái", "Gạt"),
    "x_wiperight": ("wiperight", "Gạt sang phải", "Gạt"),
    "x_wipeup": ("wipeup", "Gạt lên", "Gạt"),
    "x_wipedown": ("wipedown", "Gạt xuống", "Gạt"),
    "x_wipetl": ("wipetl", "Gạt chéo trái trên", "Gạt"),
    "x_wipetr": ("wipetr", "Gạt chéo phải trên", "Gạt"),
    "x_wipebl": ("wipebl", "Gạt chéo trái dưới", "Gạt"),
    "x_wipebr": ("wipebr", "Gạt chéo phải dưới", "Gạt"),
    "x_slideleft": ("slideleft", "Đẩy sang trái", "Trượt"),
    "x_slideright": ("slideright", "Đẩy sang phải", "Trượt"),
    "x_slideup": ("slideup", "Đẩy lên", "Trượt"),
    "x_slidedown": ("slidedown", "Đẩy xuống", "Trượt"),
    "x_smoothleft": ("smoothleft", "Lướt mềm trái", "Trượt"),
    "x_smoothright": ("smoothright", "Lướt mềm phải", "Trượt"),
    "x_smoothup": ("smoothup", "Lướt mềm lên", "Trượt"),
    "x_smoothdown": ("smoothdown", "Lướt mềm xuống", "Trượt"),
    "x_squeezeh": ("squeezeh", "Ép ngang", "Trượt"),
    "x_squeezev": ("squeezev", "Ép dọc", "Trượt"),
    "x_circleopen": ("circleopen", "Mở vòng tròn", "Hình"),
    "x_circleclose": ("circleclose", "Khép vòng tròn", "Hình"),
    "x_circlecrop": ("circlecrop", "Vòng tròn qua đen", "Hình"),
    "x_radial": ("radial", "Quét kim đồng hồ", "Hình"),
    "x_vertopen": ("vertopen", "Mở cửa dọc", "Hình"),
    "x_vertclose": ("vertclose", "Khép cửa dọc", "Hình"),
    "x_horzopen": ("horzopen", "Mở cửa ngang", "Hình"),
    "x_horzclose": ("horzclose", "Khép cửa ngang", "Hình"),
    "x_diagtl": ("diagtl", "Chéo góc trái trên", "Hình"),
    "x_diagtr": ("diagtr", "Chéo góc phải trên", "Hình"),
    "x_diagbl": ("diagbl", "Chéo góc trái dưới", "Hình"),
    "x_diagbr": ("diagbr", "Chéo góc phải dưới", "Hình"),
    "x_hlslice": ("hlslice", "Lát ngang sang trái", "Lát"),
    "x_hrslice": ("hrslice", "Lát ngang sang phải", "Lát"),
    "x_vuslice": ("vuslice", "Lát dọc lên", "Lát"),
    "x_vdslice": ("vdslice", "Lát dọc xuống", "Lát"),
}

DEFAULT_IN = 0.35
DEFAULT_XFADE = 0.5
MIN_DUR, MAX_DUR = 0.1, 3.0          # thời lượng chuyển cảnh kéo được trên timeline (giây)
ALL = list(IN_ONLY) + list(XFADE)


def is_luma(kind: str | None) -> bool:
    """Luma wipe nhập từ thư viện riêng: khóa 'x_luma_<id>' (chuyển GIỮA 2 clip như xfade)."""
    return (kind or "").startswith("x_luma_")


def label(kind: str) -> str:
    if is_luma(kind):
        try:
            from . import user_lib as UL
            return UL.get("luma", kind[len("x_luma_"):])["name"]
        except (KeyError, OSError, ValueError):
            return "Luma wipe"
    if kind in IN_ONLY:
        return IN_ONLY[kind]
    if kind in XFADE:
        return XFADE[kind][1]
    return kind


def is_xfade(kind: str | None) -> bool:
    return (kind or "") in XFADE or is_luma(kind)


def default_duration(kind: str) -> float:
    return DEFAULT_XFADE if is_xfade(kind) else DEFAULT_IN
