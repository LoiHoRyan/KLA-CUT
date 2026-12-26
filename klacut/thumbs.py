"""Ảnh thu nhỏ (thumbnail) và dạng sóng âm (waveform) cho media, lưu đệm trong ~/.klacut/cache."""
from __future__ import annotations

import hashlib
from pathlib import Path

import numpy as np

from .util import find_binary, home_dir, run


def _key(path: str, extra: str = "") -> str:
    p = Path(path)
    st = p.stat()
    return hashlib.md5(f"{p.resolve()}|{st.st_size}|{int(st.st_mtime)}|{extra}".encode()).hexdigest()[:16]


def strip(path: str, duration: float, kind: str, height: int = 64) -> list[Path]:
    """Dãy ảnh nhỏ dọc theo video (1 ảnh mỗi ~2 giây, 4-60 ảnh); ảnh tĩnh -> 1 ảnh."""
    d = home_dir() / "cache" / "thumbs" / _key(path, f"h{height}")
    files = sorted(d.glob("t_*.jpg"))
    if files:
        return files
    d.mkdir(parents=True, exist_ok=True)
    ff = find_binary("ffmpeg")
    if kind == "image":
        run([ff, "-v", "error", "-y", "-i", path, "-vf", f"scale=-2:{height}", "-frames:v", "1", str(d / "t_000.jpg")])
    else:
        n = int(max(4, min(60, duration / 2)))
        rate = n / max(duration, 0.1)
        run([ff, "-v", "error", "-y", "-i", path, "-an", "-vf", f"fps={rate:.5f},scale=-2:{height}", "-frames:v", str(n),
             "-q:v", "5", str(d / "t_%03d.jpg")])
    return sorted(d.glob("t_*.jpg"))


def waveform(path: str, hop: float = 0.025) -> np.ndarray:
    """Đỉnh biên độ 0..1 mỗi `hop` giây."""
    from .analysis import read_pcm
    f = home_dir() / "cache" / "waves" / (_key(path, f"w{hop}") + ".npy")
    if f.exists():
        return np.load(f)
    f.parent.mkdir(parents=True, exist_ok=True)
    sr = 8000
    x = np.abs(read_pcm(path, sr=sr))
    n = max(1, int(len(x) / (sr * hop)))
    step = int(sr * hop)
    full = min(n, len(x) // step) if step else 0                 # tính bằng numpy (vòng lặp Python giữ GIL -> giật UI)
    peaks = np.zeros(n, np.float32)
    if full:
        peaks[:full] = x[: full * step].reshape(full, step).max(axis=1)
    m = float(np.percentile(peaks, 99)) if len(peaks) else 1.0
    peaks = np.clip(peaks / max(m, 1e-4), 0, 1)
    np.save(f, peaks)
    return peaks
