"""Phan tich media: im lang, canh, chuyen dong, va phat hien pha cau (rally).

Phat hien rally cau long dua tren tieng 'pop' cua cau cham vot: day la cac xung
ngan, sac (nang luong cao tan), lap lai deu. Ta bat cac xung do roi gom thanh
tung pha cau khi khoang cach giua cac cu danh < max_gap giay.
"""
from __future__ import annotations

import re
import tempfile
from pathlib import Path

import numpy as np

from .util import find_binary, run


# ------------------------------------------------------------------ audio
def read_pcm(path: str, start: float = 0.0, end: float | None = None, sr: int = 16000) -> np.ndarray:
    cmd = [find_binary("ffmpeg"), "-v", "error"]
    if start > 0:
        cmd += ["-ss", f"{start:.3f}"]
    if end is not None:
        cmd += ["-t", f"{max(0.0, end - start):.3f}"]
    cmd += ["-i", path, "-vn", "-ac", "1", "-ar", str(sr), "-f", "s16le", "-"]
    p = run(cmd)
    return np.frombuffer(p.stdout, dtype=np.int16).astype(np.float32) / 32768.0


def detect_hits(x: np.ndarray, sr: int = 16000, ratio: float = 4.0, min_gap: float = 0.12,
                floor: float = 0.002) -> tuple[np.ndarray, np.ndarray]:
    """Tra ve (thoi_diem_giay, do_manh) cua cac xung 'pop'."""
    if len(x) < sr // 10:
        return np.array([]), np.array([])
    hop = max(1, int(sr * 0.005))                       # khung 5 ms
    hp = np.empty_like(x)
    hp[0] = 0.0
    hp[1:] = x[1:] - 0.95 * x[:-1]                      # loc thong cao: nhan manh tieng sac
    n = len(hp) // hop
    env = np.sqrt((hp[: n * hop].reshape(n, hop) ** 2).mean(axis=1))
    # nen (baseline) = trung vi theo khoi 0.5 s, noi suy + lam muot
    blk = 100
    nb = max(1, n // blk)
    med = np.array([np.median(env[i * blk:(i + 1) * blk]) if i < nb - 1 else np.median(env[i * blk:])
                    for i in range(nb)])
    centers = (np.arange(nb) * blk + blk / 2).clip(0, n - 1)
    base = np.interp(np.arange(n), centers, med)
    k = 5
    if len(base) > k:
        base = np.convolve(np.pad(base, (k // 2, k // 2), mode="edge"), np.ones(k) / k, mode="valid")
    base = np.maximum(base, floor)
    w = 8                                               # cuc dai trong +-40 ms
    padded = np.pad(env, (w, w), mode="constant")
    local_max = np.lib.stride_tricks.sliding_window_view(padded, 2 * w + 1).max(axis=1)
    cand = np.where((env >= local_max) & (env > base * ratio) & (env > floor * 3))[0]
    keep: list[int] = []
    gap_frames = int(min_gap / 0.005)
    for i in cand:
        if keep and i - keep[-1] < gap_frames:
            if env[i] > env[keep[-1]]:
                keep[-1] = int(i)
            continue
        keep.append(int(i))
    keep_arr = np.array(keep, dtype=int)
    return keep_arr * 0.005 + 0.0025, (env[keep_arr] / base[keep_arr]) if len(keep_arr) else np.array([])


def group_rallies(times: np.ndarray, strengths: np.ndarray, *, max_gap: float = 2.8, min_hits: int = 4,
                  pre: float = 1.0, post: float = 1.5, duration: float | None = None,
                  offset: float = 0.0) -> list[dict]:
    segs: list[dict] = []
    if len(times) == 0:
        return segs
    groups: list[list[int]] = [[0]]
    for i in range(1, len(times)):
        if times[i] - times[i - 1] <= max_gap:
            groups[-1].append(i)
        else:
            groups.append([i])
    for g in groups:
        if len(g) < min_hits:
            continue
        first, last = float(times[g[0]]), float(times[g[-1]])
        s = max(0.0, first - pre)
        e = last + post
        if duration is not None:
            e = min(duration, e)
        span = max(last - first, 0.01)
        segs.append({"start": round(offset + s, 3), "end": round(offset + e, 3),
                     "hits": len(g), "hits_per_sec": round(len(g) / span, 2),
                     "strength": round(float(np.mean(strengths[g])), 1)})
    return segs


# ------------------------------------------------------------------ motion
def motion_curve(path: str, start: float = 0.0, end: float | None = None, fps: int = 4,
                 w: int = 64, h: int = 64) -> tuple[np.ndarray, np.ndarray]:
    cmd = [find_binary("ffmpeg"), "-v", "error"]
    if start > 0:
        cmd += ["-ss", f"{start:.3f}"]
    if end is not None:
        cmd += ["-t", f"{max(0.0, end - start):.3f}"]
    cmd += ["-i", path, "-an", "-vf", f"fps={fps},scale={w}:{h},format=gray", "-f", "rawvideo", "-"]
    p = run(cmd)
    frames = np.frombuffer(p.stdout, dtype=np.uint8)
    n = len(frames) // (w * h)
    if n < 2:
        return np.array([]), np.array([])
    frames = frames[: n * w * h].reshape(n, h, w).astype(np.float32)
    d = np.abs(np.diff(frames, axis=0)).mean(axis=(1, 2))
    t = start + (np.arange(len(d)) + 1) / fps
    return t, d


def find_rallies(path: str, *, start: float = 0.0, end: float | None = None, duration: float | None = None,
                 sensitivity: float = 4.0, max_gap: float = 2.8, min_hits: int = 4,
                 pre: float = 1.0, post: float = 1.5, use_motion: bool = True) -> dict:
    x = read_pcm(path, start, end)
    times, strengths = detect_hits(x, ratio=sensitivity)
    segs = group_rallies(times, strengths, max_gap=max_gap, min_hits=min_hits, pre=pre, post=post,
                         duration=(end - start) if end is not None else (duration - start if duration else None),
                         offset=start)
    if use_motion and segs:
        try:
            mt, md = motion_curve(path, start, end)
            if len(md):
                glob = float(np.median(md)) + 1e-6
                for s in segs:
                    m = md[(mt >= s["start"]) & (mt <= s["end"])]
                    s["motion"] = round(float(m.mean() / glob), 2) if len(m) else 0.0
        except Exception:
            pass
    for s in segs:
        s["score"] = round(s["hits"] * (1 + 0.25 * min(s.get("motion", 1.0), 3.0)) , 1)
    return {"segments": segs, "total_hits": int(len(times)),
            "hit_times": [round(start + float(t), 2) for t in times[:400]]}


# ------------------------------------------------------------------ silence / scenes
def silences(path: str, start: float = 0.0, end: float | None = None, noise_db: float = -35.0,
             min_silence: float = 0.4) -> list[dict]:
    cmd = [find_binary("ffmpeg"), "-hide_banner", "-nostats"]
    if start > 0:
        cmd += ["-ss", f"{start:.3f}"]
    if end is not None:
        cmd += ["-t", f"{max(0.0, end - start):.3f}"]
    cmd += ["-i", path, "-vn", "-af", f"silencedetect=noise={noise_db}dB:d={min_silence}", "-f", "null", "-"]
    err = run(cmd).stderr.decode("utf-8", "replace")
    out, cur = [], None
    for line in err.splitlines():
        m = re.search(r"silence_start: (-?[\d.]+)", line)
        if m:
            cur = max(0.0, float(m.group(1)))
        m = re.search(r"silence_end: (-?[\d.]+)", line)
        if m and cur is not None:
            out.append({"start": round(start + cur, 3), "end": round(start + float(m.group(1)), 3)})
            cur = None
    if cur is not None and end is not None:
        out.append({"start": round(start + cur, 3), "end": round(end, 3)})
    return out


def speech_ranges(path: str, start: float, end: float, noise_db: float = -35.0, min_silence: float = 0.5,
                  pad: float = 0.1, min_keep: float = 0.3) -> list[tuple[float, float]]:
    sil = silences(path, start, end, noise_db, min_silence)
    ranges, pos = [], start
    for s in sil:
        a, b = pos, s["start"] + pad
        if b - a >= min_keep:
            ranges.append((a, min(b, end)))
        pos = max(pos, s["end"] - pad)
    if end - pos >= min_keep:
        ranges.append((pos, end))
    return ranges


def scenes(path: str, threshold: float = 0.3, start: float = 0.0, end: float | None = None) -> list[float]:
    cmd = [find_binary("ffmpeg"), "-hide_banner", "-nostats"]
    if start > 0:
        cmd += ["-ss", f"{start:.3f}"]
    if end is not None:
        cmd += ["-t", f"{max(0.0, end - start):.3f}"]
    cmd += ["-i", path, "-an", "-vf", f"select='gt(scene,{threshold})',showinfo", "-f", "null", "-"]
    err = run(cmd).stderr.decode("utf-8", "replace")
    return [round(start + float(m.group(1)), 3) for m in re.finditer(r"pts_time:([\d.]+)", err)]


# ------------------------------------------------------------------ hinh anh
def frame_grab(path: str, t: float, out: str, width: int = 720) -> str:
    run([find_binary("ffmpeg"), "-v", "error", "-y", "-ss", f"{max(0.0, t):.3f}", "-i", path,
         "-frames:v", "1", "-vf", f"scale='min({width},iw)':-2", "-q:v", "3", out])
    return out


def contact_sheet(path: str, out: str, count: int = 12, start: float = 0.0, end: float | None = None,
                  duration: float | None = None, cols: int = 4, thumb_w: int = 360) -> dict:
    end = end if end is not None else duration
    if not end or end <= start:
        raise ValueError("Can biet khoang thoi gian (end/duration) de tao contact sheet")
    count = max(1, min(count, 48))
    rows = (count + cols - 1) // cols
    span = end - start
    times = [round(start + span * (i + 0.5) / count, 2) for i in range(count)]
    run([find_binary("ffmpeg"), "-v", "error", "-y", "-ss", f"{start:.3f}", "-t", f"{span:.3f}", "-i", path,
         "-an", "-vf", f"fps={count / span:.5f},scale={thumb_w}:-2,tile={cols}x{rows}",
         "-frames:v", "1", "-q:v", "3", out])
    return {"path": out, "cols": cols, "rows": rows, "times": times,
            "note": "Thu tu o: trai->phai, tren->duoi, khop voi mang 'times' (giay)."}
