"""Tách giọng (vocals) khỏi nhạc nền bằng Spleeter 2-stem chạy qua sherpa-onnx (CPU, không cần GPU).

Cần:  pip install sherpa-onnx
Model (~300 MB) tự tải 1 lần từ GitHub k2-fsa/sherpa-onnx về ~/.klacut/models/.
"""
from __future__ import annotations

import gc
import hashlib
import sys
import tarfile
import urllib.request
import wave
from pathlib import Path

import numpy as np

from .util import find_binary, home_dir, run

MODEL_URL = ("https://github.com/k2-fsa/sherpa-onnx/releases/download/source-separation-models/"
             "sherpa-onnx-spleeter-2stems-fp16.tar.bz2")
MODEL_DIR = "sherpa-onnx-spleeter-2stems-fp16"
SR = 44100


def ensure_model() -> Path:
    root = home_dir() / "models"
    d = root / MODEL_DIR
    if (d / "vocals.fp16.onnx").exists():
        return d
    root.mkdir(parents=True, exist_ok=True)
    tmp = root / (MODEL_DIR + ".tar.bz2.part")
    try:
        urllib.request.urlretrieve(MODEL_URL, tmp)
    except Exception as e:
        raise RuntimeError(f"Không tải được model tách giọng ({e}). Tải tay file:\n{MODEL_URL}\n"
                           f"rồi giải nén vào {root}") from e
    with tarfile.open(tmp, "r:bz2") as tf:
        tf.extractall(root)
    tmp.unlink(missing_ok=True)
    if not (d / "vocals.fp16.onnx").exists():
        raise RuntimeError(f"Giải nén model xong nhưng không thấy {d / 'vocals.fp16.onnx'}")
    return d


def _read_stereo(path: str) -> np.ndarray:
    p = run([find_binary("ffmpeg"), "-v", "error", "-i", path, "-vn", "-ac", "2", "-ar", str(SR), "-f", "f32le", "-"])
    x = np.frombuffer(p.stdout, dtype=np.float32)
    return x.reshape(-1, 2).T.copy()                   # (2, N)


def _write_wav(path: Path, y: np.ndarray) -> None:
    y = np.clip(y.T, -1, 1)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(2)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes((y * 32767).astype(np.int16).tobytes())


def separate(path: str, out_dir: Path, progress=None) -> tuple[Path, Path]:
    """Trả về (vocals.wav, accompaniment.wav), cùng độ dài và cùng mốc thời gian với file gốc."""
    try:
        import sherpa_onnx as so
    except ImportError as e:
        if getattr(sys, "frozen", False):
            raise RuntimeError("Bản cài KLACUT này thiếu thành phần tách giọng (sherpa-onnx). "
                               "Hãy cài bản mới nhất hoặc liên hệ hỗ trợ.") from e
        raise RuntimeError("Chưa cài sherpa-onnx. Chạy:  .venv\\Scripts\\python.exe -m pip install sherpa-onnx") from e
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    key = hashlib.md5(f"{path}|{Path(path).stat().st_size}".encode()).hexdigest()[:10]
    fv, fa = out_dir / f"{Path(path).stem}_{key}_vocals.wav", out_dir / f"{Path(path).stem}_{key}_music.wav"
    if fv.exists() and fa.exists():
        return fv, fa
    d = ensure_model()
    cfg = so.OfflineSourceSeparationConfig(model=so.OfflineSourceSeparationModelConfig(
        spleeter=so.OfflineSourceSeparationSpleeterModelConfig(vocals=str(d / "vocals.fp16.onnx"),
                                                               accompaniment=str(d / "accompaniment.fp16.onnx")),
        num_threads=2))
    sep = so.OfflineSourceSeparation(cfg)
    y = _read_stereo(path)
    N = y.shape[1]
    CH, OV = 30 * SR, 2 * SR                           # từng đoạn 30 s (cả file một lần dễ hết RAM)
    voc = np.zeros((2, N), np.float32)
    acc = np.zeros((2, N), np.float32)
    pos = 0
    while pos < N:
        a, b = max(0, pos - OV), min(N, pos + CH + OV)
        out = sep.process(sample_rate=SR, samples=np.ascontiguousarray(y[:, a:b]))
        v = np.array(out.stems[0].data, dtype=np.float32).reshape(2, -1)
        m = np.array(out.stems[1].data, dtype=np.float32).reshape(2, -1)
        s = pos - a
        L = min(min(CH, N - pos), v.shape[1] - s)
        voc[:, pos:pos + L] = v[:, s:s + L]
        acc[:, pos:pos + L] = m[:, s:s + L]
        pos += CH
        if progress:
            progress(min(1.0, pos / N))
        del out
        gc.collect()
    _write_wav(fv, voc)
    _write_wav(fa, acc)
    return fv, fa
