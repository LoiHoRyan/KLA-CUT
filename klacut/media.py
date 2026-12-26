"""Doc thong tin media bang ffprobe."""
from __future__ import annotations

import json
from fractions import Fraction
from pathlib import Path

from .util import find_binary, run

IMAGE_CODECS = {"mjpeg", "png", "webp", "bmp", "tiff", "gif", "jpeg2000", "ppm"}


def _fps(s: str | None) -> float:
    if not s or s == "0/0":
        return 0.0
    try:
        return float(Fraction(s))
    except Exception:
        return 0.0


def probe(path: str | Path) -> dict:
    path = str(Path(path).expanduser().resolve())
    if not Path(path).exists():
        raise FileNotFoundError(f"Khong thay file: {path}")
    p = run([find_binary("ffprobe"), "-v", "error", "-print_format", "json",
             "-show_streams", "-show_format", path])
    data = json.loads(p.stdout.decode("utf-8", "replace"))
    streams = data.get("streams", [])
    fmt = data.get("format", {})
    v = next((s for s in streams if s.get("codec_type") == "video"
              and not (s.get("disposition") or {}).get("attached_pic")), None)
    a = next((s for s in streams if s.get("codec_type") == "audio"), None)
    info: dict = {"path": path, "name": Path(path).name,
                  "duration": float(fmt.get("duration") or (v or a or {}).get("duration") or 0.0),
                  "has_audio": a is not None, "sample_rate": int((a or {}).get("sample_rate") or 0)}
    if v:
        rot = 0
        for sd in v.get("side_data_list", []) or []:
            if "rotation" in sd:
                rot = int(round(float(sd["rotation"]))) % 360
        rot = rot or int((v.get("tags") or {}).get("rotate", 0) or 0)
        w, h = int(v.get("width", 0)), int(v.get("height", 0))
        if rot in (90, 270):
            w, h = h, w
        is_img = v.get("codec_name") in IMAGE_CODECS and (
            "image" in (fmt.get("format_name") or "") or float(fmt.get("duration") or 0) < 0.5 or v.get("nb_frames") in ("1", None))
        info.update(kind="image" if is_img else "video", width=w, height=h,
                    fps=_fps(v.get("avg_frame_rate")) or _fps(v.get("r_frame_rate")) or 30.0,
                    rotation=rot, vcodec=v.get("codec_name"))
        if is_img:
            info["duration"] = 5.0
            info["has_audio"] = False
    else:
        info.update(kind="audio", width=0, height=0, fps=0.0, rotation=0, vcodec=None)
    return info
