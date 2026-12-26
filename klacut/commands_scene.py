"""Màu chủ đạo dự án, danh sách icon, hình-trong-hình có khung trang trí (dùng chung GUI / CLI / MCP / agent)."""
from __future__ import annotations

import re

from . import motion
from . import project as P
from .commands import N, S, Ctx, command, _add_clip, _brief
from .commands_vlog import _ensure_track

_HEX = re.compile(r"^#[0-9A-Fa-f]{6}$")
NAMED = {"xanh da trời": "#38BDF8", "xanh dương": "#2F80ED", "xanh lá": "#22C55E", "đỏ": "#EF4444", "cam": "#FF7A1A",
         "vàng": "#FFD400", "tím": "#8B5CF6", "hồng": "#EC4899", "trắng": "#FFFFFF", "xanh ngọc": "#14B8A6",
         "sky": "#38BDF8", "blue": "#2F80ED", "green": "#22C55E", "red": "#EF4444", "orange": "#FF7A1A",
         "yellow": "#FFD400", "purple": "#8B5CF6", "pink": "#EC4899", "teal": "#14B8A6"}


def _color(v: str) -> str:
    v = (v or "").strip()
    if _HEX.match(v):
        return v.upper()
    k = v.lower()
    if k in NAMED:
        return NAMED[k]
    raise ValueError(f"Màu '{v}' không hợp lệ: dùng #RRGGBB hoặc tên ({', '.join(sorted(NAMED))})")


@command("theme_set", "Đặt MÀU CHỦ ĐẠO cho cả dự án: mọi motion graphics / icon / cảnh sơ đồ / khung không tự đặt "
         "màu sẽ dùng màu này (vd 'xanh da trời' hoặc '#38BDF8'). Hoàn tác được.",
         {"accent": S("màu nhấn: #RRGGBB hoặc tên (xanh da trời, cam, đỏ, vàng, xanh lá, tím, hồng...)"),
          "recolor": {"type": "boolean", "description": "đổi luôn màu các motion graphics ĐÃ có trong dự án sang màu này"}},
         ["accent"])
def theme_set(ctx: Ctx, accent, recolor=False):
    col = _color(accent)
    ctx.p["theme"] = {**(ctx.p.get("theme") or {}), "accent": col}
    n = 0
    if recolor:
        for tr in ctx.p["tracks"]:
            for c in tr["clips"]:
                if c.get("kind") == "mg" and (c.get("mg") or {}).get("template") != "flash" and c["mg"].get("color"):
                    c["mg"].pop("color")
                    n += 1
    ctx.label = f"Màu chủ đạo {col}"
    return {"theme": ctx.p["theme"], "recolored": n}


@command("theme_show", "Xem màu chủ đạo dự án.", kind="query")
def theme_show(ctx: Ctx):
    return {"theme": ctx.p.get("theme") or {}, "named_colors": NAMED}


@command("icon_list", "Danh sách icon nét mảnh (dùng cho mg_add template=icon / diagram).", kind="query")
def icon_list(ctx: Ctx):
    from . import motion_scene as MS
    return {"icons": MS.icon_names(), "diagram_layouts": list(MS.LAYOUTS), "frame_shapes": ["card", "ring", "phone"]}


def _free_track(ctx: Ctx, start: float, end: float) -> dict:
    """Track video phụ 'Hình trong hình' còn trống trong [start, end] (chồng nhau thì tạo track mới)."""
    for k in range(1, 9):
        tid = "VP" if k == 1 else f"VP{k}"
        tr = _ensure_track(ctx, "video", tid, "Hình trong hình" if k == 1 else f"Hình trong hình {k}")
        if all(P.clip_end(c) <= start + 1e-3 or float(c["start"]) >= end - 1e-3 for c in tr["clips"]):
            return tr
    raise RuntimeError("Quá nhiều hình-trong-hình chồng nhau cùng lúc")


@command("pip_frame", "HÌNH TRONG HÌNH có khung trang trí: đặt 1 đoạn video/ảnh (media) thu nhỏ lên trên cảnh chính "
         "kèm khung card (viền bo phát sáng) | ring (vòng tròn + cung xoay như video explainer) | phone (viền điện thoại), "
         "hiện kiểu pop/slide/zoom/float. Hoàn tác được (2 bước: clip + khung).",
         {"media": S("mã media (vd m2)"), "start": N("giây bắt đầu trên timeline"),
          "src_in": N("điểm vào trong nguồn"), "src_out": N("điểm ra trong nguồn"), "duration": N("thời lượng (thay src_out)"),
          "x": N("0-1 tâm ngang, mặc định 0.5"), "y": N("0-1 tâm dọc, mặc định 0.45"), "scale": N("0-1 bề rộng, mặc định 0.62"),
          "shape": {"type": "string", "enum": ["card", "ring", "phone", "none"], "description": "kiểu khung"},
          "anim": {"type": "string", "enum": ["pop", "slide", "zoom", "float", "fade", "none"], "description": "hiện ra"},
          "text": S("nhãn trên khung (tùy chọn)"), "color": S("#RRGGBB (mặc định màu chủ đạo dự án)")},
         ["media", "start"])
def pip_frame(ctx: Ctx, media, start, src_in=None, src_out=None, duration=None, x=0.5, y=0.45, scale=0.62,
              shape="card", anim="pop", text=None, color=None):
    m = ctx.media(media)
    a = float(src_in or 0.0)
    if duration is not None and src_out is None:
        src_out = a + float(duration)
    b = float(src_out) if src_out is not None else (a + 4.0 if m["kind"] == "image" else float(m["duration"]))
    s0 = float(start)
    tr = _free_track(ctx, s0, s0 + (b - a))
    scale = max(0.1, min(1.0, float(scale)))
    c = _add_clip(ctx, media, track=tr["id"], start=s0, src_in=a, src_out=b, mute=True, fit="contain",
                  pip={"x": float(x), "y": float(y), "scale": scale})
    if anim and anim != "none":
        c["anim"] = anim
    st = ctx.p["settings"]
    W, H = float(st["width"]), float(st["height"])
    mw, mh = float(m.get("width") or 16), float(m.get("height") or 9)
    w_frac = scale
    h_frac = scale * W * (mh / mw) / H
    out = {"clip": _brief(c)}
    if shape and shape != "none":
        ttr = next((t for t in ctx.p["tracks"] if t["kind"] == "text"), None) or _ensure_track(ctx, "text", "T1", "Chu")
        spec = {"template": "frame", "shape": shape, "x": float(x), "y": float(y), "w": w_frac, "h": h_frac}
        if text:
            spec["text"] = text
        if color:
            spec["color"] = color
        g = {"id": P.next_id(ctx.p, "g"), "kind": "mg", "text": text or f"Khung {shape}", "start": s0,
             "duration": P.clip_duration(c), "mg": spec, "pip_of": c["id"]}
        ttr["clips"].append(g)
        P.sort_track(ttr)
        out["frame"] = _brief(g)
    ctx.label = f"Hình trong hình + khung {shape}"
    return out
