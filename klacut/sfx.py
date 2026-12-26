"""Thư viện SFX tự tạo bằng numpy (không cần tải file, không vướng bản quyền).

Ngoài ra đọc thêm SFX của riêng bạn trong ~/.klacut/sfx/ hoặc <dự án>/sfx/ (wav/mp3/ogg/m4a/flac).
"""
from __future__ import annotations

import wave
from pathlib import Path

import numpy as np

from .util import home_dir

SR = 44100
AUDIO_EXT = {".wav", ".mp3", ".ogg", ".m4a", ".flac", ".aac"}

# name: (mô tả, giây từ đầu file tới "đỉnh" - điểm nên trùng với khoảnh khắc trên hình)
CATALOG = {
    "whoosh": ("Vút chuyển cảnh vừa (0.7s)", 0.45),
    "whoosh_fast": ("Vút nhanh, hợp cắt jump-cut / chữ trượt vào (0.35s)", 0.22),
    "swoosh_up": ("Vút đi lên, hợp tiêu đề/mục mới (0.6s)", 0.5),
    "swoosh_down": ("Vút đi xuống, hợp chữ biến mất (0.5s)", 0.1),
    "pop": ("Pop nhẹ khi chữ/biểu tượng hiện ra (0.18s)", 0.02),
    "bubble": ("Bong bóng pop cao, vui (0.2s)", 0.02),
    "click": ("Click UI, hợp bấm nút/hiện gạch đầu dòng (0.08s)", 0.0),
    "ding": ("Chuông ding sáng, hợp điểm cộng/đánh giá (1.2s)", 0.0),
    "notify": ("Thông báo 2 nốt (0.7s)", 0.0),
    "cash": ("Ka-ching, hợp nhắc giá/khuyến mãi (0.9s)", 0.0),
    "hit": ("Cú đập trầm, hợp tiêu đề mạnh/reveal (0.9s)", 0.02),
    "riser": ("Dâng lên hồi hộp trước reveal (2.0s)", 1.95),
    "shutter": ("Tiếng chụp ảnh (0.25s)", 0.0),
    "typing": ("Tiếng gõ phím (1.0s)", 0.0),
}


def _env(n: int, a: float, d: float, curve: float = 3.0) -> np.ndarray:
    """Envelope: attack a giây rồi tắt dần d giây."""
    t = np.arange(n) / SR
    att = np.clip(t / max(a, 1e-4), 0, 1)
    dec = np.exp(-curve * np.clip(t - a, 0, None) / max(d, 1e-4))
    return att * dec


def _noise(n: int, rng) -> np.ndarray:
    return rng.standard_normal(n)


def _lowpass_sweep(x: np.ndarray, f0: float, f1: float) -> np.ndarray:
    """Lọc thông thấp một cực, tần số cắt quét từ f0 → f1 (kiểu 'vút')."""
    n = len(x)
    fc = np.geomspace(f0, f1, n)
    a = 1 - np.exp(-2 * np.pi * fc / SR)
    y = np.empty(n)
    s = 0.0
    for i in range(n):
        s += a[i] * (x[i] - s)
        y[i] = s
    # lọc lần 2 cho dốc hơn
    s = 0.0
    for i in range(n):
        s += a[i] * (y[i] - s)
        y[i] = s
    return y


def _tone(f, n: int, phase: float = 0.0) -> np.ndarray:
    t = np.arange(n) / SR
    if np.isscalar(f):
        return np.sin(2 * np.pi * f * t + phase)
    return np.sin(2 * np.pi * np.cumsum(f) / SR + phase)


def _bell(freq: float, n: int, decay: float) -> np.ndarray:
    t = np.arange(n) / SR
    y = np.zeros(n)
    for k, (m, g) in enumerate([(1, 1.0), (2.01, 0.5), (3.02, 0.28), (4.17, 0.15)]):
        y += g * np.sin(2 * np.pi * freq * m * t) * np.exp(-t * (decay + k * 2.5))
    return y


def _whoosh(dur: float, peak: float, f0: float, f1: float, rng) -> np.ndarray:
    n = int(SR * dur)
    x = _lowpass_sweep(_noise(n, rng), f0, f1)
    t = np.arange(n) / SR
    env = np.exp(-0.5 * ((t - peak) / (dur * 0.22)) ** 2)
    return x * env


def synth(name: str) -> np.ndarray:
    rng = np.random.default_rng(sum(map(ord, name)))
    if name == "whoosh":
        y = _whoosh(0.7, 0.45, 300, 6500, rng)
    elif name == "whoosh_fast":
        y = _whoosh(0.35, 0.22, 500, 9000, rng)
    elif name == "swoosh_up":
        y = _whoosh(0.6, 0.5, 200, 8000, rng)
        y += 0.25 * _tone(np.linspace(300, 1400, int(SR * 0.6)), int(SR * 0.6)) * _env(int(SR * 0.6), 0.2, 0.3, 2)
    elif name == "swoosh_down":
        n = int(SR * 0.5)
        y = _lowpass_sweep(_noise(n, rng), 7000, 300) * _env(n, 0.01, 0.25, 3)
    elif name == "pop":
        n = int(SR * 0.18)
        f = np.geomspace(700, 160, n)
        y = _tone(f, n) * _env(n, 0.002, 0.06, 4) + 0.15 * _noise(n, rng) * _env(n, 0.0005, 0.01, 5)
    elif name == "bubble":
        n = int(SR * 0.2)
        f = np.geomspace(500, 1500, n)
        y = _tone(f, n) * _env(n, 0.003, 0.07, 4)
    elif name == "click":
        n = int(SR * 0.08)
        y = (_tone(1800, n) * 0.6 + _noise(n, rng) * 0.4) * _env(n, 0.0005, 0.012, 5)
    elif name == "ding":
        y = _bell(1568, int(SR * 1.2), 3.5)
    elif name == "notify":
        n = int(SR * 0.7)
        y = np.zeros(n)
        a = _bell(1175, int(SR * 0.5), 5)
        b = _bell(1568, int(SR * 0.5), 5)
        y[:len(a)] += a
        o = int(SR * 0.16)
        y[o:o + len(b)] += b
    elif name == "cash":
        n = int(SR * 0.9)
        y = np.zeros(n)
        a = _bell(988, int(SR * 0.35), 7)
        b = _bell(1319, int(SR * 0.8), 4.5)
        y[:len(a)] += a * 0.7
        o = int(SR * 0.09)
        y[o:o + len(b)] += b
        y += 0.12 * _lowpass_sweep(_noise(n, rng), 9000, 9000) * _env(n, 0.001, 0.06, 5)
    elif name == "hit":
        n = int(SR * 0.9)
        f = np.geomspace(120, 38, n)
        y = _tone(f, n) * _env(n, 0.002, 0.35, 3.5)
        y += 0.5 * _lowpass_sweep(_noise(n, rng), 3000, 200) * _env(n, 0.001, 0.12, 4)
    elif name == "riser":
        n = int(SR * 2.0)
        y = _lowpass_sweep(_noise(n, rng), 200, 9000) * np.linspace(0.05, 1, n) ** 2
        y += 0.2 * _tone(np.geomspace(150, 1200, n), n) * np.linspace(0, 1, n)
    elif name == "shutter":
        n = int(SR * 0.25)
        y = np.zeros(n)
        for off, g in ((0.0, 1.0), (0.09, 0.7)):
            m = int(SR * 0.06)
            i = int(off * SR)
            y[i:i + m] += g * (_noise(m, rng) * 0.6 + _tone(900, m) * 0.4) * _env(m, 0.0005, 0.012, 5)
    elif name == "typing":
        n = int(SR * 1.0)
        y = np.zeros(n)
        for off in (0.0, 0.11, 0.2, 0.34, 0.43, 0.58, 0.66, 0.8):
            m = int(SR * 0.05)
            i = int(off * SR)
            y[i:i + m] += (_noise(m, rng) * 0.5 + _tone(1200 + 300 * ((i * 7) % 3), m) * 0.5) * _env(m, 0.0003, 0.01, 5)
    else:
        raise KeyError(name)
    y = y - np.mean(y)
    y = y / (np.max(np.abs(y)) + 1e-9) * 0.8
    fade = min(len(y) // 4, int(SR * 0.01))
    if fade > 0:
        y[-fade:] *= np.linspace(1, 0, fade)
    return y


def sfx_dir() -> Path:
    d = home_dir() / "sfx_cache"
    d.mkdir(parents=True, exist_ok=True)
    return d


def ensure_builtin(name: str) -> Path:
    if name not in CATALOG:
        raise KeyError(name)
    f = sfx_dir() / f"{name}.wav"
    if not f.exists():
        y = (synth(name) * 32767).astype(np.int16)
        with wave.open(str(f), "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(SR)
            w.writeframes(y.tobytes())
    return f


def user_dirs(project_dir: Path | None = None) -> list[Path]:
    ds = [home_dir() / "sfx"]
    if project_dir:
        ds.append(Path(project_dir) / "sfx")
    return [d for d in ds if d.is_dir()]


def list_sfx(project_dir: Path | None = None) -> list[dict]:
    out = [{"name": n, "source": "builtin", "desc": d, "peak": p} for n, (d, p) in CATALOG.items()]
    for d in user_dirs(project_dir):
        for f in sorted(d.iterdir()):
            if f.suffix.lower() in AUDIO_EXT:
                out.append({"name": f.stem, "source": "user", "desc": str(f), "peak": 0.0})
    return out


_PEAKS: dict = {}


def peak_time(path: Path) -> float:
    """Thời điểm to nhất trong 2 giây đầu (để căn SFX lạ vào đúng khoảnh khắc)."""
    key = str(path)
    if key in _PEAKS:
        return _PEAKS[key]
    try:
        from .analysis import read_pcm
        x = np.abs(read_pcm(str(path), 0.0, 2.0, sr=8000))
        t = float(np.argmax(np.convolve(x, np.ones(40) / 40, mode="same"))) / 8000 if len(x) else 0.0
    except Exception:
        t = 0.0
    _PEAKS[key] = round(t, 3)
    return _PEAKS[key]


def resolve(name: str, project_dir: Path | None = None) -> tuple[Path, float]:
    """Trả về (đường dẫn file, giây tới đỉnh). Ưu tiên SFX của người dùng nếu trùng tên.
    'lib:<id>' = file trong thư viện SFX riêng (audiolib)."""
    if name.startswith("lib:"):
        from . import audiolib
        it = audiolib.get(name)
        if not it or not Path(it["path"]).exists():
            raise KeyError(f"Không thấy '{name}' trong thư viện (chạy audiolib_scan nếu đã đổi thư mục)")
        return Path(it["path"]), peak_time(Path(it["path"]))
    for d in user_dirs(project_dir):
        for f in d.iterdir():
            if f.stem.lower() == name.lower() and f.suffix.lower() in AUDIO_EXT:
                return f, 0.0
    key = name.lower()
    if key in CATALOG:
        return ensure_builtin(key), CATALOG[key][1]
    p = Path(name).expanduser()
    if p.exists():
        return p, 0.0
    names = [x["name"] for x in list_sfx(project_dir)]
    raise KeyError(f"Không có SFX '{name}'. Có: {names}")
