"""Chụp khung hình (nút máy ảnh trên khung Chương trình / khung Nguồn, kiểu Export Frame của Premiere).

- Chương trình: khung tại đầu phát dựng bằng CHÍNH bộ dựng xuất video, đủ độ phân giải dự án (chữ, phụ đề, hiệu ứng,
  bộ lọc, lớp trên / dưới, con mắt) — y như khung đó trong video xuất.
- Nguồn: khung gốc của file tại vị trí đang xem, đúng độ phân giải gốc.
Ảnh PNG lưu vào <dự án>/anh_chup/, KHÔNG ghi đè ảnh cũ (trùng tên thì thêm _2, _3…)."""
from __future__ import annotations

import re
from pathlib import Path

from . import project as P
from .util import find_binary, run

FOLDER = "anh_chup"


def _tc(t: float, fps: float) -> str:
    t = max(0.0, float(t))
    f = int(round((t - int(t)) * fps))
    s = int(t)
    if f >= fps:
        s, f = s + 1, 0
    return f"{s // 3600:02d}-{s // 60 % 60:02d}-{s % 60:02d}-{f:02d}"


def _safe(name: str) -> str:
    name = re.sub(r'[\\/:*?"<>|]+', "_", name).strip(" ._") or "khung"
    return name[:60]


def unique_path(folder: Path, base: str) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    p = folder / f"{base}.png"
    i = 2
    while p.exists():
        p = folder / f"{base}_{i}.png"
        i += 1
    return p


def program_frame(proj: dict, t: float, proj_dir: str | Path, name: str | None = None) -> dict:
    """Khung timeline tại t, đủ độ phân giải dự án, dựng như khi xuất video."""
    from .preview import render_still
    fps = float(proj["settings"].get("fps") or 30)
    D = P.timeline_duration(proj)
    if D <= 0 or float(t) >= D - 1e-3:
        raise RuntimeError("Đầu phát đang ở ngoài video (không có hình để chụp)")
    out = unique_path(Path(proj_dir) / FOLDER, f"{_safe(name or proj.get('name') or 'chuong_trinh')}_{_tc(t, fps)}")
    r = render_still(proj, float(t), out, scale=1.0, crf=1)   # gần như không nén: ảnh nét như xuất
    st = proj["settings"]
    return {"path": str(out), "t": float(t), "width": int(st["width"]), "height": int(st["height"]),
            "empty": bool(r.get("empty"))}


def source_frame(media: dict, t: float, proj_dir: str | Path) -> dict:
    """Khung gốc của file nguồn tại t (giây trong file), độ phân giải gốc."""
    if media.get("kind") != "video":
        raise RuntimeError("Chỉ chụp được khung từ video")
    fps = float(media.get("fps") or 30)
    dur = float(media.get("duration") or 0)
    t = max(0.0, min(float(t), max(0.0, dur - 1.0 / fps)))
    base = _safe(Path(media.get("name") or media["path"]).stem)
    out = unique_path(Path(proj_dir) / FOLDER, f"{base}_{_tc(t, fps)}")
    run([find_binary("ffmpeg"), "-hide_banner", "-loglevel", "error", "-ss", f"{t:.3f}", "-i", str(media["path"]),
         "-frames:v", "1", "-an", str(out)])
    if not out.is_file():
        raise RuntimeError("FFmpeg không ra được ảnh tại vị trí này")
    return {"path": str(out), "t": t}
