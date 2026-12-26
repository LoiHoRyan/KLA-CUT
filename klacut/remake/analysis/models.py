"""Mô hình AI dùng cho Phase 2 (nhỏ, đã được duyệt): chỉ YOLOX-s ONNX ~35 MB.

KHÔNG tự tải mô hình nhiều GB. Whisper dùng mô hình đã có sẵn trong máy (local_files_only) — nếu chưa có thì
bước nhận dạng giọng nói báo 'not_run', không tự tải.
"""
from __future__ import annotations

import hashlib
import json
import urllib.request
from pathlib import Path

from ...util import home_dir

YOLOX_S = {
    "id": "yolox_s",
    "file": "yolox_s.onnx",
    "url": "https://github.com/Megvii-BaseDetection/YOLOX/releases/download/0.1.1rc0/yolox_s.onnx",
    "sha256": "c5c2d13e59ae883e6af3b45daea64af4833a4951c92d116ec270d9ddbe998063",
    "size": 35858002,
    "license": "Apache-2.0 (Megvii YOLOX)",
    "classes": "COCO 80 lớp — vật thể tổng quát, KHÔNG nhận diện thương hiệu/SKU",
}


def models_dir() -> Path:
    d = home_dir() / "models"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _sha256(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def verify(spec: dict = YOLOX_S) -> dict:
    """-> {'ok', 'path', 'reason'}. Kết quả kiểm SHA-256 được nhớ theo (size, mtime) để không băm lại mỗi lần."""
    f = models_dir() / spec["file"]
    if not f.exists():
        return {"ok": False, "path": str(f), "reason": f"Chưa có mô hình {spec['file']} (~{spec['size'] / 1e6:.0f} MB)"}
    st = f.stat()
    if st.st_size != spec["size"]:
        return {"ok": False, "path": str(f), "reason": f"Kích thước {spec['file']} sai ({st.st_size} B) — tải lại"}
    memo = f.with_suffix(".sha256.json")
    key = f"{st.st_size}:{int(st.st_mtime)}"
    try:
        m = json.loads(memo.read_text(encoding="utf-8"))
        if m.get("key") == key and m.get("sha256") == spec["sha256"]:
            return {"ok": True, "path": str(f), "reason": ""}
    except Exception:
        pass
    digest = _sha256(f)
    if digest != spec["sha256"]:
        return {"ok": False, "path": str(f), "reason": f"SHA-256 của {spec['file']} không khớp — file hỏng hoặc bị thay"}
    try:
        memo.write_text(json.dumps({"key": key, "sha256": digest}), encoding="utf-8")
    except Exception:
        pass
    return {"ok": True, "path": str(f), "reason": ""}


def fetch(spec: dict = YOLOX_S, on_progress=None) -> dict:
    """Tải mô hình nhỏ đã được duyệt (chỉ khi người dùng bấm), kiểm SHA-256 trước khi dùng."""
    st = verify(spec)
    if st["ok"]:
        return st
    f = models_dir() / spec["file"]
    tmp = f.with_suffix(".part")

    def hook(blocks, bs, total):
        if on_progress and total > 0:
            on_progress(min(1.0, blocks * bs / total))
    try:
        urllib.request.urlretrieve(spec["url"], tmp, hook)
    except Exception as e:
        raise RuntimeError(f"Không tải được {spec['file']} ({e}). Tải tay: {spec['url']} rồi đặt vào {f.parent}") from e
    if _sha256(tmp) != spec["sha256"]:
        raise RuntimeError(f"File tải về sai SHA-256 — đã bỏ. Kiểm tra mạng rồi thử lại. (giữ lại {tmp.name} để kiểm tra)")
    tmp.replace(f)
    return verify(spec)
