"""Âm thanh + kiểm tra chất lượng từng câu thu (chỉ numpy/FFmpeg, chạy CPU).

Mọi câu lưu chuẩn: WAV PCM 16-bit, 48 kHz, mono. Kiểm:
  vỡ tiếng (clipping), đỉnh, ồn nền & SNR, khoảng lặng đầu/cuối, ngắt quãng dài giữa câu, mức giọng so với cả bộ,
  độ dài, tốc độ nói (âm tiết/giây), lệch DC, trùng lặp (cùng file / gần giống câu khác).
Ngưỡng và mức độ nghiêm trọng: xem quality.py (quality.T).
"""
from __future__ import annotations

import hashlib
import io
import subprocess
import wave

import numpy as np

from ..util import find_binary
from . import vi_text

SR = 48000
QC_VERSION = 5          # tăng khi đổi luật kiểm tra -> hồ sơ cũ được chấm lại khi mở
_NOWIN = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def pcm_to_wav(pcm: np.ndarray, sr: int = SR) -> bytes:
    b = io.BytesIO()
    with wave.open(b, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes(np.asarray(pcm, dtype=np.int16).tobytes())
    return b.getvalue()


def wav_to_pcm(data: bytes) -> tuple[np.ndarray, int]:
    with wave.open(io.BytesIO(data), "rb") as w:
        if w.getsampwidth() != 2 or w.getnchannels() != 1:
            raise ValueError("WAV phải là PCM 16-bit mono")
        return np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16).copy(), w.getframerate()


def decode_any(path: str) -> np.ndarray:
    """File bất kỳ (WAV/MP3/M4A/FLAC…) -> PCM 16-bit 48 kHz mono qua FFmpeg."""
    p = subprocess.run([find_binary("ffmpeg"), "-v", "error", "-i", path, "-vn", "-ac", "1", "-ar", str(SR),
                        "-f", "s16le", "-"], capture_output=True, creationflags=_NOWIN)
    if p.returncode != 0 or not p.stdout:
        raise ValueError("Không đọc được âm thanh: " + p.stderr.decode("utf-8", "replace")[-300:])
    return np.frombuffer(p.stdout, dtype=np.int16).copy()


def sha256(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def frames_db(x: np.ndarray, sr: int = SR, win: float = 0.02) -> np.ndarray:
    n = int(sr * win)
    m = len(x) // n
    if m == 0:
        return np.array([-120.0])
    f = x[: m * n].astype(np.float64).reshape(m, n) / 32768.0
    return 20 * np.log10(np.sqrt((f * f).mean(1)) + 1e-9)


def fingerprint(x: np.ndarray) -> list[float]:
    """Đường bao năng lượng 64 điểm (để dò bản ghi gần giống nhau)."""
    e = frames_db(x)
    idx = np.linspace(0, len(e) - 1, 64)
    return [round(float(v), 2) for v in np.interp(idx, np.arange(len(e)), e)]


def analyze(pcm: np.ndarray, text: str = "", sr: int = SR) -> dict:
    x = pcm.astype(np.float64) / 32768.0
    dur = len(x) / sr
    e = frames_db(pcm, sr)
    noise = float(np.percentile(e, 10))
    # ngưỡng có tiếng chỉ tương đối (nền + 12 dB, và trong 45 dB dưới khung to nhất) -> số đo không đổi khi đổi gain
    active = e > max(noise + 12.0, float(e.max()) - 45.0)
    idx = np.where(active)[0]
    win = 0.02
    if idx.size:
        lead, trail = float(idx[0] * win), float(dur - (idx[-1] + 1) * win)
        speech = float(np.median(e[active]))
        gaps = np.diff(idx) * win
        longest_pause = float(gaps.max() - win) if gaps.size else 0.0
        voiced = float(idx.size * win)
    else:
        lead, trail, speech, longest_pause, voiced = dur, 0.0, -120.0, 0.0, 0.0
    clipped = int((np.abs(pcm.astype(np.int32)) >= 32700).sum())
    peak = float(20 * np.log10(np.abs(x).max() + 1e-9)) if x.size else -120.0
    sylls = sum(1 for w in vi_text.words(text) if w) if text else 0
    span = max(1e-3, dur - lead - trail)
    m = {"duration": round(dur, 3), "peak_dbfs": round(peak, 2), "clipped_samples": clipped,
         "clip_ratio": round(clipped / max(1, len(pcm)), 6), "noise_floor_db": round(noise, 1),
         "speech_level_db": round(speech, 1), "snr_db": round(speech - noise, 1), "lead_silence": round(lead, 3),
         "trail_silence": round(trail, 3), "longest_pause": round(longest_pause, 3), "voiced_seconds": round(voiced, 3),
         "speech_rate_sps": round(float(sylls / span), 2) if sylls and voiced >= 0.3 else None, "dc_offset": round(float(x.mean()), 4) if x.size else 0,
         "trim": [round(float(max(0.0, lead - 0.15)), 3), round(float(min(dur, dur - trail + 0.2)), 3)]}
    from .quality import stability
    m.update(stability(e, active))
    return m


def verdict(m: dict, ref=None, asr: dict | None = None) -> dict:
    """Kết luận 1 bản thu (xem quality.assess). ref: tham chiếu bộ dữ liệu (dict) hoặc mức giọng trung vị (số, kiểu cũ)."""
    from .quality import assess
    if isinstance(ref, (int, float)):
        ref = {"speech_level_db": float(ref), "noise_floor_db": m["noise_floor_db"]}
    return assess(m, ref, asr)


def convert_capture(buf: bytes, sr: int, channels: int, kind: str) -> np.ndarray:
    """Âm thanh thu từ mic (định dạng thiết bị) -> int16 mono 48 kHz. kind: int16 | int32 | float32 | uint8."""
    dt = {"int16": np.int16, "int32": np.int32, "float32": np.float32, "uint8": np.uint8}[kind]
    x = np.frombuffer(buf[: len(buf) - len(buf) % (np.dtype(dt).itemsize * max(1, channels))], dtype=dt)
    x = x.astype(np.float64)
    if kind == "int16":
        x /= 32768.0
    elif kind == "int32":
        x /= 2147483648.0
    elif kind == "uint8":
        x = (x - 128.0) / 128.0
    if channels > 1:
        x = x.reshape(-1, channels).mean(axis=1)
    if sr != SR and len(x):
        from math import gcd
        try:
            from scipy.signal import resample_poly
            g = gcd(int(sr), SR)
            x = resample_poly(x, SR // g, int(sr) // g)
        except Exception:
            n = int(round(len(x) * SR / sr))
            x = np.interp(np.linspace(0, len(x) - 1, n), np.arange(len(x)), x)
    return (np.clip(x, -1.0, 32767 / 32768) * 32768.0).astype(np.int16)
