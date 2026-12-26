"""Xuất dự án KLACUT sang phần mềm dựng khác: Premiere Pro (FCP7 XML) và CapCut PC (bản nháp).
Chuyển: cắt clip video/ảnh/âm thanh (vị trí, điểm vào/ra, âm lượng, tốc độ, khung hình cover/contain/pip),
chữ / đồ họa / phụ đề -> 1 video nền trong suốt (ProRes 4444) trên track trên cùng, kèm .srt.
Chỉ ĐỌC dự án — không sửa dự án KLACUT."""
from __future__ import annotations

from pathlib import Path

from .. import project as P


def timeline(proj: dict) -> dict:
    """Trích timeline đã áp mute/solo/ẩn track (giống bộ xuất video). Trả về video_tracks (V1 dưới cùng),
    audio_tracks, mỗi clip kèm media + hình học đã quy đổi."""
    p = P.deep(proj)
    W, H = int(p["settings"]["width"]), int(p["settings"]["height"])
    solo = any(t.get("solo") for t in p["tracks"] if t["kind"] in ("video", "audio"))
    vts, ats = [], []
    for t in p["tracks"]:
        if t["kind"] not in ("video", "audio"):
            continue
        if t.get("hidden") and t["kind"] == "video":
            continue
        muted = bool(t.get("mute") or (solo and not t.get("solo")))
        clips = []
        for c in sorted(t["clips"], key=lambda c: float(c["start"])):
            m = p["media"].get(c.get("media"))
            if not m:
                raise RuntimeError(f"Clip {c.get('id')} tham chiếu media '{c.get('media')}' không còn trong dự án")
            if not Path(m["path"]).exists():
                raise RuntimeError(f"Không thấy file nguồn: {m['path']}")
            sp = max(float(c.get("speed", 1.0) or 1.0), 1e-3)
            a, b = float(c.get("src_in", 0.0)), float(c.get("src_out", 0.0))
            vol = 0.0 if (muted or c.get("mute")) else float(c.get("volume", 1.0))
            item = {"id": c["id"], "media_id": c["media"], "media": m, "path": str(m["path"]), "kind": m["kind"],
                    "name": c.get("name") or m.get("name") or Path(m["path"]).name,
                    "start": float(c["start"]), "src_in": a, "src_out": b, "speed": sp,
                    "duration": P.clip_duration(c), "volume": vol,
                    "has_audio": m["kind"] == "audio" or (m["kind"] == "video" and bool(m.get("has_audio", True))),
                    "fade_in": float(c.get("fade_in", 0) or 0), "fade_out": float(c.get("fade_out", 0) or 0),
                    "fit": c.get("fit") or "cover", "pip": c.get("pip"),
                    "unsupported": [k for k in ("kenburns", "punch", "color_adjust", "lut", "trans_in", "anim", "bg",
                                                                 "outline") if c.get(k) not in (None, "", "none", {}, [], False)]}
            if m["kind"] != "audio":
                item["geo"] = geometry(c, m, W, H)
            clips.append(item)
        (vts if t["kind"] == "video" else ats).append({"id": t["id"], "clips": clips})
    has_text = bool(p["captions"]["items"]) or any(t["kind"] == "text" and t["clips"] and not t.get("hidden")
                                                    for t in p["tracks"])
    return {"W": W, "H": H, "fps": int(p["settings"]["fps"]), "duration": max(P.timeline_duration(p), 0.1),
            "video_tracks": vts, "audio_tracks": ats, "has_text": has_text, "name": p.get("name") or "KLACUT"}


def geometry(c: dict, m: dict, W: int, H: int) -> dict:
    """Vị trí hiển thị của clip trong khung WxH: s = tỉ lệ so với kích thước gốc của file, (dx, dy) = độ lệch tâm
    (pixel, y hướng xuống) so với tâm khung, s_fit = tỉ lệ 'vừa khung' (contain)."""
    w, h = float(m.get("width") or W), float(m.get("height") or H)
    s_fit, s_cover = min(W / w, H / h), max(W / w, H / h)
    pip = c.get("pip")
    if pip:
        s = W * float(pip.get("scale", 0.4)) / w
        dx, dy = (float(pip.get("x", 0.78)) - 0.5) * W, (float(pip.get("y", 0.2)) - 0.5) * H
        return {"s": s, "dx": dx, "dy": dy, "s_fit": s_fit, "w": w, "h": h, "mode": "pip"}
    fit = c.get("fit") or "cover"
    if fit in ("contain", "blur"):
        return {"s": s_fit, "dx": 0.0, "dy": 0.0, "s_fit": s_fit, "w": w, "h": h, "mode": fit}
    zoom = max(1.0, float(c.get("zoom", 1.0) or 1.0))
    s = s_cover * zoom
    fx, fy = float(c.get("focus_x", 0.5)), float(c.get("focus_y", 0.5))
    dw, dh = w * s, h * s
    return {"s": s, "dx": (dw - W) * (0.5 - fx), "dy": (dh - H) * (0.5 - fy), "s_fit": s_fit, "w": w, "h": h,
            "mode": "cover"}


def limits(tl: dict) -> list[str]:
    """Những gì KHÔNG chuyển được (để báo người dùng)."""
    out, kinds = [], set()
    for tr in tl["video_tracks"] + tl["audio_tracks"]:
        for c in tr["clips"]:
            kinds.update(c["unsupported"])
            if c["fade_in"] or c["fade_out"]:
                kinds.add("fade")
    names = {"kenburns": "Ken Burns (phóng/lia chậm)", "punch": "zoom giật theo beat", "color_adjust": "chỉnh màu", "lut": "bộ lọc màu (LUT)",
             "fade": "fade vào/ra", "trans_in": "chuyển cảnh", "anim": "chuyển động của clip PIP",
             "bg": "tách nền người", "outline": "viền người"}
    out += [names.get(k, k) for k in sorted(kinds)]
    return out
