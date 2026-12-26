"""Tham chiếu cho Open Design: ảnh mẫu và video mẫu.
Agent của Open Design đọc được ẢNH nhưng không xem được video → video được chuyển thành: các khung hình chính
(theo cảnh cắt, có mốc thời gian), 1 ảnh tổng hợp (contact sheet) và số đo nhịp dựng (thời lượng, số cảnh,
độ dài cảnh, BPM) bằng bộ đo có sẵn của KLACUT (reference.measure). Mọi thứ chép vào <việc>/refs/ (không sửa file
gốc của người dùng)."""
from __future__ import annotations

import json
import shutil
from pathlib import Path

from ..util import find_binary, run

IMAGE_OK = {".png", ".jpg", ".jpeg", ".webp", ".gif"}          # agent đọc trực tiếp
IMAGE_CONVERT = {".bmp", ".tif", ".tiff", ".heic", ".heif", ".avif"}
VIDEO_EXT = {".mp4", ".mov", ".m4v", ".mkv", ".webm", ".avi", ".wmv", ".flv", ".mts", ".ts"}
MAX_IMAGES, MAX_VIDEOS, MAX_FRAMES = 8, 3, 8


def _ffmpeg(*args) -> None:
    r = run([find_binary("ffmpeg"), "-hide_banner", "-loglevel", "error", "-y", *map(str, args)], check=False)
    if r.returncode != 0:
        err = r.stderr.decode("utf-8", "replace") if isinstance(r.stderr, bytes) else str(r.stderr)
        raise RuntimeError(f"FFmpeg lỗi khi xử lý tham chiếu: {err[-400:]}")


def check(images: list[str] | None, videos: list[str] | None) -> tuple[list[Path], list[Path]]:
    imgs = [Path(p) for p in (images or []) if str(p).strip()]
    vids = [Path(p) for p in (videos or []) if str(p).strip()]
    if len(imgs) > MAX_IMAGES:
        raise ValueError(f"Tối đa {MAX_IMAGES} ảnh tham chiếu (đang có {len(imgs)})")
    if len(vids) > MAX_VIDEOS:
        raise ValueError(f"Tối đa {MAX_VIDEOS} video tham chiếu (đang có {len(vids)})")
    for p in imgs + vids:
        if not p.is_file():
            raise FileNotFoundError(f"Không thấy file tham chiếu: {p}")
    for p in imgs:
        if p.suffix.lower() not in IMAGE_OK | IMAGE_CONVERT:
            raise ValueError(f"Không nhận định dạng ảnh {p.suffix}: {p.name}")
    for p in vids:
        if p.suffix.lower() not in VIDEO_EXT:
            raise ValueError(f"Không nhận định dạng video {p.suffix}: {p.name}")
    return imgs, vids


def _frame_times(facts: dict, n: int = MAX_FRAMES) -> list[float]:
    """Mốc khung hình chính: nhiều cảnh thì 1 khung / cảnh (rải đều nếu quá n cảnh); ít cảnh thì rải đều n khung
    trên cả video (thấy được chuyển động trong cảnh) và bảo đảm cảnh nào cũng có ít nhất 1 khung."""
    dur = float(facts["duration"])
    bounds = [0.0] + [float(c) for c in facts.get("cuts") or []] + [dur]
    shots = [(a, b) for a, b in zip(bounds, bounds[1:]) if b - a > 0.05]
    if len(shots) >= n:
        step = len(shots) / n
        return [round((a + b) / 2, 2) for a, b in (shots[int(i * step)] for i in range(n))]
    k = max(1, min(n, int(dur / 0.5)))
    times = [dur * (i + 0.5) / k for i in range(k)]
    for a, b in shots:                                   # cảnh ngắn lọt giữa 2 mốc → thêm giữa cảnh
        if not any(a <= t < b for t in times):
            times.append((a + b) / 2)
    times = sorted(times)
    while len(times) > n:                                # bỏ mốc sát nhau nhất, giữ đủ n
        i = min(range(1, len(times)), key=lambda j: times[j] - times[j - 1])
        times.pop(i)
    return [round(t, 2) for t in times]


def prepare(job_dir: Path, images: list[str] | None, videos: list[str] | None) -> dict:
    """Chép/chuẩn bị tham chiếu vào job_dir/refs. Trả về mô tả (đường dẫn tương đối với job_dir)."""
    from .. import reference
    imgs, vids = check(images, videos)
    out = {"images": [], "videos": []}
    if not imgs and not vids:
        return out
    base = job_dir / "refs"
    for i, p in enumerate(imgs, 1):
        d = base / "images"
        d.mkdir(parents=True, exist_ok=True)
        if p.suffix.lower() in IMAGE_OK:
            dst = d / f"ref{i:02d}{p.suffix.lower()}"
            shutil.copy2(p, dst)
        else:
            dst = d / f"ref{i:02d}.png"
            _ffmpeg("-i", p, "-frames:v", "1", dst)
        out["images"].append({"file": dst.relative_to(job_dir).as_posix(), "source": p.name})
    for i, p in enumerate(vids, 1):
        d = base / f"video{i:02d}"
        (d / "frames").mkdir(parents=True, exist_ok=True)
        facts = reference.measure(str(p), d)                 # số đo nhịp dựng + sheet.jpg
        frames = []
        for k, t in enumerate(_frame_times(facts), 1):
            f = d / "frames" / f"f{k:02d}_{t:06.2f}s.jpg"
            _ffmpeg("-ss", f"{t:.2f}", "-i", p, "-frames:v", "1", "-vf", "scale='min(720,iw)':-2", "-q:v", "3", f)
            if f.is_file():
                frames.append({"file": f.relative_to(job_dir).as_posix(), "t": t})
        if not frames:
            raise RuntimeError(f"Không trích được khung hình từ video tham chiếu {p.name}")
        keep = {k: facts.get(k) for k in ("duration", "width", "height", "fps", "aspect", "shots", "shot_avg",
                                          "shot_min", "cuts_per_min", "bpm", "cuts_on_beat") if facts.get(k) is not None}
        keep["cuts"] = (facts.get("cuts") or [])[:60]
        (d / "facts.json").write_text(json.dumps(keep, ensure_ascii=False, indent=1), encoding="utf-8")
        sheet = d / "sheet.jpg"
        out["videos"].append({"dir": d.relative_to(job_dir).as_posix(), "source": p.name, "facts": keep,
                              "frames": frames,
                              "sheet": sheet.relative_to(job_dir).as_posix() if sheet.is_file() else None})
    return out


def prompt_lines(refs: dict, note: str = "") -> list[str]:
    if not refs or not (refs.get("images") or refs.get("videos")):
        return []
    lines = ["", "REFERENCES (style references provided by the user — read these files before designing):"]
    note = " ".join((note or "").split())
    if note:
        lines.append(f"What to take from the references (user's words, Vietnamese): {note}")
    if refs.get("images"):
        lines.append("Reference images: " + ", ".join(f"`{x['file']}`" for x in refs["images"]) +
                     ". Match their look: color palette, layout/composition, typography style, graphic elements.")
    for v in refs.get("videos") or []:
        f = v["facts"]
        pace = f"{f.get('duration')} s, {f.get('shots')} shots, average shot {f.get('shot_avg')} s"
        if f.get("bpm"):
            pace += f", music ~{f['bpm']} BPM"
        frames = ", ".join(f"`{x['file']}` ({x['t']:.2f}s)" for x in v["frames"])
        lines.append(f"Reference video `{v['source']}` ({pace}). It is given as key frames in time order: {frames}"
                     + (f"; contact sheet `{v['sheet']}`" if v.get("sheet") else "")
                     + f"; measurements `{v['dir']}/facts.json`. Follow its motion style, pacing, transitions, "
                     "text animation and visual rhythm (infer motion from the frame sequence).")
    lines.append("Use references for STYLE ONLY: do not copy their logos, brand names, watermarks, people, or text; "
                 "all on-screen text must come from the brief above.")
    return lines
