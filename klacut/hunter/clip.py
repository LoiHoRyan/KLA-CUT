"""CLIP (OpenAI ViT-B/16, bộ mã hóa ẢNH, ONNX — MIT) chạy trên máy: onnxruntime-gpu CUDA, thiếu CUDA / GPU đang bận
(khóa GPU chung của KLACUT) / lỗi CUDA -> CPU. Chỉ cần phần ảnh: so ảnh mẫu với ảnh xem trước / khung hình video.

Model: huggingface.co/Xenova/clip-vit-base-patch16 · onnx/vision_model.onnx (~345 MB, fp32) -> ~/.klacut/models/clip/.
Tải 1 lần, kiểm sha256 theo ETag LFS của Hugging Face, không tải lại."""
from __future__ import annotations

import gc
import hashlib
import json
import time
import urllib.request
from pathlib import Path

import numpy as np

REPO = "Xenova/clip-vit-base-patch16"
FILE = "onnx/vision_model.onnx"
URL = f"https://huggingface.co/{REPO}/resolve/main/{FILE}"
MODEL_ID = "clip-vit-b16-vision-onnx"
# sha256 (Git LFS oid) công bố trên trang tệp của Hugging Face — kiểm sau khi tải (ETag của CDN KHÔNG phải sha256 tệp)
SHA256 = "b5170b47c0ecc667c9af5b42ed460c341377706d1466d177798c65fe49ea1e6b"
MEAN = np.array([0.48145466, 0.4578275, 0.40821073], dtype=np.float32)
STD = np.array([0.26862954, 0.26130258, 0.27577711], dtype=np.float32)
SIZE = 224


def model_dir() -> Path:
    from ..util import home_dir
    return home_dir() / "models" / "clip"


def model_path() -> Path:
    return model_dir() / "vision_model.onnx"


def installed() -> bool:
    return (model_dir() / "model.json").exists() and model_path().exists()


def ensure_model(on_progress=None, cancel=None) -> Path:
    """Tải model nếu chưa có (đã được người dùng duyệt ở Phase B). Ghi model.json (nguồn, sha256, giấy phép)."""
    if installed():
        return model_path()
    say = on_progress or (lambda f, m: None)
    d = model_dir()
    d.mkdir(parents=True, exist_ok=True)
    part = d / "vision_model.onnx.part"
    req = urllib.request.Request(URL, headers={"User-Agent": "KLACUT-MediaHunter/1.0"})
    h = hashlib.sha256()
    with urllib.request.urlopen(req, timeout=60) as r:
        total = int(r.headers.get("Content-Length") or 0)
        got = 0
        with open(part, "wb") as f:
            while True:
                if cancel is not None and cancel.is_set():
                    f.close()
                    part.unlink(missing_ok=True)
                    raise RuntimeError("Đã hủy tải model CLIP")
                b = r.read(1 << 20)
                if not b:
                    break
                f.write(b)
                h.update(b)
                got += len(b)
                say(got / total if total else 0.0, f"Tải model CLIP {got / 1e6:.0f}/{total / 1e6:.0f} MB")
    digest = h.hexdigest()
    if digest != SHA256:
        part.unlink(missing_ok=True)
        raise RuntimeError(f"Model CLIP tải về sai checksum (sha256 {digest[:12]} ≠ {SHA256[:12]}) — thử lại")
    if total and got != total:
        part.unlink(missing_ok=True)
        raise RuntimeError(f"Model CLIP tải thiếu ({got}/{total} byte) — thử lại")
    part.replace(model_path())
    (d / "model.json").write_text(json.dumps({
        "id": MODEL_ID, "repo": REPO, "file": FILE, "url": URL, "sha256": digest, "bytes": got,
        "sha256_verified": True, "license": "MIT (OpenAI CLIP)", "downloaded": time.strftime("%Y-%m-%dT%H:%M:%S")},
        ensure_ascii=False, indent=1), encoding="utf-8")
    return model_path()


def preprocess(path) -> np.ndarray:
    """Như CLIPImageProcessor: cạnh ngắn 224 (bicubic) -> cắt giữa 224×224 -> chuẩn hóa. -> 3×224×224 float32.
    Nhận đường dẫn ảnh hoặc ảnh PIL (vùng cắt)."""
    from PIL import Image
    if isinstance(path, Image.Image):
        return _prep(path.convert("RGB"))
    with Image.open(path) as im:
        return _prep(im.convert("RGB"))


def _prep(im) -> np.ndarray:
    from PIL import Image
    if True:
        w, h = im.size
        s = SIZE / min(w, h)
        im = im.resize((max(SIZE, round(w * s)), max(SIZE, round(h * s))), Image.BICUBIC)
        w, h = im.size
        l, t = (w - SIZE) // 2, (h - SIZE) // 2
        im = im.crop((l, t, l + SIZE, t + SIZE))
        a = (np.asarray(im, dtype=np.float32) / 255.0 - MEAN) / STD
    return a.transpose(2, 0, 1)


class Encoder:
    """Một phiên ONNX cho cả lượt so khớp; giữ khóa GPU chung khi chạy CUDA; close() giải phóng VRAM ngay."""

    def __init__(self, prefer_gpu: bool = True, vram_limit_mb: int = 1536):
        import onnxruntime as ort
        try:
            from ..transcribe import _add_nvidia_dll_dirs
            _add_nvidia_dll_dirs()
        except Exception:
            pass
        self.lock, self.reason = None, ""
        if prefer_gpu and "CUDAExecutionProvider" in ort.get_available_providers():
            from ..remake.jobs import GpuLock
            lock = GpuLock("media_hunter_clip")
            if lock.acquire():
                self.lock = lock
            else:
                self.reason = f"GPU đang bận ({(lock.holder() or {}).get('owner', '?')}) -> chạy CPU"
        elif prefer_gpu:
            self.reason = "onnxruntime trên máy không có CUDA -> chạy CPU"
        so = ort.SessionOptions()
        so.log_severity_level = 3
        provs: list = ["CPUExecutionProvider"]
        if self.lock:
            provs.insert(0, ("CUDAExecutionProvider", {"device_id": 0, "gpu_mem_limit": int(vram_limit_mb) << 20,
                                                       "arena_extend_strategy": "kSameAsRequested"}))
        p = str(ensure_model())
        try:
            self.sess = ort.InferenceSession(p, sess_options=so, providers=provs)
        except Exception as e:
            self.reason = f"Không mở được CUDA ({str(e)[:120]}) -> chạy CPU"
            self.sess = ort.InferenceSession(p, sess_options=so, providers=["CPUExecutionProvider"])
        self.device = "cuda" if self.sess.get_providers()[0] == "CUDAExecutionProvider" else "cpu"
        if self.device == "cpu" and self.lock:
            self.lock.release()
            self.lock = None
        self.inp = self.sess.get_inputs()[0].name
        outs = [o.name for o in self.sess.get_outputs()]
        self.out = "image_embeds" if "image_embeds" in outs else ("pooler_output" if "pooler_output" in outs else outs[0])
        self.images = 0
        self.seconds = 0.0

    def embed(self, paths: list, batch: int = 16) -> np.ndarray:
        """-> N×D, đã chuẩn hóa L2 (tích vô hướng = cosine)."""
        vecs = []
        for i in range(0, len(paths), batch):
            x = np.stack([preprocess(p) for p in paths[i:i + batch]])
            t = time.perf_counter()
            y = self.sess.run([self.out], {self.inp: x})[0]
            self.seconds += time.perf_counter() - t
            if y.ndim == 3:                                # last_hidden_state -> lấy token CLS
                y = y[:, 0, :]
            vecs.append(y.astype(np.float32))
            self.images += len(x)
        v = np.concatenate(vecs) if vecs else np.zeros((0, 512), np.float32)
        return v / np.maximum(np.linalg.norm(v, axis=1, keepdims=True), 1e-9)

    def close(self):
        self.sess = None
        gc.collect()
        if self.lock:
            self.lock.release()
            self.lock = None

    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.close()
        return False
