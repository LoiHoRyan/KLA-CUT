"""Hộp chữ (clip TEXT 'kind=text') — MỘT nguồn sự thật cho vị trí / kích thước / xoay của chữ trên hình.

Dùng chung cho: xuất video + xem trước (ASS qua libass, `ass_event`) và lớp chỉnh sửa trực tiếp trên khung Chương trình
(`gui/text_overlay.py`). Mọi tọa độ theo KHUNG VIDEO THẬT (pixel của dự án), không theo màn hình.

Trường trong clip['style'] (tất cả tùy chọn — dự án cũ không có thì xuất y như trước):
  x, y        tâm hộp chữ, 0–1 theo rộng / cao khung (None = dùng 'position' kiểu cũ: top / center / bottom)
  w, h        rộng / cao hộp chữ, 0–1 theo rộng / cao khung (None = tự co theo chữ; có w thì chữ tự xuống dòng)
  rot         góc xoay (độ, chiều kim đồng hồ trên màn hình)
  scale       tỷ lệ % (100 = gốc) — nhân thêm lên cỡ chữ khi dựng
  size        cỡ chữ (theo khung cạnh ngắn 1080, như trước)
  font, bold, italic, color, opacity (0–100), align (left | center | right)
  outline, outline_color, shadow, shadow_color, bg (bật nền chữ), bg_color, bg_opacity (0–100), bg_pad
  z           thứ tự lớp 0–30 (lớn hơn = nằm trên)
"""
from __future__ import annotations

DEFAULTS = {"size": 72, "color": "#FFFFFF", "outline_color": "#000000", "outline": 5, "font": None, "bold": True,
            "italic": False, "opacity": 100, "align": "center", "rot": 0.0, "scale": 100.0, "shadow": 0,
            "shadow_color": "#000000", "bg": False, "bg_color": "#000000", "bg_opacity": 70, "bg_pad": 14, "z": 0}
NEW_KEYS = ("w", "h", "rot", "scale", "bold", "italic", "opacity", "align", "shadow", "shadow_color", "bg",
            "bg_color", "bg_opacity", "bg_pad", "z")
ALIGNS = ("left", "center", "right")
LEGACY_POS = {"top": (8, 0.12), "center": (5, 0.5), "bottom": (2, 0.82)}
BASE_LAYER = 1


def full(sty: dict | None) -> dict:
    s = dict(DEFAULTS)
    for k, v in (sty or {}).items():
        if v is not None:
            s[k] = v
    for k in ("x", "y", "w", "h"):
        if (sty or {}).get(k) is None:
            s[k] = None
    return s


def sc_factor(W: int, H: int) -> float:
    return min(W, H) / 1080.0


def font_px(sty: dict | None, W: int, H: int) -> float:
    """Cỡ chữ ASS (\\fs, đã nhân tỷ lệ khung) — chưa nhân 'scale'."""
    return round(float(full(sty)["size"]) * sc_factor(W, H))


def is_free(sty: dict | None) -> bool:
    """Chữ đã đặt tự do (có tâm x, y) — mọi chữ tạo / sửa bằng khung Chương trình đều ở dạng này."""
    s = sty or {}
    return s.get("x") is not None and s.get("y") is not None


def is_new(sty: dict | None) -> bool:
    s = sty or {}
    return any(s.get(k) is not None for k in NEW_KEYS)


def geometry(sty: dict | None, W: int, H: int) -> dict:
    """Hình học trong pixel KHUNG VIDEO: tâm (cx, cy), hộp (bw, bh: None = tự co), góc xoay, căn lề, neo ASS cũ."""
    s = full(sty)
    if is_free(s):
        cx, cy = float(s["x"]) * W, float(s["y"]) * H
        legacy = None
    else:
        an, fy = LEGACY_POS.get(s.get("position") or "bottom", LEGACY_POS["bottom"])
        cx, cy, legacy = W / 2.0, fy * H, an
    bw = float(s["w"]) * W if s.get("w") else None
    bh = float(s["h"]) * H if s.get("h") else None
    return {"cx": cx, "cy": cy, "bw": bw, "bh": bh, "rot": float(s["rot"] or 0.0), "scale": float(s["scale"] or 100.0),
            "align": s["align"] if s["align"] in ALIGNS else "center", "legacy_an": legacy,
            "fs": font_px(s, W, H)}


def ass_event(c: dict, W: int, H: int, t_fmt, esc, ass_color) -> str:
    """Dòng 'Dialogue' của 1 clip chữ. Clip cũ (không có trường mới) cho ra ĐÚNG như trước 24/11."""
    raw = c.get("style", {}) or {}
    sc = lambda v: int(round(float(v) * sc_factor(W, H)))
    new = is_new(raw)
    tags = []
    ml = mr = 0
    s = full(raw)
    if not new:
        # ----- y như cũ
        if is_free(raw):
            tags.append(f"\\an5\\pos({int(float(raw['x']) * W)},{int(float(raw['y']) * H)})")
        else:
            pos = raw.get("position", "bottom")
            tags.append(f"\\an{ {'bottom': 2, 'center': 5, 'top': 8}.get(pos, 2) }")
            if pos == "top":
                tags.append(f"\\pos({W // 2},{int(H * 0.12)})")
            elif pos == "center":
                tags.append(f"\\pos({W // 2},{H // 2})")
            else:
                tags.append(f"\\pos({W // 2},{int(H * 0.82)})")
    else:
        g = geometry(raw, W, H)
        an = {"left": 4, "center": 5, "right": 6}[g["align"]]
        px, py = g["cx"], g["cy"]
        if g["bw"]:
            if g["align"] == "left":
                px = g["cx"] - g["bw"] / 2
            elif g["align"] == "right":
                px = g["cx"] + g["bw"] / 2
            ml = mr = max(0, int(round((W - g["bw"]) / 2)))       # bề rộng xuống dòng = bw
        elif g["legacy_an"] is not None:
            an = g["legacy_an"]
        tags.append(f"\\an{an}\\pos({px:.0f},{py:.0f})")
        if g["rot"]:
            tags.append(f"\\org({g['cx']:.0f},{g['cy']:.0f})\\frz{-g['rot']:.2f}")
        tags.append("\\b1" if s["bold"] else "\\b0")
        if s["italic"]:
            tags.append("\\i1")
        op = max(0, min(100, int(s["opacity"])))
        if op < 100:
            tags.append(f"\\alpha&H{int(round(255 * (1 - op / 100))):02X}&")
        if s["shadow"]:
            tags.append(f"\\shad{sc(s['shadow'])}\\4c{ass_color(s['shadow_color'])}")
    if raw.get("font"):
        # font chọn từ máy: libass cần đúng tên (họ typographic -> tên đầy đủ của file đúng nét đậm / nghiêng);
        # file font được chép vào thư mục dựng ở fonts.stage. Họ font thường giữ nguyên tên như trước.
        from .fonts import ass_family
        fs_ = full(raw)
        bold = bool(fs_["bold"]) if new else True            # kiểu Txt cũ luôn đậm
        italic = bool(fs_["italic"]) if new else False
        tags.append(f"\\fn{ass_family(raw['font'], bold, italic)}")
    if raw.get("size"):
        tags.append(f"\\fs{sc(raw['size'])}")
    if raw.get("color"):
        tags.append(f"\\c{ass_color(raw['color'])}")
    style_name = "Txt"
    if new and s["bg"]:
        style_name = "TxtBox"                        # BorderStyle 3: hộp nền sau chữ; \bord = lề trong của hộp
        a = int(round(255 * (1 - max(0, min(100, int(s["bg_opacity"]))) / 100)))
        tags.append(f"\\3c{ass_color(s['bg_color'])}\\3a&H{a:02X}&\\bord{sc(s['bg_pad'])}")
    else:
        if raw.get("outline_color"):
            tags.append(f"\\3c{ass_color(raw['outline_color'])}")
        if raw.get("outline") is not None:
            tags.append(f"\\bord{sc(raw['outline'])}")
    k = float(s["scale"]) if new else 100.0
    anim = c.get("anim", "none")
    if anim == "fade":
        tags.append("\\fad(250,250)")
    elif anim == "pop":
        tags.append(f"\\fscx{k * 0.6:.0f}\\fscy{k * 0.6:.0f}\\t(0,180,\\fscx{k:.0f}\\fscy{k:.0f})\\fad(80,150)")
    if anim != "pop" and abs(k - 100.0) > 1e-6:
        tags.append(f"\\fscx{k:.1f}\\fscy{k:.1f}")
    layer = BASE_LAYER + 10 * max(0, min(30, int(s["z"]))) if new else BASE_LAYER   # 10*z: xếp lớp chung với mẫu
    s_, e_ = float(c["start"]), float(c["start"]) + float(c["duration"])
    return f"Dialogue: {layer},{t_fmt(s_)},{t_fmt(e_)},{style_name},,{ml},{mr},0,,{{{''.join(tags)}}}{esc(c['text'])}"


def box_style_line(W: int, H: int) -> str:
    sc = lambda v: int(round(v * sc_factor(W, H)))
    return (f"Style: TxtBox,Arial,{sc(72)},&H00FFFFFF,&H00FFFFFF,&H4D000000,&H4D000000,-1,0,0,0,100,100,0,0,3,"
            f"{sc(14)},0,5,0,0,0,1")


# Mẫu CHỮ THƯỜNG trong Thư viện (tab Đồ họa, đầu danh sách): nhấp chọn -> nhấp / kéo trên khung Chương trình để đặt.
PRESETS = {
    "text:plain": {},
    "text:title": {"size": 110},
    "text:box": {"bg": True, "outline": 0, "bg_color": "#000000", "bg_opacity": 70},
    "text:shadow": {"outline": 0, "shadow": 5},
}
PRESET_LABELS = {"text:plain": ("Chữ thường", "Aa"), "text:title": ("Tiêu đề chữ", "Tt"),
                 "text:box": ("Chữ nền", "▣ A"), "text:shadow": ("Chữ bóng", "A◢")}
