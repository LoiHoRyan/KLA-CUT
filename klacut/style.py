"""BẢNG PROMPT (style board): mô tả ý tưởng + thiết kế rút ra từ video tham chiếu, chia theo mục để người dùng sửa
từng ô rồi dựng lại nhiều lần mà không phải phân tích lại.

Mỗi mục ánh xạ thẳng vào tính năng KLACUT (preset phụ đề, mẫu motion graphics, chuyển cảnh, hiệu ứng, tâm trạng nhạc...)
nên phần "cơ bản" dựng được không cần AI; phần nội dung (chữ trên màn theo từng cảnh) do agent / Codex làm.
"""
from __future__ import annotations

import copy
import json
import re
import unicodedata
from pathlib import Path

from .util import home_dir

TEMPLATES_HINT = ["editorial", "explainer", "bignum", "data_table", "icon", "title_pop", "kinetic", "lower_third",
                  "callout", "price_tag", "bullets", "badge", "highlight_box", "arrow", "typewriter", "glitch",
                  "chapter", "scribble", "counter", "logo_reveal", "hud_frame", "progress_bar", "rating", "flash"]

GENRES = ["review sản phẩm", "vlog", "agency / giải thích", "bán hàng / khuyến mãi", "nhảy / montage theo nhạc",
          "tự sự / kể chuyện", "khám phá / du lịch", "hướng dẫn", "khác"]
PACES = ["rất nhanh", "nhanh", "vừa", "chậm"]
MOTION = ["none", "in", "out", "punch"]
TEXT_STYLES = ["editorial (tạp chí)", "kinetic (chữ nảy)", "title_pop", "typewriter", "glitch", "chữ 3D (textart)",
               "scatter (chữ rải)", "tối giản"]
POSITIONS = ["top", "center", "bottom"]
DENSITY = ["không", "ít", "vừa", "dày"]
TRANS = ["blur", "whip", "zoom", "flash", "dip", "none"]
TRANS_FREQ = ["mọi chỗ nối", "mỗi 2 chỗ nối", "chỉ khi đổi ý", "không"]
BG = ["none", "mono", "blur", "color"]
FX = ["sparkle", "dust", "bokeh", "rays", "petals", "snow", "rain", "confetti", "lightleak"]
MOODS = ["không nhạc", "lãng mạn", "hồi hộp", "sôi nổi", "u ám", "vinh quang", "tươi sáng", "tức giận", "ma mị",
         "truyền cảm hứng", "thiếu nhi", "dân tộc", "hài hước", "tương lai", "chill"]


def _captions():
    try:
        from .subtitles import CAPTION_PRESETS
        return list(CAPTION_PRESETS)
    except Exception:
        return ["tiktok_pop", "editorial", "review_bold", "scatter", "boxed", "karaoke", "clean"]


# (mục, nhãn mục, [(khóa, nhãn, kiểu, lựa chọn/None, mô tả)])
#   kiểu: text | long | enum | bool | num | color | multi (danh sách lựa chọn, lưu dạng list)
SECTIONS = [
    ("tong_quan", "Tổng quan", [
        ("ten", "Tên mẫu", "text", None, "vd. Agency Lumie — giải thích thuế"),
        ("y_tuong", "Ý tưởng & cách kể", "long", None, "hook ra sao, mạch kể, cảm xúc, vì sao video cuốn"),
        ("the_loai", "Thể loại", "enum", GENRES, ""),
        ("nhip", "Nhịp tổng", "enum", PACES, ""),
        ("thoi_luong", "Thời lượng mục tiêu (giây, 0 = giữ nguyên)", "num", None, ""),
    ]),
    ("cat_ghep", "Nhịp cắt & máy quay", [
        ("cat_khoang_lang", "Cắt khoảng lặng", "bool", None, ""),
        ("bo_tu_dem", "Bỏ từ đệm (ừm, à…)", "bool", None, ""),
        ("zoom_xen_ke", "Zoom xen kẽ che jump-cut (1 = tắt, 1.08-1.2)", "num", None, ""),
        ("shot_tb", "Độ dài cảnh trung bình (giây)", "num", None, "đo từ video mẫu"),
        ("chuyen_dong", "Chuyển động máy (Ken Burns / giật zoom)", "enum", MOTION, ""),
        ("theo_beat", "Nhấn theo beat nhạc", "bool", None, ""),
        ("ghi_chu", "Ghi chú", "long", None, ""),
    ]),
    ("chu", "Chữ & motion graphics", [
        ("kieu_chu", "Kiểu chữ chủ đạo", "enum", TEXT_STYLES, ""),
        ("mau_mg", "Mẫu đồ họa dùng", "multi", TEMPLATES_HINT, ""),
        ("font", "Font", "text", None, "vd. Arial đậm + Georgia nghiêng"),
        ("mau_chu", "Màu chữ", "color", None, ""),
        ("mau_nhan", "Màu nhấn", "color", None, ""),
        ("mau_nen", "Màu nền slide", "color", None, ""),
        ("vi_tri", "Vị trí chữ lớn", "enum", POSITIONS, ""),
        ("mat_do", "Mật độ chữ trên màn", "enum", DENSITY, ""),
        ("ghi_chu", "Ghi chú", "long", None, "cách chữ xuất hiện, cỡ, bố cục…"),
    ]),
    ("phu_de", "Phụ đề", [
        ("bat", "Có phụ đề", "bool", None, ""),
        ("preset", "Kiểu phụ đề", "enum", None, ""),            # lựa chọn lấy động từ CAPTION_PRESETS
        ("vi_tri", "Vị trí", "enum", POSITIONS, ""),
        ("tu_khoa", "Từ khóa cần nhấn (cách nhau dấu phẩy)", "text", None, ""),
        ("ghi_chu", "Ghi chú", "long", None, ""),
    ]),
    ("hieu_ung", "Hiệu ứng & chuyển cảnh", [
        ("chuyen_canh", "Chuyển cảnh", "enum", TRANS, ""),
        ("tan_suat", "Tần suất chuyển cảnh", "enum", TRANS_FREQ, ""),
        ("fx", "Hiệu ứng hạt / ánh sáng", "multi", FX, ""),
        ("sticker", "Sticker emoji", "enum", DENSITY, ""),
        ("icon_net", "Icon nét mảnh", "bool", None, ""),
        ("slide_nen_toi", "Slide giải thích nền tối", "bool", None, ""),
        ("nen_sau_nguoi", "Nền sau người ở câu nhấn", "enum", BG, ""),
        ("ghi_chu", "Ghi chú", "long", None, ""),
    ]),
    ("am_thanh", "Âm thanh", [
        ("nhac_mood", "Nhạc nền (tâm trạng)", "enum", MOODS, ""),
        ("nhac_am_luong", "Âm lượng nhạc (0-1)", "num", None, ""),
        ("bpm", "BPM nhạc mẫu", "num", None, ""),
        ("sfx", "Mật độ SFX", "enum", DENSITY, ""),
        ("sfx_loai", "Loại SFX hay dùng", "text", None, "vd. whoosh, pop, ding, cash"),
        ("ghi_chu", "Ghi chú", "long", None, ""),
    ]),
]
SCENE_COLS = [("tu", "Từ (s)"), ("den", "Đến (s)"), ("vai_tro", "Vai trò"), ("hinh", "Hình / góc máy"),
              ("chu", "Chữ trên màn"), ("hieu_ung", "Hiệu ứng / âm thanh")]

DEFAULT = {
    "tong_quan": {"ten": "Mẫu mới", "y_tuong": "", "the_loai": "review sản phẩm", "nhip": "nhanh", "thoi_luong": 0},
    "cat_ghep": {"cat_khoang_lang": True, "bo_tu_dem": False, "zoom_xen_ke": 1.1, "shot_tb": 2.5,
                 "chuyen_dong": "none", "theo_beat": False, "ghi_chu": ""},
    "chu": {"kieu_chu": "kinetic (chữ nảy)", "mau_mg": ["title_pop", "callout"], "font": "Arial",
            "mau_chu": "#FFFFFF", "mau_nhan": "#FFD400", "mau_nen": "#0A0A0B", "vi_tri": "top", "mat_do": "vừa",
            "ghi_chu": ""},
    "phu_de": {"bat": True, "preset": "tiktok_pop", "vi_tri": "bottom", "tu_khoa": "", "ghi_chu": ""},
    "hieu_ung": {"chuyen_canh": "none", "tan_suat": "mỗi 2 chỗ nối", "fx": [], "sticker": "ít", "icon_net": False,
                 "slide_nen_toi": False, "nen_sau_nguoi": "none", "ghi_chu": ""},
    "am_thanh": {"nhac_mood": "tươi sáng", "nhac_am_luong": 0.16, "bpm": 0, "sfx": "vừa", "sfx_loai": "whoosh, pop",
                 "ghi_chu": ""},
    "cau_truc": [],
    "ghi_chu_them": "",
}


def options(sec: str, key: str) -> list[str] | None:
    if sec == "phu_de" and key == "preset":
        return _captions()
    for s, _, fields in SECTIONS:
        if s == sec:
            for k, _, _, opts, _ in fields:
                if k == key:
                    return opts
    return None


def _norm(s: str) -> str:
    s = unicodedata.normalize("NFD", str(s).lower()).replace("đ", "d")
    return "".join(c for c in s if unicodedata.category(c) != "Mn").strip()


def _pick(val, opts: list[str], default: str) -> str:
    """Khớp giá trị AI trả về với lựa chọn hợp lệ (không dấu, khớp đầu chuỗi / chứa)."""
    if val is None:
        return default
    v = _norm(val)
    for o in opts:
        if _norm(o) == v:
            return o
    for o in opts:
        on = _norm(o)
        if v and (on.startswith(v) or v.startswith(on.split(" (")[0]) or on.split(" ")[0] == v.split(" ")[0]):
            return o
    return default


def _num(v, d):
    try:
        return float(str(v).replace(",", "."))
    except Exception:
        return d


def _color(v, d):
    v = str(v or "").strip()
    if re.fullmatch(r"#?[0-9a-fA-F]{6}", v):
        return "#" + v.lstrip("#").upper()
    return d


def _bool(v, d):
    if isinstance(v, bool):
        return v
    if v is None:
        return d
    return _norm(v) in ("true", "1", "co", "yes", "bat", "on")


def normalize(board: dict | None) -> dict:
    """Ghép với mặc định + ép kiểu/lựa chọn hợp lệ. Luôn trả về bảng đầy đủ mục."""
    out = copy.deepcopy(DEFAULT)
    board = board or {}
    for sec, _, fields in SECTIONS:
        src = board.get(sec) or {}
        for key, _, typ, opts, _ in fields:
            if key not in src:
                continue
            v, d = src[key], out[sec][key]
            opts = options(sec, key) or opts
            if typ == "bool":
                out[sec][key] = _bool(v, d)
            elif typ == "num":
                out[sec][key] = _num(v, d)
            elif typ == "color":
                out[sec][key] = _color(v, d)
            elif typ == "enum":
                out[sec][key] = _pick(v, opts or [], d)
            elif typ == "multi":
                items = v if isinstance(v, list) else re.split(r"[,;]\s*", str(v or ""))
                good = []
                for it in items:
                    p = _pick(it, opts or [], "")
                    if p and p not in good:
                        good.append(p)
                out[sec][key] = good
            else:
                out[sec][key] = "" if v is None else str(v)
    rows = []
    for r in board.get("cau_truc") or []:
        if isinstance(r, dict):
            rows.append({k: (_num(r.get(k), 0.0) if k in ("tu", "den") else str(r.get(k) or ""))
                         for k, _ in SCENE_COLS})
    out["cau_truc"] = rows
    out["ghi_chu_them"] = str(board.get("ghi_chu_them") or "")
    for k in ("_nguon", "_do_dac"):
        if k in board:
            out[k] = board[k]
    return out


# ------------------------------------------------------------------ cho AI: khuôn JSON cần trả về
def schema_text() -> str:
    lines = []
    for sec, label, fields in SECTIONS:
        lines.append(f'"{sec}": {{   // {label}')
        for key, lab, typ, opts, hint in fields:
            opts = options(sec, key) or opts
            t = {"text": "chuỗi", "long": "chuỗi (vài câu)", "bool": "true/false", "num": "số",
                 "color": "#RRGGBB", "enum": "MỘT trong " + json.dumps(opts or [], ensure_ascii=False),
                 "multi": "DANH SÁCH con của " + json.dumps(opts or [], ensure_ascii=False)}[typ]
            lines.append(f'   "{key}": {t}   // {lab}{(" — " + hint) if hint else ""}')
        lines.append("},")
    lines.append('"cau_truc": [ {"tu": giây, "den": giây, "vai_tro": "hook / vấn đề / ý 1 / bằng chứng / CTA…", '
                 '"hinh": "góc máy, cảnh, người/vật", "chu": "chữ trên màn (nguyên văn nếu đọc được)", '
                 '"hieu_ung": "hiệu ứng, chuyển cảnh, SFX tại cảnh"} … ],')
    lines.append('"ghi_chu_them": "những điểm thiết kế đáng học khác"')
    return "{\n" + "\n".join(lines) + "\n}"


# ------------------------------------------------------------------ văn bản cho Codex / agent
def to_markdown(board: dict) -> str:
    b = normalize(board)
    out = [f"# Bảng phong cách: {b['tong_quan']['ten']}"]
    for sec, label, fields in SECTIONS:
        out.append(f"\n## {label}")
        for key, lab, typ, _, _ in fields:
            v = b[sec][key]
            if v in ("", [], None):
                continue
            if typ == "bool":
                v = "có" if v else "không"
            elif typ == "multi":
                v = ", ".join(v)
            out.append(f"- {lab}: {v}")
    if b["cau_truc"]:
        out.append("\n## Cấu trúc cảnh (video MẪU — áp theo TỶ LỆ thời lượng vào video của tôi)")
        for r in b["cau_truc"]:
            out.append(f"- {r['tu']:.1f}-{r['den']:.1f}s | {r['vai_tro']} | hình: {r['hinh']} | chữ: {r['chu']} | "
                       f"hiệu ứng: {r['hieu_ung']}")
    if b["ghi_chu_them"]:
        out.append(f"\n## Ghi chú thêm\n{b['ghi_chu_them']}")
    return "\n".join(out)


# ------------------------------------------------------------------ lưu / mở mẫu dùng lại
def styles_dir() -> Path:
    d = home_dir() / "styles"
    d.mkdir(parents=True, exist_ok=True)
    return d


def slug(name: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", _norm(name)).strip("-")
    return s[:60] or "mau"


def save(board: dict, name: str | None = None) -> Path:
    b = normalize(board)
    if name:
        b["tong_quan"]["ten"] = name
    f = styles_dir() / f"{slug(b['tong_quan']['ten'])}.json"
    f.write_text(json.dumps(b, ensure_ascii=False, indent=2), encoding="utf-8")
    return f


def load(name: str) -> dict:
    p = Path(name)
    if not p.exists():
        p = styles_dir() / f"{slug(name)}.json"
    if not p.exists():
        raise FileNotFoundError(f"Không có mẫu '{name}'. Có: {[x['name'] for x in list_styles()]}")
    return normalize(json.loads(p.read_text(encoding="utf-8")))


def list_styles() -> list[dict]:
    out = []
    for f in sorted(styles_dir().glob("*.json")):
        try:
            b = json.loads(f.read_text(encoding="utf-8"))
            out.append({"name": b.get("tong_quan", {}).get("ten") or f.stem, "file": str(f),
                        "the_loai": b.get("tong_quan", {}).get("the_loai", "")})
        except Exception:
            continue
    return out
