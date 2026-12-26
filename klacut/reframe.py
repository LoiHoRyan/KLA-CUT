"""Mốc 6 – SMART REFRAME: đổi tỷ lệ khung (9:16 / 16:9 / 1:1 / 4:5) mà không cắt mất chủ thể.

Với mỗi clip hình phủ toàn khung:
  1. Dò khuôn mặt (YuNet, chạy CPU) trên 3 khung của đoạn nguồn; vùng chủ thể = hộp bao các mặt đủ lớn.
  2. Vùng chủ thể vừa khung crop -> fit=cover, dời tâm (focus_x/focus_y, cả Ken Burns) về chủ thể.
  3. Chủ thể rộng hơn khung crop (nhiều người tản xa) -> NỀN MỜ (fit=blur: thấy trọn hình, nền mờ) + thông báo.
  4. Không thấy chủ thể / máy không có YuNet -> căn GIỮA + thông báo rõ.
KHÔNG BAO GIỜ kéo méo hình (chỉ cover / blur / contain). Chưa có bộ phát hiện sản phẩm / chữ quan trọng trong
khung nguồn — báo rõ trong ghi chú, người dùng chỉnh tay được (reframe_set) và xem trước theo từng tỷ lệ.
Thông số lưu trong project.json: meta.reframe[tỷ lệ].clips[clip_id] = {fit, focus_x, focus_y, method, note, manual}.
"""
from __future__ import annotations

import time
from pathlib import Path

from . import project as P

ASPECT_RATIO = {"9:16": 9 / 16, "16:9": 16 / 9, "1:1": 1.0, "4:5": 4 / 5}
MODES = ("smart", "center", "blur", "keep")
MODE_LABEL = {"smart": "Thông minh (theo chủ thể)", "center": "Căn giữa", "blur": "Nền mờ (thấy trọn hình)",
              "keep": "Giữ như dự án"}
MIN_FACE = 0.004


def aspect_of(w: int, h: int) -> str | None:
    r = w / h
    for k, v in ASPECT_RATIO.items():
        if abs(r - v) < 0.02:
            return k
    return None


def fullframe_clips(p: dict) -> list[tuple[dict, dict]]:
    out = []
    for tr in p["tracks"]:
        if tr["kind"] != "video":
            continue
        for c in tr["clips"]:
            m = p["media"].get(c.get("media")) or {}
            if c.get("pip") or m.get("kind") not in ("video", "image"):
                continue
            out.append((tr, c))
    return out


def _src_dims(m: dict) -> tuple[int, int]:
    w, h = int(m.get("width") or 0), int(m.get("height") or 0)
    if (m.get("rotation") or 0) in (90, 270, -90, -270):
        w, h = h, w
    return w, h


def analyze_clip(p: dict, c: dict, W: int, H: int, detector=None) -> dict:
    """Tính thông số reframe cho 1 clip ở khung W×H. detector(frame)->[(x,y,w,h,score)] thay được khi kiểm thử."""
    from .quickedit import deep as DP
    m = p["media"].get(c.get("media")) or {}
    sw, sh = _src_dims(m)
    if not sw or not sh:
        return {"fit": "cover", "focus_x": 0.5, "focus_y": 0.5, "method": "giữa", "note": "không biết kích thước nguồn"}
    if abs(sw / sh - W / H) < 0.02:
        return {"fit": c.get("fit", "cover"), "focus_x": float(c.get("focus_x", 0.5)),
                "focus_y": float(c.get("focus_y", 0.5)), "method": "cùng tỷ lệ", "note": "nguồn cùng tỷ lệ khung — không cắt"}
    if detector is None:
        if DP.yunet_path() is None:
            return {"fit": "cover", "focus_x": 0.5, "focus_y": 0.5, "method": "giữa",
                    "note": "máy không có bộ dò khuôn mặt (YuNet) — căn giữa, hãy xem trước và chỉnh tay"}
        detector = DP.detect_faces
    path = m.get("path", "")
    if not Path(path).exists():
        return {"fit": "cover", "focus_x": 0.5, "focus_y": 0.5, "method": "giữa", "note": "thiếu file nguồn"}
    if m["kind"] == "video":
        a, b = float(c.get("src_in", 0)), float(c.get("src_out", 0))
        times = [a + (b - a) * f for f in (0.2, 0.5, 0.8)]
    else:
        times = [0.0]
    frames = DP._frames_bgr(path, times, 640)
    boxes = []
    for fr in frames:
        fh, fw = fr.shape[:2]
        for (x, y, w, h, sc) in detector(fr):
            if w * h / (fw * fh) >= MIN_FACE:
                boxes.append((x / fw, y / fh, (x + w) / fw, (y + h) / fh, sc))
    s = max(W / sw, H / sh)
    cw, ch = W / s / sw, H / s / sh                    # kích thước khung crop theo tỷ lệ ảnh nguồn (0..1)
    if not boxes:
        return {"fit": "cover", "focus_x": 0.5, "focus_y": 0.5, "method": "giữa",
                "note": "không thấy khuôn mặt / chủ thể — căn giữa (chưa có bộ dò sản phẩm, chữ trong hình)",
                "frames": len(frames)}
    x0 = min(b[0] for b in boxes)
    y0 = min(b[1] for b in boxes)
    x1 = max(b[2] for b in boxes)
    y1 = max(b[3] for b in boxes)
    pad_x, pad_y = (x1 - x0) * 0.12, (y1 - y0) * 0.25
    need_w, need_h = (x1 - x0) + 2 * pad_x, (y1 - y0) + 2 * pad_y
    if need_w > cw + 1e-6 or need_h > ch + 1e-6:
        return {"fit": "blur", "focus_x": 0.5, "focus_y": 0.5, "method": "nền mờ",
                "note": f"chủ thể ({len(boxes)} mặt) rộng hơn khung {W}x{H} — dùng nền mờ để không cắt người",
                "faces": len(boxes), "subject": [round(v, 3) for v in (x0, y0, x1, y1)]}
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2 - (y1 - y0) * 0.1     # chừa khoảng trên đầu
    fx = 0.5 if cw >= 1 - 1e-6 else min(1.0, max(0.0, (cx - cw / 2) / (1 - cw)))
    fy = 0.5 if ch >= 1 - 1e-6 else min(1.0, max(0.0, (cy - ch / 2) / (1 - ch)))
    return {"fit": "cover", "focus_x": round(fx, 4), "focus_y": round(fy, 4), "method": "khuôn mặt",
            "note": f"{len(boxes)} khuôn mặt — giữ trong khung", "faces": len(boxes),
            "subject": [round(v, 3) for v in (x0, y0, x1, y1)]}


def compute(p: dict, aspect: str, W: int, H: int, mode: str = "smart", detector=None, progress=None) -> dict:
    """Thông số reframe cho mọi clip phủ khung ở tỷ lệ `aspect`. Không sửa p."""
    if mode not in MODES:
        raise ValueError(f"Chế độ reframe lạ: {mode}")
    say = progress or (lambda t: None)
    old = (((p.get("meta") or {}).get("reframe") or {}).get(aspect) or {}).get("clips") or {}
    res = {}
    clips = fullframe_clips(p)
    for i, (tr, c) in enumerate(clips):
        if old.get(c["id"], {}).get("manual"):
            res[c["id"]] = old[c["id"]]                 # giữ chỉnh tay của người dùng
            continue
        say(f"Reframe {aspect}: clip {i + 1}/{len(clips)}")
        if mode == "keep":
            res[c["id"]] = {"fit": c.get("fit", "cover"), "focus_x": float(c.get("focus_x", 0.5)),
                            "focus_y": float(c.get("focus_y", 0.5)), "method": "giữ", "note": "giữ như dự án"}
        elif mode == "center":
            res[c["id"]] = {"fit": "cover", "focus_x": 0.5, "focus_y": 0.5, "method": "giữa", "note": "căn giữa"}
        elif mode == "blur":
            res[c["id"]] = {"fit": "blur", "focus_x": 0.5, "focus_y": 0.5, "method": "nền mờ", "note": "nền mờ"}
        else:
            res[c["id"]] = analyze_clip(p, c, W, H, detector)
    return {"aspect": aspect, "size": [W, H], "mode": mode, "computed": time.strftime("%Y-%m-%dT%H:%M:%S"),
            "revision": p.get("revision"), "clips": res}


def apply(p: dict, params: dict | None, W: int, H: int) -> list[str]:
    """Áp thông số reframe vào BẢN SAO dự án dẫn xuất (khung W×H). Trả ghi chú cho người dùng."""
    notes = []
    clips = (params or {}).get("clips") or {}
    for tr, c in fullframe_clips(p):
        r = clips.get(c["id"])
        if not r:
            continue
        c["fit"] = r.get("fit", "cover")
        c["focus_x"], c["focus_y"] = float(r.get("focus_x", 0.5)), float(r.get("focus_y", 0.5))
        kb = c.get("kenburns")
        if isinstance(kb, dict):
            kb["focus_x"], kb["focus_y"] = c["focus_x"], c["focus_y"]
        if r.get("method") in ("giữa", "nền mờ") and r.get("note"):
            notes.append(f"{c['id']}: {r['note']}")
    return notes
