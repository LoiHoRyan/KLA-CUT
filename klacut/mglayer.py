"""Ảnh RIÊNG của 1 mẫu đồ họa (RGBA, nền trong suốt) tại 1 thời điểm — để khung Chương trình kéo / xoay / phóng to
mẫu theo thời gian thực mà không phải dựng lại video (đợt 2).

Dựng bằng ĐÚNG libass như khi xuất (mẫu ở trạng thái gốc: tf đơn vị, z = 0), 2 lần trên nền đen và nền trắng
-> tách độ trong suốt chính xác (alpha = 1 - (trắng - đen)). Trả thêm khung chứa (pixel khung dự án)."""
from __future__ import annotations

import hashlib
import json
import tempfile
from pathlib import Path

from . import project as P

_CACHE: dict[str, dict] = {}
_MAX = 24


def steady_time(c: dict, t: float) -> float:
    """Thời điểm để chụp mẫu: đúng đầu phát, nhưng tránh lúc mẫu vừa nảy ra (0.6 s đầu) hay sắp tắt."""
    a, b = float(c["start"]), P.clip_end(c)
    t = round(float(t) * 5) / 5.0                         # bước 0.2 s: tua timeline không dựng lại liên tục
    return max(a + min(0.6, (b - a) * 0.5), min(t, b - 0.05))


def key(proj: dict, c: dict, t: float, scale: float) -> str:
    spec = {k: v for k, v in (c.get("mg") or {}).items() if k not in ("tf", "z")}
    st = proj["settings"]
    raw = json.dumps([spec, c.get("text"), float(c["duration"]), round(steady_time(c, t) - float(c["start"]), 2),
                      st["width"], st["height"], round(scale, 3)], sort_keys=True, ensure_ascii=False)
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:16]


def render(proj: dict, cid: str, t: float, scale: float = 0.5) -> dict:
    """{'rgba': bytes (w*h*4), 'w', 'h', 'scale', 'bbox': (x0, y0, x1, y1) px khung dự án | None, 'key'}"""
    import numpy as np
    from .subtitles import build_ass
    from .util import find_binary, run
    _t, c = P.find_clip(proj, cid)
    k = key(proj, c, t, scale)
    if k in _CACHE:
        return _CACHE[k]
    W, H = int(proj["settings"]["width"]), int(proj["settings"]["height"])
    w, h = max(2, int(round(W * scale / 2)) * 2), max(2, int(round(H * scale / 2)) * 2)
    q = P.new_project("layer", w, h)
    cc = P.deep(c)
    spec = cc.setdefault("mg", {})
    spec.pop("tf", None)
    spec.pop("z", None)
    ts = steady_time(c, t)
    cc["start"] = float(c["start"]) - ts + 0.5           # chụp ở giây 0.5 của tệp tạm
    # mẫu tính theo khung cạnh ngắn -> dựng ở khung thu nhỏ cho ra đúng tỷ lệ
    q["tracks"] = [{"id": "T1", "kind": "text", "name": "TEXT", "clips": [cc]}]
    with tempfile.TemporaryDirectory(prefix="klacut_mglayer_") as d:
        (Path(d) / "a.ass").write_text(build_ass(q), encoding="utf-8")
        imgs = []
        for bg in ("black", "white"):
            o = Path(d) / f"{bg}.raw"
            run([find_binary("ffmpeg"), "-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi", "-i",
                 f"color=c={bg}:s={w}x{h}:d=1", "-ss", "0.5", "-vf", "ass=a.ass", "-frames:v", "1",
                 "-f", "rawvideo", "-pix_fmt", "rgb24", str(o)], cwd=d)
            imgs.append(np.fromfile(o, dtype=np.uint8).reshape(h, w, 3).astype(np.float32))
    blk, wht = imgs
    alpha = np.clip(255.0 - (wht - blk).mean(axis=2), 0, 255)
    a1 = np.maximum(alpha, 1e-3)[..., None] / 255.0
    rgb = np.clip(blk / a1, 0, 255)
    rgba = np.dstack([rgb, alpha]).astype(np.uint8)
    ys, xs = np.nonzero(alpha > 24)
    bbox = None
    if len(xs):
        f = W / w
        bbox = (float(xs.min()) * f, float(ys.min()) * f, float(xs.max() + 1) * f, float(ys.max() + 1) * f)
    r = {"rgba": rgba.tobytes(), "w": w, "h": h, "scale": w / W, "bbox": bbox, "key": k}
    if len(_CACHE) >= _MAX:
        _CACHE.pop(next(iter(_CACHE)))
    _CACHE[k] = r
    return r
