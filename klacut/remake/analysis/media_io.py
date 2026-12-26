"""Đọc video an toàn cho phân tích: ffprobe chi tiết + lấy mẫu khung hình theo luồng (không nạp cả video).

Mốc thời gian lấy từ PTS THẬT của khung gốc (select + showinfo, -copyts) nên đúng cả với video VFR.
Mọi thời gian trả về = PTS - start_time (khớp với trình phát / timeline).
"""
from __future__ import annotations

import json
import re
import subprocess
import threading
from fractions import Fraction

import numpy as np

from ...util import find_binary

_NOWIN = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def _frac(s) -> float:
    try:
        f = Fraction(str(s))
        return float(f) if f.denominator else 0.0
    except Exception:
        return 0.0


def probe(path: str) -> dict:
    out = subprocess.run([find_binary("ffprobe"), "-v", "error", "-show_format", "-show_streams", "-of", "json", path],
                         capture_output=True, creationflags=_NOWIN)
    if out.returncode != 0:
        raise RuntimeError("ffprobe lỗi: " + out.stderr.decode("utf-8", "replace")[-400:])
    j = json.loads(out.stdout.decode("utf-8", "replace") or "{}")
    fmt = j.get("format") or {}
    v = next((s for s in j.get("streams", []) if s.get("codec_type") == "video"
              and not (s.get("disposition") or {}).get("attached_pic")), None)
    a = next((s for s in j.get("streams", []) if s.get("codec_type") == "audio"), None)
    if v is None:
        raise RuntimeError("File không có luồng hình")
    rot = 0
    for sd in v.get("side_data_list") or []:
        if "rotation" in sd:
            rot = int(round(float(sd["rotation"])))
    if not rot and (v.get("tags") or {}).get("rotate"):
        rot = -int((v["tags"])["rotate"])
    rot = ((rot % 360) + 360) % 360
    w, h = int(v.get("width") or 0), int(v.get("height") or 0)
    dw, dh = (h, w) if rot in (90, 270) else (w, h)
    r_fps, avg_fps = _frac(v.get("r_frame_rate")), _frac(v.get("avg_frame_rate"))
    start = float(fmt.get("start_time") or v.get("start_time") or 0.0)
    dur = float(fmt.get("duration") or v.get("duration") or 0.0)
    return {
        "path": path, "duration": round(dur, 3), "start_time": round(start, 6), "size_bytes": int(fmt.get("size") or 0),
        "container": fmt.get("format_name"), "bit_rate": int(fmt.get("bit_rate") or 0),
        "video": {"codec": v.get("codec_name"), "width": w, "height": h, "display_width": dw, "display_height": dh,
                  "rotation": rot, "pix_fmt": v.get("pix_fmt"), "r_frame_rate": v.get("r_frame_rate"),
                  "avg_frame_rate": v.get("avg_frame_rate"), "fps": round(avg_fps or r_fps, 3),
                  "time_base": v.get("time_base"), "nb_frames": int(v.get("nb_frames") or 0),
                  "vfr": bool(r_fps and avg_fps and abs(r_fps - avg_fps) / r_fps > 0.01),
                  "color": {k: v.get(k) for k in ("color_space", "color_transfer", "color_primaries") if v.get(k)}},
        "audio": ({"codec": a.get("codec_name"), "sample_rate": int(a.get("sample_rate") or 0),
                   "channels": int(a.get("channels") or 0)} if a else None),
    }


def sample_size(dw: int, dh: int, long_side: int = 640) -> tuple[int, int]:
    s = min(1.0, long_side / max(dw, dh, 1))
    return max(2, int(round(dw * s / 2)) * 2), max(2, int(round(dh * s / 2)) * 2)


class FrameStream:
    """Khung hình BGR (uint8, HxWx3) lấy mẫu ~fps khung/giây trong [start, end), kèm PTS thật.

    Dùng: for t, frame in FrameStream(...): ...   — luôn gọi close() (hoặc dùng with) để dừng ffmpeg.
    """

    def __init__(self, path: str, info: dict, fps: float = 4.0, start: float = 0.0, end: float | None = None,
                 long_side: int = 640):
        self.info = info
        self.w, self.h = sample_size(info["video"]["display_width"], info["video"]["display_height"], long_side)
        self.t0 = float(info.get("start_time") or 0.0)
        self.start, self.end = max(0.0, start), end
        self.fps = fps
        fq = max(0.1, float(fps))           # chọn khung ĐẦU TIÊN của mỗi ô lưới 1/fps giây (giữ PTS gốc)
        vf = (f"select='isnan(prev_selected_t)+gt(floor(t*{fq:.4f})\\,floor(prev_selected_t*{fq:.4f}))',"
              f"scale={self.w}:{self.h}:flags=area,showinfo")
        cmd = [find_binary("ffmpeg"), "-hide_banner", "-nostats", "-copyts"]
        if start > 0:
            cmd += ["-ss", f"{start:.3f}"]
        cmd += ["-i", path]
        if end is not None:
            cmd += ["-to", f"{self.t0 + end:.3f}"]
        cmd += ["-an", "-sn", "-vf", vf, "-fps_mode", "passthrough", "-pix_fmt", "bgr24", "-f", "rawvideo", "pipe:1"]
        self.cmd = cmd
        self.proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, stdin=subprocess.DEVNULL,
                                     creationflags=_NOWIN, bufsize=self.w * self.h * 3 * 2)
        self._pts: list[float] = []
        self._cv = threading.Condition()
        self._err_tail: list[str] = []
        self._eof_err = False
        self._th = threading.Thread(target=self._read_err, daemon=True)
        self._th.start()

    def _read_err(self):
        rx = re.compile(r"pts_time:\s*(-?[\d.]+)")
        for raw in self.proc.stderr:
            line = raw.decode("utf-8", "replace")
            m = rx.search(line) if "Parsed_showinfo" in line else None
            with self._cv:
                if m:
                    self._pts.append(float(m.group(1)))
                else:
                    self._err_tail = (self._err_tail + [line.strip()])[-12:]
                self._cv.notify_all()
        with self._cv:
            self._eof_err = True
            self._cv.notify_all()

    def __iter__(self):
        n = self.w * self.h * 3
        i = 0
        while True:
            buf = self.proc.stdout.read(n)
            if not buf or len(buf) < n:
                break
            with self._cv:
                while len(self._pts) <= i and not self._eof_err:
                    self._cv.wait(timeout=5)
                pts = self._pts[i] if i < len(self._pts) else None
            if pts is None:        # không đọc được PTS (hiếm) -> ước lượng, ghi rõ trong dữ liệu
                pts = self.t0 + self.start + i / self.fps
            frame = np.frombuffer(buf, np.uint8).reshape(self.h, self.w, 3)
            yield round(pts - self.t0, 4), frame
            i += 1
        self.proc.wait()
        if self.proc.returncode not in (0, None) and i == 0:
            raise RuntimeError("FFmpeg không đọc được khung hình: " + " | ".join(self._err_tail[-4:]))

    def close(self):
        if self.proc.poll() is None:
            self.proc.kill()
        try:
            self.proc.wait(timeout=5)
        except Exception:
            pass
        for f in (self.proc.stdout, self.proc.stderr):
            try:
                f.close()
            except Exception:
                pass
        self._th.join(timeout=2)

    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.close()


def scene_cuts(path: str, threshold: float = 0.32, stop=None) -> list[dict]:
    """Điểm cắt cảnh (FFmpeg scene score trên ảnh 192px) kèm điểm số -> [{'t', 'score'}] (t tính từ start_time)."""
    cmd = [find_binary("ffmpeg"), "-hide_banner", "-nostats", "-i", path, "-an", "-sn",
           "-vf", f"scale=192:-2,select='gt(scene,{threshold})',metadata=print,showinfo", "-f", "null", "-"]
    p = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, stdin=subprocess.DEVNULL,
                         creationflags=_NOWIN)
    cuts, score = [], None
    try:
        for raw in p.stderr:
            line = raw.decode("utf-8", "replace")
            m = re.search(r"lavfi\.scene_score=([\d.]+)", line)
            if m:
                score = float(m.group(1))
            m = re.search(r"pts_time:\s*([\d.]+)", line)
            if m and "Parsed_showinfo" in line:
                cuts.append({"t": round(float(m.group(1)), 4), "score": round(score or 0.0, 3)})
                score = None
            if stop is not None and stop():
                p.kill()
                break
        p.wait()
    finally:
        if p.poll() is None:
            p.kill()
            p.wait()
        p.stderr.close()
    return cuts
