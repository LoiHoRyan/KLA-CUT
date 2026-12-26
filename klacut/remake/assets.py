"""Kiểm tra tài nguyên đầu vào: video nguồn, ảnh nhân vật, ảnh sản phẩm, kịch bản.

Mức: error (chặn job) | warn (vẫn chạy được, chất lượng có thể kém) | info.
Phase 1 chưa có mô hình nhận khuôn mặt: mục "có thấy rõ mặt không" ghi rõ là CHƯA KIỂM TRA (Phase 2).
"""
from __future__ import annotations

from pathlib import Path

import numpy as np

from .store import CHAR_SLOTS, PRODUCT_VIEWS

VIDEO_EXT = {".mp4", ".mov", ".mkv", ".webm", ".m4v", ".avi"}
IMAGE_EXT = {".jpg", ".jpeg", ".png", ".webp", ".bmp"}


def _issue(level: str, msg: str) -> dict:
    return {"level": level, "msg": msg}


def check_video(path: str | Path) -> dict:
    from ..media import probe
    p = Path(path)
    issues: list[dict] = []
    info: dict = {"name": p.name, "size_mb": round(p.stat().st_size / 1e6, 1) if p.exists() else 0}
    if p.suffix.lower() not in VIDEO_EXT:
        issues.append(_issue("warn", f"Đuôi file '{p.suffix}' ít gặp; nên dùng .mp4/.mov"))
    try:
        m = probe(p)
    except Exception as e:
        return {"ok": False, "info": info, "issues": [_issue("error", f"Không đọc được video: {str(e)[:200]}")]}
    if m.get("kind") != "video":
        return {"ok": False, "info": info, "issues": [_issue("error", "File không phải video (không có luồng hình)")]}
    w, h, fps, dur = m["width"], m["height"], float(m["fps"]), float(m["duration"])
    info.update(width=w, height=h, fps=round(fps, 2), duration=round(dur, 2), has_audio=m["has_audio"],
                vcodec=m.get("vcodec"), aspect="9:16" if h > w * 1.2 else ("16:9" if w > h * 1.2 else "1:1"))
    if min(w, h) < 480:
        issues.append(_issue("warn", f"Độ phân giải thấp ({w}x{h}); nên ≥ 720p"))
    if fps < 20 or fps > 61:
        issues.append(_issue("warn", f"FPS {fps:.1f} bất thường; nên 24–60"))
    if dur < 1:
        issues.append(_issue("error", "Video quá ngắn (< 1 giây)"))
    elif dur > 180:
        issues.append(_issue("warn", f"Video dài {dur:.0f}s: sẽ chia nhiều cảnh; nhà cung cấp cloud thường giới hạn ~30s/đoạn"))
    if not m["has_audio"]:
        issues.append(_issue("info", "Video không có tiếng"))
    return {"ok": not any(i["level"] == "error" for i in issues), "info": info, "issues": issues}


def _sharpness(gray: np.ndarray) -> float:
    """Phương sai Laplacian (càng lớn càng nét)."""
    g = gray.astype(np.float32)
    lap = (-4 * g[1:-1, 1:-1] + g[:-2, 1:-1] + g[2:, 1:-1] + g[1:-1, :-2] + g[1:-1, 2:])
    return float(lap.var())


def check_image(path: str | Path, role: str = "character", slot: str = "front") -> dict:
    from PIL import Image, ImageOps
    p = Path(path)
    issues: list[dict] = []
    info: dict = {"name": p.name, "size_kb": round(p.stat().st_size / 1024) if p.exists() else 0}
    if p.suffix.lower() not in IMAGE_EXT:
        issues.append(_issue("warn", f"Đuôi '{p.suffix}' ít gặp; nên .jpg/.png"))
    try:
        with Image.open(p) as im:
            im.verify()
        with Image.open(p) as im:
            im = ImageOps.exif_transpose(im)
            w, h = im.size
            g = im.convert("L")
            g.thumbnail((768, 768))
            arr = np.asarray(g)
    except Exception as e:
        return {"ok": False, "info": info, "issues": [_issue("error", f"Ảnh lỗi hoặc không mở được: {str(e)[:160]}")]}
    sharp = _sharpness(arr)
    bright = float(arr.mean())
    info.update(width=w, height=h, sharpness=round(sharp, 1), brightness=round(bright, 1))
    short = min(w, h)
    if short < 512:
        issues.append(_issue("error", f"Ảnh quá nhỏ ({w}x{h}); cần cạnh ngắn ≥ 512px (nên ≥ 1024px)"))
    elif short < 1024:
        issues.append(_issue("warn", f"Ảnh {w}x{h}: dùng được, nhưng ≥ 1024px sẽ giữ chi tiết tốt hơn"))
    if sharp < 30:
        issues.append(_issue("warn", "Ảnh có vẻ mờ / rung (độ nét thấp)"))
    if bright < 50:
        issues.append(_issue("warn", "Ảnh tối; nên chụp đủ sáng"))
    elif bright > 225:
        issues.append(_issue("warn", "Ảnh cháy sáng"))
    if role == "character":
        if slot == "full" and h < w:
            issues.append(_issue("warn", "Ảnh toàn thân nên là ảnh dọc, thấy từ đầu đến chân"))
        issues.append(_issue("info", "Chưa kiểm tra khuôn mặt / góc nghiêng bằng AI (sẽ có ở Phase 2)"))
    if role == "product" and slot == "detail":
        issues.append(_issue("info", "Ảnh chi tiết dùng để đối chiếu chữ/logo; chụp thẳng, rõ nét"))
    return {"ok": not any(i["level"] == "error" for i in issues), "info": info, "issues": issues}


def completeness(data: dict) -> dict:
    """Thiếu gì so với chế độ đã chọn. Trả về {'missing': [...], 'warnings': [...], 'ready': bool}."""
    modes = data.get("modes", {})
    missing, warns = [], []
    if not data.get("source"):
        missing.append("Video nguồn")
    elif not data["source"].get("check", {}).get("ok", False):
        missing.append("Video nguồn hợp lệ (đang có lỗi)")
    chars = {c["slot"] for c in data.get("characters", []) if c.get("check", {}).get("ok")}
    if modes.get("character") in ("face", "full"):
        for s in ("front", "side45", "side90", "full"):
            if s not in chars:
                missing.append(f"Ảnh nhân vật: {CHAR_SLOTS[s]}")
        if not data.get("subject"):
            missing.append("Tên người trong ảnh nhân vật (để gắn bản ghi đồng ý)")
    prods = {c["slot"] for c in data.get("products", []) if c.get("check", {}).get("ok")}
    if modes.get("product") == "replace":
        for s in ("front", "back", "left", "right"):
            if s not in prods:
                missing.append(f"Ảnh sản phẩm: {PRODUCT_VIEWS[s]}")
        if "detail" not in prods:
            warns.append("Nên thêm ảnh chi tiết logo/nhãn để kiểm tra chữ in")
    dlg = data.get("dialogue", {})
    if modes.get("dialogue") in ("voiceover", "dub") and not (dlg.get("script") or "").strip():
        missing.append("Kịch bản lời thoại mới")
    for group in ("characters", "products"):
        for c in data.get(group, []):
            for i in c.get("check", {}).get("issues", []):
                if i["level"] == "warn":
                    warns.append(f"{c.get('label', c['slot'])}: {i['msg']}")
    return {"missing": missing, "warnings": warns, "ready": not missing}
