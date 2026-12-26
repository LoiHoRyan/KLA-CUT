"""Chữ / đồ họa / phụ đề -> 1 video nền trong suốt (ProRes 4444 + alpha), cùng kích thước & độ dài timeline.
libass không ghi kênh alpha, nên dựng 2 lần (nền đen + nền trắng) rồi tách alpha bằng hiệu ảnh (difference matting):
alpha = 1 - |trắng - đen|; màu = đen / alpha (unpremultiply)."""
from __future__ import annotations

import subprocess
import tempfile
from pathlib import Path

from .. import project as P
from ..subtitles import build_ass, to_srt
from ..util import CREATE_NO_WINDOW, find_binary


def text_project(proj: dict) -> dict:
    """Bản sao dự án chỉ còn phần chữ (bỏ track chữ đang ẩn)."""
    p = P.deep(proj)
    p["tracks"] = [t for t in p["tracks"] if t["kind"] == "text" and not t.get("hidden")]
    return p


def render_overlay(proj: dict, out: str | Path, duration: float) -> dict:
    out = Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    st = proj["settings"]
    W, H, fps = int(st["width"]), int(st["height"]), int(st["fps"])
    d = f"{max(duration, 0.1):.3f}"
    graph = ("[0]format=rgb24,ass=t.ass:fontsdir=fonts,split[b1][b2];[1]format=rgb24,ass=t.ass:fontsdir=fonts[w];"
             "[w][b1]blend=all_mode=difference,format=gray,negate[al];"
             "[b2][al]alphamerge,unpremultiply=inplace=1,format=yuva444p10le[o]")
    with tempfile.TemporaryDirectory(prefix="klacut_ovl_") as tmp:
        txt = build_ass(text_project(proj))
        (Path(tmp) / "t.ass").write_text(txt, encoding="utf-8")
        (Path(tmp) / "fonts").mkdir(exist_ok=True)
        from ..fonts import stage
        stage(Path(tmp), txt)
        cmd = [find_binary("ffmpeg"), "-hide_banner", "-y", "-nostats", "-loglevel", "error",
               "-f", "lavfi", "-i", f"color=c=black:s={W}x{H}:r={fps}:d={d}",
               "-f", "lavfi", "-i", f"color=c=white:s={W}x{H}:r={fps}:d={d}",
               "-filter_complex", graph, "-map", "[o]", "-c:v", "prores_ks", "-profile:v", "4444",
               "-pix_fmt", "yuva444p10le", "-alpha_bits", "16", "-vendor", "apl0", "-t", d, str(out)]
        r = subprocess.run(cmd, cwd=tmp, capture_output=True, text=True, encoding="utf-8", errors="replace",
                           creationflags=CREATE_NO_WINDOW)
        if r.returncode != 0 or not out.is_file():
            raise RuntimeError("Dựng lớp chữ trong suốt lỗi: " + (r.stderr or "")[-800:])
    return {"path": str(out), "width": W, "height": H, "fps": fps, "duration": float(d),
            "bytes": out.stat().st_size}


def write_srt(proj: dict, out: str | Path) -> dict | None:
    items = proj["captions"]["items"]
    if not items:
        return None
    out = Path(out)
    out.write_text(to_srt(items), encoding="utf-8")
    return {"path": str(out), "count": len(items)}
