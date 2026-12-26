"""Chuyển động CHỮ 3D: keyframe + hiệu ứng (bật / tắt độc lập), dùng CHUNG cho khung Chương trình và video xuất.

c["kf"]  = {thuộc tính: [[t, giá trị, "linear"|"ease"], ...]}   t = giây tính từ đầu clip, sắp tăng dần
c["fx"]  = ["spin3d", "sweep", "neon_on", "sparkle"]              hiệu ứng chạy suốt clip, không bắt buộc
Thuộc tính có keyframe: x, y, sx, sy, rot, opacity (biến đổi) và depth, glow, light_angle (chất liệu).
Trước keyframe đầu / sau keyframe cuối: giữ nguyên giá trị (hold)."""
from __future__ import annotations

import copy
import hashlib
import json
import math
from pathlib import Path

# thuộc tính -> (khối, đường dẫn khóa)
PROPS: dict[str, tuple[str, str]] = {
    "x": ("tf", "x"), "y": ("tf", "y"), "sx": ("tf", "sx"), "sy": ("tf", "sy"), "rot": ("tf", "rot"),
    "opacity": ("tf", "opacity"), "depth": ("t3d", "depth"), "glow": ("t3d", "glow.amount"),
    "light_angle": ("t3d", "light_angle"),
}
PROP_LABELS = {"x": "Vị trí X", "y": "Vị trí Y", "sx": "Scale X", "sy": "Scale Y", "rot": "Góc xoay",
               "opacity": "Độ trong suốt", "depth": "Độ sâu 3D", "glow": "Cường độ phát sáng",
               "light_angle": "Hướng ánh sáng"}
FX = {"spin3d": "Xoay 3D", "sweep": "Ánh sáng quét qua bề mặt", "neon_on": "Neon bật sáng",
      "sparkle": "Kim loại lấp lánh"}
MATERIAL_FX = {"sweep", "neon_on", "sparkle"}           # cần vẽ lại chất liệu theo từng khung


def _get(d: dict, path: str):
    for k in path.split("."):
        d = d.get(k) if isinstance(d, dict) else None
    return d


def _put(d: dict, path: str, v) -> None:
    ks = path.split(".")
    for k in ks[:-1]:
        d = d.setdefault(k, {})
    d[ks[-1]] = v


def base_value(c: dict, prop: str) -> float:
    from . import text3d as T3
    from . import text3d_clip as TC
    blk, path = PROPS[prop]
    if blk == "tf":
        return float(TC.tf_of(c)[path])
    v = _get(T3.merge(T3.DEFAULTS, c.get("t3d") or {}), path)
    return float(v if v is not None else 0.0)


def is_animated(c: dict) -> bool:
    return bool(any(c.get("kf", {}).get(p) for p in PROPS) or c.get("fx"))


def material_animated(c: dict) -> bool:
    if c.get("kind") == "stk":
        return False                                     # sticker là ảnh: chỉ có biến đổi
    kf = c.get("kf") or {}
    return bool(any(kf.get(p) for p in ("depth", "glow", "light_angle")) or set(c.get("fx") or []) & MATERIAL_FX)


# ------------------------------------------------------------------ keyframe
def _ease(u: float, kind: str) -> float:
    u = max(0.0, min(1.0, u))
    return u * u * (3 - 2 * u) if kind == "ease" else u


def value_at(c: dict, prop: str, t: float) -> float:
    keys = (c.get("kf") or {}).get(prop) or []
    if not keys:
        return base_value(c, prop)
    if t <= keys[0][0]:
        return float(keys[0][1])
    if t >= keys[-1][0]:
        return float(keys[-1][1])
    for a, b in zip(keys, keys[1:]):
        if a[0] <= t <= b[0]:
            u = (t - a[0]) / max(1e-6, b[0] - a[0])
            k = _ease(u, (a[2] if len(a) > 2 else "linear"))
            return float(a[1]) + (float(b[1]) - float(a[1])) * k
    return float(keys[-1][1])


def set_key(c: dict, prop: str, t: float, value: float, ease: str = "linear", tol: float = 1.0 / 60) -> None:
    """Thêm / cập nhật keyframe (trùng thời điểm trong ~1 khung -> cập nhật). Thuộc tính chưa có keyframe nào:
    keyframe đầu tiên lấy giá trị hiện tại để từ đó có chuyển động."""
    if prop not in PROPS:
        raise ValueError(f"Thuộc tính không có keyframe: {prop}")
    kf = c.setdefault("kf", {})
    keys = kf.setdefault(prop, [])
    t = max(0.0, round(float(t), 4))
    for k in keys:
        if abs(k[0] - t) <= tol:
            k[1] = float(value)
            if len(k) > 2:
                k[2] = ease
            else:
                k.append(ease)
            break
    else:
        keys.append([t, float(value), ease])
    keys.sort(key=lambda k: k[0])


def remove_key(c: dict, prop: str | None, t: float | None, tol: float = 1.0 / 60) -> int:
    """Xóa keyframe: prop None = mọi thuộc tính; t None = mọi thời điểm. Trả số keyframe đã xóa."""
    kf = c.get("kf") or {}
    n = 0
    for p in list(kf):
        if prop and p != prop:
            continue
        keep = [k for k in kf[p] if t is not None and abs(k[0] - float(t)) > tol]
        n += len(kf[p]) - len(keep)
        if keep:
            kf[p] = keep
        else:
            kf.pop(p)
    if not kf:
        c.pop("kf", None)
    return n


def key_times(c: dict) -> list[float]:
    return sorted({round(k[0], 4) for keys in (c.get("kf") or {}).values() for k in keys})


# ------------------------------------------------------------------ trạng thái tại thời điểm t
def _neon_flicker(t: float) -> float:
    """Neon bật sáng: chớp tắt trong ~0.9 s đầu rồi sáng ổn định."""
    pat = [(0.00, 0.0), (0.08, 1.0), (0.14, 0.15), (0.22, 1.0), (0.30, 0.0), (0.40, 0.9), (0.46, 0.2), (0.58, 1.0),
           (0.70, 0.55), (0.78, 1.0)]
    if t >= 0.9:
        return 1.0
    v = 0.0
    for a, val in pat:
        if t >= a:
            v = val
    return v


def state_at(c: dict, t: float, with_fx: bool = True) -> dict:
    """Bản sao clip với t3d / tf ĐÃ áp keyframe + hiệu ứng tại t (giây tính từ đầu clip)."""
    from . import text3d_clip as TC
    s = copy.deepcopy(c)
    s["tf"] = TC.tf_of(c)
    s.setdefault("t3d", {})
    for prop, (blk, path) in PROPS.items():
        if (c.get("kf") or {}).get(prop):
            v = value_at(c, prop, t)
            if blk == "tf":
                s["tf"][path] = v
            else:
                _put(s["t3d"], path, v)
    fx = set(c.get("fx") or []) if with_fx else set()
    if "spin3d" in fx:                                   # quay quanh trục dọc: bề rộng co giãn theo cos, đèn đổi theo
        a = 2 * math.pi * t / 2.4
        s["tf"]["sx"] = float(s["tf"]["sx"]) * max(0.04, abs(math.cos(a)))
        s["t3d"]["light_angle"] = float(s["t3d"].get("light_angle", 120.0)) + 40 * math.sin(a)
    if "sweep" in fx:                                    # vệt sáng chạy qua mỗi 2.5 s
        s["t3d"]["sweep"] = max(float(s["t3d"].get("sweep") or 0), 0.85)
        s["t3d"]["sweep_pos"] = ((t % 2.5) / 1.3)
    if "neon_on" in fx:
        f = _neon_flicker(t)
        s["tf"]["opacity"] = float(s["tf"]["opacity"]) * (0.15 + 0.85 * f)
        g = s["t3d"].setdefault("glow", {})
        g["amount"] = float(g.get("amount", 0.0) or 0.6) * f
    if "sparkle" in fx:                                  # lấp lánh: vị trí sao đổi mỗi 0.25 s
        s["t3d"]["sparkle"] = max(float(s["t3d"].get("sparkle") or 0), 0.7)
        s["t3d"]["seed"] = int(s["t3d"].get("seed", 7)) + int(t * 4)
    return s


# ------------------------------------------------------------------ ảnh 1 khung + chuỗi ảnh xuất video
def frame_image(c: dict, t: float, W: int, H: int, scale: float = 1.0, base=None):
    """Ảnh cuối của 1 khung (xoay + trong suốt) và góc trên-trái (px khung * scale).
    base = (ảnh RGBA đã vẽ, px chữ khi vẽ) để chỉ co giãn khi chất liệu không đổi (nhanh)."""
    from PIL import Image
    from . import text3d_clip as TC
    s = state_at(c, t)
    tf = s["tf"]
    sx, sy = max(0.01, float(tf["sx"])), max(0.01, float(tf["sy"]))
    if base is not None:                                 # base = (ảnh vẽ ở px0, sx = sy = 1) -> chỉ co giãn
        img0, px0 = base
        k = float(tf["h"]) * H * scale / max(1.0, px0)
        img = img0.resize((max(1, round(img0.width * k * sx)), max(1, round(img0.height * k * sy))), Image.LANCZOS)
    else:
        img = TC.base_image(s, W, H, scale)
    rot = float(tf["rot"]) % 360
    if abs(rot) > 1e-3:
        img = img.rotate(-rot, resample=Image.BICUBIC, expand=True)
    op = max(0.0, min(1.0, float(tf["opacity"])))
    if op < 0.999:
        img = img.copy()
        img.putalpha(img.getchannel("A").point(lambda v: int(v * op)))
    cx, cy = float(tf["x"]) * W * scale, float(tf["y"]) * H * scale
    return img, (int(round(cx - img.width / 2)), int(round(cy - img.height / 2)))


def _key(obj) -> str:
    return hashlib.sha1(json.dumps(obj, sort_keys=True, ensure_ascii=False, default=str).encode("utf-8")).hexdigest()[:16]


def export_sequence(c: dict, W: int, H: int, fps: int, cache_dir: Path | None = None) -> tuple[str, int, int, int]:
    """Chuỗi PNG (cùng cỡ = hộp bao mọi khung) cho clip có chuyển động. Trả (mẫu tên %05d, x0, y0, số khung).
    Cache theo thông số: xem trước / xuất lại không vẽ lại."""
    from PIL import Image
    from . import text3d as T3
    from . import text3d_clip as TC
    from .util import home_dir
    from . import project as P
    n = max(1, int(round(P.clip_duration(c) * fps)))
    k = _key([c.get("t3d"), c.get("stk"), TC._stk_path(c), c.get("tf"), c.get("kf"), c.get("fx"), W, H, fps, n,
              T3.VERSION])
    d = (Path(cache_dir) if cache_dir else home_dir() / "cache" / "text3d") / f"seq_{k}"
    done = d / "done.json"
    if done.exists():
        info = json.loads(done.read_text(encoding="utf-8"))
        return str(d / "f_%05d.png"), info["x0"], info["y0"], info["n"]
    d.mkdir(parents=True, exist_ok=True)
    base = None
    if not material_animated(c):                         # chỉ biến đổi: vẽ chất liệu 1 lần ở cỡ lớn nhất rồi co giãn
        tfs = [state_at(c, i / fps)["tf"] for i in range(0, n, max(1, n // 30))] + [TC.tf_of(c)]
        hmax = max(float(t["h"]) * max(float(t["sx"]), float(t["sy"])) for t in tfs)
        px0 = max(8, int(round(hmax * H)))
        base = (TC.sticker_image(c["stk"], px0) if TC.is_sticker(c) else T3.render(c["t3d"], size=px0), px0)
    frames = []
    for i in range(n):
        img, (x0, y0) = frame_image(c, i / fps, W, H, 1.0, base)
        frames.append((img, x0, y0))
    X0 = min(f[1] for f in frames)
    Y0 = min(f[2] for f in frames)
    X1 = max(f[1] + f[0].width for f in frames)
    Y1 = max(f[2] + f[0].height for f in frames)
    for i, (img, x0, y0) in enumerate(frames):
        cv = Image.new("RGBA", (X1 - X0, Y1 - Y0), (0, 0, 0, 0))
        cv.alpha_composite(img, (x0 - X0, y0 - Y0))
        cv.save(d / f"f_{i:05d}.png", compress_level=1)
    done.write_text(json.dumps({"x0": X0, "y0": Y0, "n": n}), encoding="utf-8")
    return str(d / "f_%05d.png"), X0, Y0, n
