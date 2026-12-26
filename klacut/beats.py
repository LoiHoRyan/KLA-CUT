"""Bắt nhịp (beat) bài nhạc: BPM, vị trí từng beat, phách mạnh (downbeat) — chỉ dùng numpy.

Cách làm: đường onset từ spectral flux (log-phổ) -> ước lượng tempo bằng tự tương quan có ưu tiên quanh
120 BPM -> dò beat bằng quy hoạch động (Ellis 2007) để bám theo cả khi tempo lệch nhẹ -> chọn pha phách
mạnh theo năng lượng dải trầm (kick).
"""
from __future__ import annotations

import numpy as np

from .analysis import read_pcm

SR = 22050
N_FFT = 2048
HOP = 512


def _frames(x: np.ndarray) -> np.ndarray:
    if len(x) < N_FFT:
        x = np.pad(x, (0, N_FFT - len(x)))
    n = 1 + (len(x) - N_FFT) // HOP
    idx = np.arange(N_FFT)[None, :] + HOP * np.arange(n)[:, None]
    return x[idx] * np.hanning(N_FFT)[None, :]


def onset_envelope(x: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Trả về (onset toàn dải, onset dải trầm < 150 Hz), mỗi khung = HOP mẫu."""
    spec = np.abs(np.fft.rfft(_frames(x), axis=1))
    logs = np.log1p(spec * 100.0)
    flux = np.maximum(0.0, np.diff(logs, axis=0, prepend=logs[:1]))
    freqs = np.fft.rfftfreq(N_FFT, 1.0 / SR)
    full = flux[:, freqs < 4000].sum(axis=1)       # bỏ dải rất cao (hi-hat nhịp lẻ hay làm lệch pha)
    low = flux[:, freqs < 150].sum(axis=1)

    def norm(e):
        e = e - np.convolve(e, np.ones(16) / 16, mode="same")       # bỏ nền chậm
        e = np.maximum(e, 0)
        sd = e.std() or 1.0
        return e / sd
    full, low = norm(full), norm(low)
    return full + low, low                           # ưu tiên kick/trống trầm để bám đúng phách


def estimate_tempo(env: np.ndarray, lo: float = 70, hi: float = 180, prior: float = 120) -> float:
    fps = SR / HOP
    e = env - env.mean()
    ac = np.correlate(e, e, mode="full")[len(e) - 1:]
    lags = np.arange(len(ac))
    bpm = np.where(lags > 0, 60.0 * fps / np.maximum(lags, 1), 0)
    ok = (bpm >= lo) & (bpm <= hi)
    w = np.exp(-0.5 * (np.log2(np.maximum(bpm, 1e-6) / prior) / 0.9) ** 2)
    sc = np.where(ok, ac * w, -np.inf)
    k = int(np.argmax(sc))
    if 1 <= k < len(ac) - 1 and np.isfinite(sc[k - 1]) and np.isfinite(sc[k + 1]):      # nội suy parabol
        a, b, c = ac[k - 1], ac[k], ac[k + 1]
        d = 0.5 * (a - c) / (a - 2 * b + c) if (a - 2 * b + c) != 0 else 0.0
        k = k + float(np.clip(d, -0.5, 0.5))
    return 60.0 * fps / k


def track_beats(env: np.ndarray, bpm: float, tightness: float = 100.0) -> np.ndarray:
    fps = SR / HOP
    period = 60.0 * fps / bpm
    n = len(env)
    score = env.astype(np.float64).copy()
    back = np.full(n, -1, dtype=np.int64)
    lo, hi = int(round(period / 2)), int(round(period * 2))
    offs = np.arange(lo, hi + 1)
    pen = -tightness * (np.log(offs / period)) ** 2
    for t in range(lo, n):
        prev = t - offs
        valid = prev >= 0
        if not valid.any():
            continue
        cand = score[prev[valid]] + pen[valid]
        j = int(np.argmax(cand))
        if cand[j] > 0:
            score[t] = env[t] + cand[j]
            back[t] = prev[valid][j]
    # điểm kết: beat cuối nằm trong 1 chu kỳ cuối, điểm cao nhất
    tail = max(0, n - int(period) - 1)
    t = tail + int(np.argmax(score[tail:]))
    beats = []
    while t >= 0:
        beats.append(t)
        t = back[t]
    return np.array(beats[::-1], dtype=np.int64)


def _trim_weak(fr: np.ndarray, env: np.ndarray) -> np.ndarray:
    """Bỏ beat 'ma' ở đầu/cuối (đoạn im lặng, intro chưa có trống)."""
    if len(fr) < 8:
        return fr
    v = env[np.clip(fr, 0, len(env) - 1)]
    thr = 0.25 * float(np.median(v))
    a, b = 0, len(fr)
    while a < b - 4 and v[a] < thr:
        a += 1
    while b > a + 4 and v[b - 1] < thr:
        b -= 1
    return fr[a:b]


def analyze(path: str, start: float = 0.0, end: float | None = None, bpm_hint: float | None = None) -> dict:
    x = read_pcm(path, start, end, sr=SR)
    if len(x) < SR * 2:
        raise RuntimeError("Đoạn nhạc quá ngắn để bắt nhịp (cần ≥ 2 giây)")
    env, low = onset_envelope(x)
    bpm = estimate_tempo(env, prior=float(bpm_hint) if bpm_hint else 120.0,
                         lo=float(bpm_hint) * 0.8 if bpm_hint else 70, hi=float(bpm_hint) * 1.2 if bpm_hint else 180)
    fr = _trim_weak(track_beats(env, bpm), env)
    fps = SR / HOP
    times = (fr * HOP + N_FFT / 2) / SR + 0.023      # thời điểm = tâm cửa sổ + bù độ trễ đỉnh flux (đo thực nghiệm)
    # phách mạnh: chọn pha (0..3) có tổng năng lượng dải trầm lớn nhất
    best, phase = -1.0, 0
    for ph in range(4):
        sel = fr[ph::4]
        v = float(low[np.clip(sel, 0, len(low) - 1)].sum()) if len(sel) else 0.0
        if v > best:
            best, phase = v, ph
    # độ tin cậy: onset tại beat so với trung bình
    conf = float(env[np.clip(fr, 0, len(env) - 1)].mean() / (env.mean() + 1e-9)) if len(fr) else 0.0
    if len(times) > 3:                               # hồi quy tuyến tính -> BPM chính xác hơn lượng tử khung
        k = np.arange(len(times))
        slope = float(np.polyfit(k, times, 1)[0])
        if slope > 0:
            bpm = 60.0 / slope
    beats = [round(start + float(t), 3) for t in times]
    return {"bpm": round(bpm, 1), "beats": beats, "downbeats": beats[phase::4],
            "confidence": round(conf, 2), "start": start, "end": end}
