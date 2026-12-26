"""Đối tượng CHỮ 3D trên track TEXT (kind = "text3d").

Dữ liệu GỐC lưu trong dự án (ảnh PNG chỉ là kết quả render / cache, vẽ lại được bất cứ lúc nào):
  c = {"id", "kind": "text3d", "text" (nhãn timeline), "name", "start", "duration", "anim",
       "t3d": params đầy đủ của engine (nội dung, font, độ đậm, mã mẫu "preset", mọi thông số chất liệu, màu...),
       "tf":  {"x", "y": tâm (0-1 khung), "h": cỡ chữ = tỷ lệ chiều cao khung, "sx", "sy": scale ngang / dọc,
               "rot": độ (thuận chiều kim đồng hồ), "opacity": 0-1}}
Kích thước điểm ảnh luôn tính theo khung THẬT khi dựng (W x H) -> phóng to là vẽ lại nét, không phóng ảnh nhỏ."""
from __future__ import annotations

import copy
import hashlib
import json
from collections import OrderedDict
from pathlib import Path

KIND = "text3d"
KINDS = ("text3d", "stk")              # chữ 3D + sticker ảnh: cùng phép biến đổi / khung chỉnh / đường dựng
TF_DEFAULT = {"x": 0.5, "y": 0.5, "h": 0.09, "sx": 1.0, "sy": 1.0, "rot": 0.0, "opacity": 1.0}
ANIMS = {"none": "Không", "fade": "Xuất hiện từ từ", "zoom_in": "Phóng to", "zoom_out": "Thu nhỏ", "pop": "Nảy nhẹ"}

_MEM: "OrderedDict[str, object]" = OrderedDict()
_MEM_MAX = 40


def is_t3d(c: dict | None) -> bool:
    return bool(c) and c.get("kind") in KINDS


def is_sticker(c: dict | None) -> bool:
    return bool(c) and c.get("kind") == "stk"


def sticker_image(sid: str, px: int):
    """Sticker cao `px` (chiều cao = cỡ chữ quy đổi) — co giãn từ PNG gốc."""
    from PIL import Image
    from . import stickers as SK
    k = ("stk", sid, int(px), str(SK.path(sid)))
    if k in _MEM:
        _MEM.move_to_end(k)
        return _MEM[k]
    im = Image.open(SK.path(sid)).convert("RGBA")
    s = max(1, int(px)) / max(1, im.height)
    im = im.resize((max(1, round(im.width * s)), max(1, int(px))), Image.LANCZOS)
    _MEM[k] = im
    while len(_MEM) > _MEM_MAX:
        _MEM.popitem(last=False)
    return im


def new_sticker(cid: str, sid: str, start: float, duration: float = 2.5, **tf) -> dict:
    from . import stickers as SK
    t = {**TF_DEFAULT, "h": 0.16, **{k: float(v) for k, v in tf.items() if v is not None and k in TF_DEFAULT}}
    return {"id": cid, "kind": "stk", "stk": sid, "text": SK.name(sid), "name": f"Sticker {SK.name(sid)}",
            "start": float(start), "duration": max(0.1, float(duration)), "anim": "pop", "tf": t}


def tf_of(c: dict) -> dict:
    return {**TF_DEFAULT, **(c.get("tf") or {})}


def new_clip(cid: str, params: dict, start: float, duration: float, **tf) -> dict:
    p = copy.deepcopy(params)
    text = str(p.get("text") or "").strip()
    if not text:
        raise ValueError("Chữ 3D không được để trống")
    t = {**TF_DEFAULT, **{k: float(v) for k, v in tf.items() if v is not None and k in TF_DEFAULT}}
    return {"id": cid, "kind": KIND, "text": text, "name": f"3D {text[:24]}", "start": float(start),
            "duration": max(0.1, float(duration)), "anim": "none", "t3d": p, "tf": t}


def _key(obj) -> str:
    return hashlib.sha1(json.dumps(obj, sort_keys=True, ensure_ascii=False, default=str).encode("utf-8")).hexdigest()[:16]


def font_px(c: dict, H: int, scale: float = 1.0) -> int:
    tf = tf_of(c)
    return max(8, int(round(float(tf["h"]) * H * max(float(tf["sx"]), float(tf["sy"])) * scale)))


def base_image(c: dict, W: int, H: int, scale: float = 1.0):
    """Ảnh RGBA ĐÃ áp scale X/Y (chưa xoay, chưa độ trong suốt) ở đúng độ phân giải cần (khung W x H nhân scale)."""
    from PIL import Image
    from . import text3d as T3
    tf = tf_of(c)
    px = font_px(c, H, scale)
    if is_sticker(c):
        img = sticker_image(c["stk"], px)
        sx, sy = float(tf["sx"]), float(tf["sy"])
        m = max(sx, sy, 1e-6)
        if abs(sx - sy) > 1e-4:
            img = img.resize((max(1, round(img.width * sx / m)), max(1, round(img.height * sy / m))), Image.LANCZOS)
        return img
    k = _key([c["t3d"], px, round(float(tf["sx"]), 4), round(float(tf["sy"]), 4), T3.VERSION])
    if k in _MEM:
        _MEM.move_to_end(k)
        return _MEM[k]
    img = T3.render(c["t3d"], size=px)
    sx, sy = float(tf["sx"]), float(tf["sy"])
    m = max(sx, sy, 1e-6)
    if abs(sx - sy) > 1e-4:
        img = img.resize((max(1, round(img.width * sx / m)), max(1, round(img.height * sy / m))), Image.LANCZOS)
    _MEM[k] = img
    while len(_MEM) > _MEM_MAX:
        _MEM.popitem(last=False)
    return img


def box(c: dict, W: int, H: int) -> dict:
    """Hộp (px khung) CHƯA xoay: tâm, rộng, cao, góc — cho khung điều khiển 8 điểm."""
    tf = tf_of(c)
    img = base_image(c, W, H)
    return {"cx": float(tf["x"]) * W, "cy": float(tf["y"]) * H, "w": float(img.width), "h": float(img.height),
            "rot": float(tf["rot"])}


def final_image(c: dict, W: int, H: int, scale: float = 1.0):
    """Ảnh cuối (đã xoay quanh tâm + độ trong suốt) và góc trên-trái (px khung * scale)."""
    from PIL import Image
    tf = tf_of(c)
    img = base_image(c, W, H, scale)
    rot = float(tf["rot"]) % 360
    if abs(rot) > 1e-3:
        img = img.rotate(-rot, resample=Image.BICUBIC, expand=True)       # PIL quay ngược chiều kim đồng hồ
    op = max(0.0, min(1.0, float(tf["opacity"])))
    if op < 0.999:
        img = img.copy()
        img.putalpha(img.getchannel("A").point(lambda v: int(v * op)))
    cx, cy = float(tf["x"]) * W * scale, float(tf["y"]) * H * scale
    return img, (int(round(cx - img.width / 2)), int(round(cy - img.height / 2)))


def export_png(c: dict, W: int, H: int, cache_dir: Path | None = None) -> tuple[Path, int, int]:
    """PNG ở độ phân giải khung xuất (cache theo thông số) + vị trí góc trên-trái."""
    from .util import home_dir
    d = Path(cache_dir) if cache_dir else home_dir() / "cache" / "text3d"
    d.mkdir(parents=True, exist_ok=True)
    tf = tf_of(c)
    k = _key([c.get("t3d") or ["stk", c.get("stk"), str(_stk_path(c))], tf, W, H])
    img, (x0, y0) = final_image(c, W, H)
    f = d / f"t3d_{k}.png"
    if not f.exists():
        tmp = f.with_suffix(".tmp.png")
        img.save(tmp)
        tmp.replace(f)
    return f, x0, y0


def change_preset(c: dict, preset_params: dict) -> dict:
    """Đổi mẫu: GIỮ nội dung, font, cỡ, khoảng cách, căn lề; vị trí / scale / xoay / thời lượng / keyframe ở c["tf"]
    và các khóa khác của clip không đụng tới. Chỉ thay chất liệu + phong cách."""
    keep = {k: c["t3d"][k] for k in ("text", "font", "letter_spacing", "line_spacing", "align") if k in c["t3d"]}
    p = copy.deepcopy(preset_params)
    p.update(keep)
    c["t3d"] = p
    return c


# ------------------------------------------------------------------ "Mẫu của tôi"
def my_presets_file() -> Path:
    from .util import home_dir
    return home_dir() / "text3d_mau_cua_toi.json"


def load_my_presets() -> dict:
    f = my_presets_file()
    try:
        return json.loads(f.read_text(encoding="utf-8")) if f.exists() else {}
    except (OSError, ValueError):
        return {}


def save_my_preset(name: str, params: dict) -> str:
    name = str(name).strip()
    if not name:
        raise ValueError("Tên mẫu không được để trống")
    d = load_my_presets()
    p = {k: v for k, v in copy.deepcopy(params).items() if k != "text"}
    d[name] = p
    f = my_presets_file()
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")
    return name


def _stk_path(c: dict):
    if not is_sticker(c):
        return None
    from . import stickers as SK
    p = SK.path(c["stk"])
    return f"{p}|{p.stat().st_mtime if p.exists() else 0}"
