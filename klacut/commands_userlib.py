"""Lệnh thư viện RIÊNG (user_lib): nhập gói chuyển cảnh / luma wipe / hiệu ứng phủ / sticker động, đặt lên timeline,
lưu mẫu màu / chuyển cảnh từ clip đang chỉnh."""
from __future__ import annotations

import shutil

from . import project as P
from . import user_lib as UL
from .commands import A, N, S, Ctx, _add_clip, command
from .commands_vlog import _import_path

CAT_ENUM = {"type": "string", "enum": list(UL.CATS),
            "description": "trans = video chuyển cảnh, luma = luma wipe, overlay = hiệu ứng phủ, anim = sticker động, "
                           "color = mẫu màu đã lưu, transp = mẫu chuyển cảnh đã lưu"}


def _brief(cat: str, it: dict) -> dict:
    d = {"id": it["id"], "name": it["name"]}
    for k in ("blend", "duration", "w", "h"):
        if it.get(k) is not None:
            d[k] = it[k]
    return d


@command("userlib_list", "Liệt kê thư viện riêng (chung mọi dự án): chuyển cảnh / luma / hiệu ứng phủ / sticker động / "
         "mẫu màu / mẫu chuyển cảnh đã lưu.", {"cat": CAT_ENUM}, [], "query")
def userlib_list(ctx: Ctx, cat=None):
    cats = [cat] if cat else list(UL.CATS)
    return {c: [_brief(c, it) for it in UL.items(c)] for c in cats}


@command("userlib_import", "Nhập file / thư mục vào thư viện riêng (chép, không sửa file gốc). trans/overlay: MOV trong "
         "suốt, MP4 nền đen hoặc xanh lá; luma: ảnh trắng đen; anim: PNG/GIF/WebM/MOV.",
         {"cat": CAT_ENUM, "paths": A("đường dẫn file hoặc thư mục")}, ["cat", "paths"], "action")
def userlib_import(ctx: Ctx, cat, paths):
    r = UL.import_paths(cat, paths if isinstance(paths, list) else [paths])
    return {"imported": [_brief(cat, it) for it in r["items"]], "errors": r["errors"][:20]}


def _video_track_free(ctx: Ctx, a: float, b: float, prefer_name: str) -> dict:
    """Track video phủ (không phải V1) còn trống trong [a, b]; ưu tiên track tên prefer_name; không có -> tạo mới."""
    vids = [t for t in ctx.p["tracks"] if t["kind"] == "video"]

    def free(t):
        return all(P.clip_end(c) <= a + 1e-3 or float(c["start"]) >= b - 1e-3 for c in t["clips"])
    cands = sorted(vids[1:], key=lambda t: (t.get("name") != prefer_name, vids.index(t)))
    for t in cands:
        if not t.get("locked") and free(t):
            return t
    n = 2
    ids = {t["id"] for t in ctx.p["tracks"]}
    while f"V{n}" in ids:
        n += 1
    t = {"id": f"V{n}", "kind": "video", "name": prefer_name, "clips": []}
    ctx.p["tracks"].append(t)
    return t


def _cut_near(ctx: Ctx, t: float) -> float:
    """Chỗ nối 2 clip trên V1 gần t nhất (trong 1,5 s); không có -> chính t."""
    base = next((x for x in ctx.p["tracks"] if x["kind"] == "video"), None)
    cuts = sorted({float(c["start"]) for c in (base or {}).get("clips", []) if float(c["start"]) > 1e-3})
    best = min(cuts, key=lambda x: abs(x - t), default=None)
    return best if best is not None and abs(best - t) <= 1.5 else t


@command("userlib_place", "Đặt mục thư viện riêng lên timeline: trans = phủ video chuyển cảnh đúng chỗ nối gần 'at' nhất; "
         "luma = chuyển cảnh luma cho clip (vào clip 'clip' hoặc clip V1 bắt đầu gần 'at'); overlay = hiệu ứng phủ từ "
         "'at'; anim = sticker động giữa khung; color = áp mẫu màu cho clip; transp = áp mẫu chuyển cảnh cho clip.",
         {"cat": CAT_ENUM, "id": S("mã mục"), "at": N("giây"), "clip": S("mã clip (luma / color / transp)"),
          "duration": N("thời lượng (luma: giây chuyển; overlay/anim: độ dài, mặc định cả file)")}, ["cat", "id"])
def userlib_place(ctx: Ctx, cat, id, at=0.0, clip=None, duration=None):
    it = UL.get(cat, id)
    at = float(at or 0.0)
    if cat in ("color", "transp", "luma"):
        targets = [clip] if isinstance(clip, str) and clip else list(clip or [])
        if not targets:
            if cat == "color":
                raise KeyError("Chọn clip hình để áp mẫu màu")
            base = next(t for t in ctx.p["tracks"] if t["kind"] == "video")
            cs = [c for c in base["clips"] if float(c["start"]) > 1e-3]
            if not cs:
                raise RuntimeError("Cần ít nhất 2 clip liền nhau trên V1 để chuyển cảnh")
            targets = [min(cs, key=lambda c: abs(float(c["start"]) - at))["id"]]
        for cid in targets:
            tr, c = P.find_clip(ctx.p, cid)
            if tr["kind"] != "video":
                raise RuntimeError(f"{cid} không phải clip hình")
            if cat == "color":
                for k in UL.COLOR_KEYS:
                    c.pop(k, None)
                c.update(P.deep(it["data"]))
            elif cat == "transp":
                c["trans_in"] = P.deep(it["data"])
            else:
                src = UL.path_of("luma", it)
                dst = ctx.sess.assets / "luma" / src.name             # chép theo dự án: mang sang máy khác vẫn dựng
                dst.parent.mkdir(parents=True, exist_ok=True)
                if not dst.is_file():
                    shutil.copy2(src, dst)
                c["trans_in"] = {"kind": UL.luma_key(it["id"]), "duration": float(duration or 0.8),
                                 "softness": float(it.get("softness", 0.15)), "path": str(dst)}
        ctx.label = f"{UL.CAT_LABEL[cat]}: {it['name']}"
        return {"clips": targets, "name": it["name"]}
    mid = _import_path(ctx, UL.path_of(cat, it))
    m = ctx.media(mid)
    full = float(m.get("duration") or 0) if m["kind"] != "image" else 3.0
    d = float(duration) if duration else (full or 3.0)
    if m["kind"] != "image":
        d = min(d, full)
    if cat == "trans":
        cut = _cut_near(ctx, at)
        start = max(0.0, cut - d * float(it.get("cut", 0.5)))
    else:
        start = at
    tr = _video_track_free(ctx, start, start + d, {"trans": "Chuyển cảnh", "overlay": "Hiệu ứng",
                                                    "anim": "Sticker"}[cat])
    pip = {"x": 0.5, "y": 0.5, "scale": 0.35} if cat == "anim" else None
    c = _add_clip(ctx, mid, track=tr["id"], start=start, src_in=0.0, src_out=d if m["kind"] != "image" else d,
                  fit="cover" if cat != "anim" else "contain", role="sfx",
                  mute=not (cat == "trans" and it.get("audio")), name=it["name"], pip=pip)
    if m["kind"] == "image":
        c["duration"] = d
    if it.get("blend") in ("screen", "green"):
        c["blend"] = it["blend"]
        if it.get("key"):
            c["key"] = it["key"]
    if cat == "anim":
        c["anim"] = "pop"
        c["sticker"] = it["name"]
    ctx.label = f"{UL.CAT_LABEL[cat]}: {it['name']}"
    return {"clip": c["id"], "track": tr["id"], "start": round(start, 3), "duration": round(d, 3)}


@command("userlib_save", "Lưu mẫu từ clip đang chỉnh vào thư viện riêng: color = màu (chỉnh sáng/tương phản/bão hòa + LUT), "
         "transp = chuyển cảnh vào clip (kiểu + thời lượng + hướng).",
         {"cat": {"type": "string", "enum": ["color", "transp"]}, "clip": S("mã clip"), "name": S("tên mẫu")},
         ["cat", "clip", "name"], "action")
def userlib_save(ctx: Ctx, cat, clip, name):
    _, c = P.find_clip(ctx.p, clip)
    if cat == "color":
        data = {k: P.deep(c[k]) for k in UL.COLOR_KEYS if c.get(k)}
        if not data:
            raise RuntimeError("Clip chưa chỉnh màu / chưa có bộ lọc để lưu")
    else:
        data = P.deep(c.get("trans_in") or {})
        if not data.get("kind"):
            raise RuntimeError("Clip chưa có chuyển cảnh để lưu")
    return _brief(cat, UL.save_preset(cat, name, data))


@command("userlib_remove", "Xóa mục khỏi thư viện riêng (không đụng dự án đã dùng).", {"cat": CAT_ENUM, "id": S("mã mục")},
         ["cat", "id"], "action")
def userlib_remove(ctx: Ctx, cat, id):
    UL.remove(cat, id)
    return {"removed": id}
