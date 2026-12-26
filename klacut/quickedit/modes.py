"""Bốn chế độ dựng và cấu hình của Quick Edit (Mốc 3: thêm lời thoại, phụ đề, chuyển cảnh, chuyển động, màu, logo)."""
from __future__ import annotations

# khóa: (nhãn, mô tả ngắn, đầu vào chính)
MODES = {
    "auto": ("Tự động dựng video",
             "Chọn video và hình ảnh; AI phân tích chất lượng, chọn đoạn đẹp, cắt ghép, chọn nhạc, canh nhịp, "
             "thêm chuyển cảnh, cân màu và tạo bản nháp.",
             "Video, hình ảnh (nhạc tùy chọn)"),
    "script": ("Dựng theo lời thoại",
               "Từ kịch bản (đọc bằng KLACUT Voice V2/V3/V4) hoặc file MP3/WAV có sẵn: chia câu, lấy đúng thời điểm "
               "từng câu, chọn cảnh khớp lời, tạo phụ đề sửa từng câu. Thời lượng = đúng độ dài lời đọc, không cắt câu.",
               "Kịch bản / giọng đọc + video, hình ảnh"),
    "template": ("Dựng theo mẫu",
                 "Áp cấu trúc mở đầu / thân bài / kết thúc, nhịp dựng, chuyển cảnh, hiệu ứng, bố cục, phụ đề, "
                 "nhạc và logo theo mẫu đã chọn.",
                 "Mẫu + video, hình ảnh"),
    "smart": ("AI AUTOEDIT SMART KLACUT",
              "AI dựng tổng hợp: đọc hiểu video / ảnh (quét chuyên sâu, Qwen3-VL, Whisper), chọn cảnh đẹp và khớp nội "
              "dung, kết hợp lời thoại (kịch bản, MP3/WAV hoặc KLACUT Voice), nhạc nền tự giảm khi có giọng, phụ đề, "
              "chuyển cảnh, chuyển động, cân màu và logo; luôn cho xem và duyệt trước khi chuyển sang dự án mới.",
              "Video, hình ảnh + tùy chọn kịch bản / giọng đọc / nhạc / logo"),
}

# Mẫu của chế độ "Dựng theo mẫu"; "preset" = preset phong cách đã lưu (chọn tên ở bước Cấu hình).
TEMPLATES = {
    "product_ad": "Quảng cáo sản phẩm",
    "vlog": "Vlog",
    "review": "Review",
    "story": "Kể chuyện",
    "social_short": "Video ngắn mạng xã hội",
    "preset": "Preset phong cách đã lưu",
}

ASPECTS = {"9:16": (1080, 1920), "16:9": (1920, 1080), "1:1": (1080, 1080)}
DURATION_MIN, DURATION_MAX = 3.0, 1800.0
# auto = video cùng chiều khung -> phóng đầy; khác chiều (ngang vào dọc) -> giữ trọn hình trên nền mờ
FITS = {"auto": "Tự động", "cover": "Phóng đầy khung (cắt viền)", "blur": "Giữ trọn hình, nền mờ",
        "contain": "Giữ trọn hình, viền đen"}


# Mốc 3 — mặc định giữ nguyên hành vi cũ (bản dựng cũ không đổi; edl_hash chỉ tính khóa mới khi khác mặc định)
CAPTIONS = {"auto": "Tự động (có lời thoại thì có phụ đề)", "none": "Không phụ đề", "script": "Theo lời thoại",
            "speech": "Chép lời tiếng gốc của video (Whisper)",
            "auto_on": "Luôn có phụ đề (lời thoại, không có thì chép tiếng gốc)"}
MOTIONS = {"none": "Không", "images": "Ảnh tĩnh chuyển động chậm", "all": "Mọi cảnh chuyển động chậm"}
COLORS_BASIC = {"none": "Giữ nguyên", "auto": "Tự cân sáng / tương phản / bão hòa theo từng cảnh", "vivid": "Rực rỡ",
                "soft": "Dịu", "warm": "Ấm", "mono": "Đen trắng",
                "match": "Theo phong cách (kéo từng cảnh về độ sáng / tương phản / bão hòa của video mẫu)",
                "values": "Thông số cố định của phong cách"}
LOGO_POS = {"tr": "Trên phải", "tl": "Trên trái", "br": "Dưới phải", "bl": "Dưới trái"}
SOURCE_AUDIO = {"auto": "Tự động (có lời thoại thì giảm tiếng gốc)", "keep": "Giữ nguyên", "low": "Giảm nhỏ",
                "mute": "Tắt tiếng gốc"}
M3_DEFAULTS = {"captions": "auto", "caption_preset": "tiktok_pop", "transition": "none", "transition_duration": None,
               "motion": "none", "color": "none", "logo": None, "logo_pos": "tr", "logo_size": 0.16,
               "source_audio": "auto", "voice_volume": 1.0,
               # Mốc 4 – Style Preset (mặc định = không đổi bản dựng cũ)
               "transition_every": 1, "caption_style": None, "color_values": None, "color_target": None}


def default_config() -> dict:
    return {"aspect": "9:16", "duration_mode": "auto", "duration": None, "notes": "", "fit": "auto",
            "music": None, "music_volume": 0.35, "vl_frames": 3, **M3_DEFAULTS}


def check_mode(mode: str | None, template: str | None = None) -> None:
    if mode is not None and mode not in MODES:
        raise ValueError(f"Chế độ dựng không hợp lệ: {mode}. Có: {', '.join(MODES)}")
    if template is not None and template not in TEMPLATES:
        raise ValueError(f"Mẫu không hợp lệ: {template}. Có: {', '.join(TEMPLATES)}")


def check_config(cfg: dict) -> dict:
    """Trả về bản cấu hình đã kiểm tra (không sửa đối số)."""
    out = default_config()
    out.update({k: v for k, v in (cfg or {}).items() if k in out})
    if out["aspect"] not in ASPECTS:
        raise ValueError(f"Tỷ lệ không hợp lệ: {out['aspect']}. Có: {', '.join(ASPECTS)}")
    if out["duration_mode"] not in ("auto", "manual"):
        raise ValueError("duration_mode phải là 'auto' (AI đề xuất) hoặc 'manual' (người dùng đặt)")
    if out["duration_mode"] == "manual":
        try:
            d = float(out["duration"])
        except (TypeError, ValueError):
            raise ValueError("Chế độ thời lượng thủ công cần số giây")
        if not DURATION_MIN <= d <= DURATION_MAX:
            raise ValueError(f"Thời lượng phải trong {DURATION_MIN:g}–{DURATION_MAX:g} giây")
        out["duration"] = round(d, 3)
    else:
        out["duration"] = None
    out["notes"] = str(out.get("notes") or "")[:2000]
    if out["fit"] not in FITS:
        raise ValueError(f"Cách khớp khung không hợp lệ: {out['fit']}. Có: {', '.join(FITS)}")
    if out["music"] is not None and not isinstance(out["music"], str):
        raise ValueError("music phải là id nguồn âm thanh")
    v = float(out["music_volume"])
    if not 0.0 <= v <= 2.0:
        raise ValueError("Âm lượng nhạc nền phải trong 0–2")
    out["music_volume"] = round(v, 3)
    out["vl_frames"] = int(out.get("vl_frames") or 3)
    if out["vl_frames"] not in (1, 2, 3, 4):
        raise ValueError("vl_frames (số khung đọc hiểu mỗi clip) phải là 1–4")
    return _check_m3(out)


def _check_m3(out: dict) -> dict:
    from ..subtitles import CAPTION_PRESETS
    from ..transitions import ALL as TRANS
    if out["captions"] not in CAPTIONS:
        raise ValueError(f"Phụ đề không hợp lệ: {out['captions']}. Có: {', '.join(CAPTIONS)}")
    if out["caption_preset"] not in CAPTION_PRESETS:
        raise ValueError(f"Kiểu phụ đề không có: {out['caption_preset']}")
    if out["transition"] != "none" and out["transition"] not in TRANS:
        raise ValueError(f"Chuyển cảnh không có: {out['transition']}")
    if out["transition_duration"] is not None:
        d = float(out["transition_duration"])
        if not 0.1 <= d <= 2.0:
            raise ValueError("Thời lượng chuyển cảnh phải trong 0.1–2 giây")
        out["transition_duration"] = round(d, 3)
    if out["motion"] not in MOTIONS:
        raise ValueError(f"Chuyển động không hợp lệ: {out['motion']}. Có: {', '.join(MOTIONS)}")
    if out["color"] not in COLORS_BASIC:
        from ..luts import LUTS
        if out["color"] not in LUTS:
            raise ValueError(f"Màu không hợp lệ: {out['color']}")
    if out["logo"] is not None and not isinstance(out["logo"], str):
        raise ValueError("logo phải là đường dẫn ảnh hoặc id nguồn ảnh")
    if out["logo"] == "":
        out["logo"] = None
    if out["logo_pos"] not in LOGO_POS:
        raise ValueError(f"Vị trí logo không hợp lệ: {out['logo_pos']}")
    sz = float(out["logo_size"])
    if not 0.05 <= sz <= 0.5:
        raise ValueError("Cỡ logo phải trong 0.05–0.5 bề ngang khung")
    out["logo_size"] = round(sz, 3)
    if out["source_audio"] not in SOURCE_AUDIO:
        raise ValueError(f"Tiếng gốc không hợp lệ: {out['source_audio']}")
    v = float(out["voice_volume"])
    if not 0.0 <= v <= 3.0:
        raise ValueError("Âm lượng giọng đọc phải trong 0–3")
    out["voice_volume"] = round(v, 3)
    out["transition_every"] = int(out.get("transition_every") or 1)
    if not 1 <= out["transition_every"] <= 10:
        raise ValueError("transition_every phải trong 1–10")
    for k in ("caption_style", "color_values", "color_target"):
        if out[k] is not None and not isinstance(out[k], dict):
            raise ValueError(f"{k} phải là đối tượng")
    if out["color"] == "values" and not out["color_values"]:
        raise ValueError("Màu 'values' cần color_values")
    if out["color"] == "match" and not out["color_target"]:
        raise ValueError("Màu 'match' cần color_target")
    return out
