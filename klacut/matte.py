"""Tách người khỏi nền (alpha matte) bằng Robust Video Matting (RVM, giấy phép GPL-3.0 của tác giả PeterL1n),
chạy qua onnxruntime: GPU NVIDIA (onnxruntime-gpu) nếu có, không thì CPU.

Kết quả là 1 video thang xám (trắng = người, đen = nền) cùng số khung hình với video gốc,
lưu trong assets/matte/ của dự án và dùng lại cho: thay nền, chữ sau người, viền sáng quanh người.
"""
from __future__ import annotations

import hashlib
import subprocess
import time
import urllib.request
from pathlib import Path

import numpy as np

from .util import CREATE_NO_WINDOW, find_binary, home_dir

MODEL_URL = "https://github.com/PeterL1n/RobustVideoMatting/releases/download/v1.0.0/rvm_mobilenetv3_fp32.onnx"
MODEL_NAME = "rvm_mobilenetv3_fp32.onnx"


def ensure_model() -> Path:
    d = home_dir() / "models"
    d.mkdir(parents=True, exist_ok=True)
    f = d / MODEL_NAME
    if f.exists() and f.stat().st_size > 1_000_000:
        return f
    tmp = f.with_suffix(".part")
    try:
        urllib.request.urlretrieve(MODEL_URL, tmp)
    except Exception as e:
        raise RuntimeError(f"Không tải được model tách người ({e}). Tải tay:\n{MODEL_URL}\nrồi đặt vào {d}") from e
    tmp.replace(f)
    return f


def _session():
    try:
        import onnxruntime as ort
    except ImportError as e:
        raise RuntimeError("Chưa cài onnxruntime. Card NVIDIA:  .venv\\Scripts\\python.exe -m pip install onnxruntime-gpu\n"
                           "(không có GPU: pip install onnxruntime)") from e
    try:                                        # thư viện CUDA cài bằng pip (nvidia-cublas/cudnn) trên Windows
        from .transcribe import _add_nvidia_dll_dirs
        _add_nvidia_dll_dirs()
    except Exception:
        pass
    avail = ort.get_available_providers()
    prov = [p for p in ("CUDAExecutionProvider", "DmlExecutionProvider") if p in avail] + ["CPUExecutionProvider"]
    so = ort.SessionOptions()
    so.log_severity_level = 3
    sess = ort.InferenceSession(str(ensure_model()), sess_options=so, providers=prov)
    return sess, sess.get_providers()[0]


def _even(v: float) -> int:
    return max(2, int(round(v / 2)) * 2)


def create(path: str, out_dir: Path, width: int, height: int, fps: float, duration: float,
           max_side: int = 768, progress=None) -> dict:
    """Tạo matte cho cả file. width/height = kích thước hiển thị (đã xoay) của video gốc."""
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    key = hashlib.md5(f"{path}|{Path(path).stat().st_size}|{max_side}|v1".encode()).hexdigest()[:10]
    out = out_dir / f"{Path(path).stem}_{key}_matte.mp4"
    if out.exists() and out.stat().st_size > 1000:
        return {"path": str(out), "cached": True}
    sess, provider = _session()
    k = min(1.0, max_side / max(width, height))
    pw, ph = _even(width * k), _even(height * k)
    ratio = float(min(1.0, 512 / max(pw, ph)))          # RVM chạy nội bộ ở ~512px, tinh chỉnh ở kích thước pw x ph
    fps = fps or 30.0
    ff = find_binary("ffmpeg")
    rd = subprocess.Popen([ff, "-v", "error", "-i", path, "-an", "-vf", f"scale={pw}:{ph}", "-fps_mode", "passthrough",
                           "-pix_fmt", "rgb24", "-f", "rawvideo", "-"], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                          creationflags=CREATE_NO_WINDOW)
    tmp = out.with_suffix(".part.mp4")
    wr = subprocess.Popen([ff, "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "gray", "-s", f"{pw}x{ph}", "-r", f"{fps:.5f}",
                           "-i", "-", "-c:v", "libx264", "-preset", "fast", "-crf", "14", "-pix_fmt", "yuv420p", str(tmp)],
                          stdin=subprocess.PIPE, stderr=subprocess.PIPE, creationflags=CREATE_NO_WINDOW)
    rec = [np.zeros((1, 1, 1, 1), np.float32)] * 4
    dr = np.array([ratio], np.float32)
    n, t0 = 0, time.time()
    total = max(1, int(duration * fps))
    fsize = pw * ph * 3
    try:
        while True:
            buf = rd.stdout.read(fsize)
            if len(buf) < fsize:
                break
            src = np.frombuffer(buf, np.uint8).reshape(ph, pw, 3).transpose(2, 0, 1)[None].astype(np.float32) / 255.0
            fgr, pha, *rec = sess.run(None, {"src": src, "r1i": rec[0], "r2i": rec[1], "r3i": rec[2], "r4i": rec[3],
                                             "downsample_ratio": dr})
            a = (np.clip(pha[0, 0], 0, 1) * 255).astype(np.uint8)
            wr.stdin.write(a.tobytes())
            n += 1
            if progress and n % 10 == 0:
                progress(min(0.99, n / total))
    finally:
        rd.stdout.close()
        rd.wait()
        wr.stdin.close()
        err = wr.stderr.read().decode("utf-8", "replace")
        wr.stderr.close()
        rc = wr.wait()
    if rc != 0 or n == 0:
        raise RuntimeError(f"Tạo matte lỗi: {err[-400:]}")
    tmp.replace(out)
    sec = time.time() - t0
    return {"path": str(out), "frames": n, "size": f"{pw}x{ph}", "provider": provider,
            "seconds": round(sec, 1), "fps": round(n / max(sec, 1e-3), 1)}
