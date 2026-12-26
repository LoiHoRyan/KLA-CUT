"""Hoàn thiện bản dựng Quick Edit (Mốc 3): cân màu tự động theo từng cảnh, phụ đề từ tiếng gốc, logo.

Mọi thứ ở đây chỉ TÍNH tham số; việc đặt lên timeline vẫn là lệnh qe_apply_edl (một bước Undo, sửa tay được sau).
"""
from __future__ import annotations

import subprocess
import sys

import numpy as np

from ..util import find_binary

_COLOR_CACHE: dict = {}


def _frame(path: str, t: float, w: int = 96) -> np.ndarray | None:
    cmd = [find_binary("ffmpeg"), "-v", "error", "-ss", f"{max(t, 0):.3f}", "-i", path, "-frames:v", "1",
           "-vf", f"scale={w}:{w * 9 // 16}", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"]
    r = subprocess.run(cmd, capture_output=True, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    n = w * (w * 9 // 16) * 3
    if r.returncode or len(r.stdout) < n:
        return None
    return np.frombuffer(r.stdout[:n], dtype=np.uint8).reshape(-1, 3).astype(np.float32) / 255.0


def measure(path: str, t: float) -> dict | None:
    key = (path, round(t, 2))
    if key in _COLOR_CACHE:
        return _COLOR_CACHE[key]
    px = _frame(path, t)
    if px is None:
        return None
    luma = px @ np.array([0.299, 0.587, 0.114], dtype=np.float32)
    mx, mn = px.max(axis=1), px.min(axis=1)
    sat = np.where(mx > 1e-3, (mx - mn) / np.maximum(mx, 1e-3), 0.0)
    m = {"luma": float(luma.mean()), "spread": float(luma.std()), "sat": float(sat.mean())}
    _COLOR_CACHE[key] = m
    return m


def auto_adjust(m: dict) -> dict:
    """Chỉnh nhẹ, an toàn: kéo độ sáng trung bình về ~0.48, tăng tương phản cảnh bẹt, cân bão hòa."""
    b = 0.0
    if m["luma"] < 0.40:
        b = min(0.12, (0.46 - m["luma"]) * 0.6)
    elif m["luma"] > 0.64:
        b = -min(0.08, (m["luma"] - 0.58) * 0.5)
    c = 1.10 if m["spread"] < 0.14 else (1.04 if m["spread"] < 0.22 else 1.0)
    s = 1.18 if m["sat"] < 0.18 else (1.06 if m["sat"] < 0.45 else 0.96)
    return {"brightness": round(b, 3), "contrast": round(c, 3), "saturation": round(s, 3)}


def match_adjust(m: dict, target: dict) -> dict:
    """Kéo 1 cảnh về số đo màu của video mẫu (Style Preset): độ sáng TB, độ tương phản, độ bão hòa."""
    b = max(-0.2, min(0.2, (float(target["luma"]) - m["luma"]) * 0.8))
    c = max(0.75, min(1.35, float(target["spread"]) / max(m["spread"], 0.03)))
    s = max(0.5, min(1.6, float(target["sat"]) / max(m["sat"], 0.03)))
    return {"brightness": round(b, 3), "contrast": round(c, 3), "saturation": round(s, 3)}


def match_color(entries: list, target: dict) -> dict:
    out = {}
    for e in entries:
        if e.get("track") != "V1":
            continue
        t = 0.0 if e["kind"] == "image" else (float(e["src_in"]) + float(e["src_out"])) / 2
        m = measure(e["source_path"], t)
        if m is None:
            print(f"[quick_edit] không đo được màu cảnh {e['id']} — giữ nguyên", file=sys.stderr)
            continue
        out[e["id"]] = match_adjust(m, target)
    return out


def auto_color(entries: list) -> dict:
    """{id cảnh: {brightness, contrast, saturation}} cho các cảnh V1 (đo 1 khung giữa cảnh)."""
    out = {}
    for e in entries:
        if e.get("track") != "V1":
            continue
        t = 0.0 if e["kind"] == "image" else (float(e["src_in"]) + float(e["src_out"])) / 2
        m = measure(e["source_path"], t)
        if m is None:
            print(f"[quick_edit] không đo được màu cảnh {e['id']} — giữ nguyên", file=sys.stderr)
            continue
        out[e["id"]] = auto_adjust(m)
    return out


def speech_captions(entries: list, sources: dict, progress=None, cancel=None) -> list:
    """Phụ đề từ tiếng gốc của các cảnh video (Whisper trên máy, có lưu đệm) theo giây timeline."""
    from .. import gpu_guard as G
    from ..transcribe import transcribe_range
    from . import deep as DP
    items = []
    vids = [e for e in entries if e.get("track") == "V1" and e["kind"] == "video"]
    with G.slot("whisper", progress=progress, cancel=cancel):
        for e in vids:
            s = sources.get(e["asset_id"]) or {}
            if s.get("audio") is False:
                continue
            ws = transcribe_range(e["source_path"], float(e["src_in"]), float(e["src_out"]))
            off = float(e["tl_in"]) - float(e["src_in"])
            ws = [{"w": w["w"], "s": round(w["s"] + off, 3), "e": round(min(w["e"], float(e["src_out"])) + off, 3)}
                  for w in ws if float(e["src_in"]) - 0.05 <= w["s"] < float(e["src_out"])]
            cur = []
            for i, w in enumerate(ws):
                cur.append(w)
                nxt = ws[i + 1] if i + 1 < len(ws) else None
                if nxt is None or len(cur) >= 8 or nxt["s"] - w["e"] > 0.5 or w["w"][-1:] in ".!?":
                    items.append({"start": cur[0]["s"], "end": max(cur[-1]["e"], cur[0]["s"] + 0.3),
                                  "text": " ".join(x["w"] for x in cur), "words": cur})
                    cur = []
    items.sort(key=lambda i: i["start"])
    for a, b in zip(items, items[1:]):
        if a["end"] > b["start"]:
            a["end"] = round(max(a["start"] + 0.1, b["start"] - 0.01), 3)
    return [i for i in items if i["end"] > i["start"]]


def logo_pip(pos: str, size: float, img_w: int, img_h: int, W: int, H: int, margin: float = 0.045) -> dict:
    """Vị trí tâm logo (tỉ lệ khung) cho track overlay."""
    w = size * W
    h = w * (img_h / max(img_w, 1))
    mx, my = margin * min(W, H) / W, margin * min(W, H) / H
    x = 1 - mx - size / 2 if pos in ("tr", "br") else mx + size / 2
    y = my + (h / H) / 2 if pos in ("tr", "tl") else 1 - my - (h / H) / 2
    return {"x": round(x, 4), "y": round(y, 4), "scale": round(size, 4)}
