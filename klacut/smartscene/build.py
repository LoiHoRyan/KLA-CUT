"""Dựng timeline từ kế hoạch cảnh (chạy bên trong lệnh -> 1 mục History, Hoàn tác được).

Mỗi clip do Smart Scene tạo có nhãn c["ss"] = {"scene": "s03"} / {"part": "voice"|"music"}.
Dựng lại chỉ những cảnh có mã băm thay đổi (hoặc cảnh được chỉ định); cảnh không đổi giữ nguyên, kể cả chỉnh tay.
Giọng (file) chỉ đặt lại khi file giọng đổi. Không đụng clip không có nhãn Smart Scene.
"""
from __future__ import annotations

from .. import project as P
from . import plan as PL

EPS = 1e-3
LOGO_PIP = {"x": 0.5, "y": 0.085, "scale": 0.24}


def _ensure_track(p: dict, kind: str, tid: str, name: str) -> dict:
    for t in p["tracks"]:
        if t["id"] == tid:
            return t
    t = {"id": tid, "kind": kind, "name": name, "clips": []}
    p["tracks"].append(t)
    return t


def _overlay_track(p: dict) -> dict:
    vt = [t for t in p["tracks"] if t["kind"] == "video"]
    return vt[1] if len(vt) > 1 else _ensure_track(p, "video", "V2", "Logo / B-roll")


def _text_track(p: dict) -> dict:
    return next((t for t in p["tracks"] if t["kind"] == "text"), None) or _ensure_track(p, "text", "T1", "Chu")


def _remove(p: dict, pred) -> list[str]:
    gone = []
    for t in p["tracks"]:
        keep = []
        for c in t["clips"]:
            if pred(c.get("ss") or {}):
                gone.append(c["id"])
            else:
                keep.append(c)
        t["clips"] = keep
    return gone


SAFE_RIGHT = 0.11            # lề phải vùng an toàn 9:16 (khớp qc.SAFE_916)


def fit_size(p: dict, texts: list[str], size: float, x0: float, pad_px: float = 80, center: bool = False) -> float:
    """Cỡ chữ lớn nhất <= size để khối chữ không ra ngoài vùng an toàn (đo bề rộng chữ thật bằng Pillow nếu có)."""
    from ..motion import tw
    W, H = int(p["settings"]["width"]), int(p["settings"]["height"])
    right = SAFE_RIGHT if H > W else 0.05
    sc = min(W, H) / 1080
    avail = (W * (1 - right) - W * x0) if not center else (W * (1 - right - 0.055))
    while size > 30:
        w = max((tw(t, size * sc) for t in texts if t), default=0) + pad_px * sc
        if w <= avail:
            break
        size -= 2
    return size


def _mg(p: dict, sid: str, template: str, start: float, dur: float, **spec) -> dict:
    tr = _text_track(p)
    spec["template"] = template
    c = {"id": P.next_id(p, "g"), "kind": "mg", "text": spec.get("text") or template, "start": float(start),
         "duration": float(dur), "mg": spec, "ss": {"scene": sid}}
    tr["clips"].append(c)
    P.sort_track(tr)
    return c


def _text(p: dict, sid: str, text: str, start: float, dur: float, x: float, y: float, size: int = 60) -> dict:
    tr = _text_track(p)
    c = {"id": P.next_id(p, "t"), "kind": "text", "text": text, "start": float(start), "duration": float(dur),
         "anim": "fade", "style": {"position": "center", "x": x, "y": y, "size": size, "color": "#FFFFFF",
                                   "outline_color": "#000000", "outline": 5, "font": "Segoe UI"},
         "ss": {"scene": sid}}
    tr["clips"].append(c)
    P.sort_track(tr)
    return c


def build_scene(ctx, plan: dict, sc: dict) -> list[str]:
    """Đặt media + chữ trên hình của 1 cảnh. Trả mã các clip đã tạo."""
    from ..commands import _add_clip
    from ..commands_vlog import _import_path
    p = ctx.p
    s, e = float(sc["start"]), float(sc["end"])
    dur = e - s
    m = sc.get("media") or {}
    if not m.get("path"):
        raise RuntimeError(f"Cảnh {sc['id']} chưa có media")
    base = next(t for t in p["tracks"] if t["kind"] == "video")
    for c in base["clips"]:
        if not (c.get("ss") or {}).get("scene") and P.clip_end(c) > s + EPS and float(c["start"]) < e - EPS:
            raise RuntimeError(f"{base['id']} có clip {c['id']} (không thuộc Smart Scene) trong khoảng cảnh {sc['id']} "
                               f"{s:.2f}–{e:.2f}s — dời / xóa clip đó hoặc dùng dự án mới")
    mid = _import_path(ctx, m["path"])
    info = p["media"][mid]
    made = []
    fit = sc.get("fit") or PL.choose_fit(info.get("width"), info.get("height"),
                                         int(p["settings"]["width"]), int(p["settings"]["height"]))
    t, src = s, float(m.get("src_in") or 0.0)
    while t < e - EPS:                     # video ngắn hơn cảnh -> nối lại từ đầu (có đánh dấu loop)
        seg = e - t
        if info["kind"] == "video":
            avail = float(info["duration"]) - src
            if avail < 0.2:
                src, avail = 0.0, float(info["duration"])
            seg = min(seg, avail)
        c = _add_clip(ctx, mid, track=base["id"], start=t, src_in=src, src_out=src + seg, fit=fit, mute=True,
                      role="main", name=f"{sc['id']} {m.get('name', '')}")
        c["ss"] = {"scene": sc["id"], "loop": t > s + EPS}
        if info["kind"] == "image" and (sc.get("kenburns") or {}).get("mode", "in") != "none":
            kb = sc.get("kenburns") or {"mode": "in", "strength": 0.06}
            c["kenburns"] = {"mode": kb.get("mode", "in"), "strength": float(kb.get("strength", 0.06)),
                             "focus_x": 0.5, "focus_y": 0.5}
        made.append(c["id"])
        t += seg
        src = 0.0
    hidden = set(sc.get("overlays_off") or [])
    for o in sc["overlays"]:
        if o["type"] in hidden:
            continue
        if o["type"] == "code":
            t1, t2 = o["text"], o.get("text2") or ""
            made.append(_mg(p, sc["id"], "lower_third", s + 0.05, dur - 0.05, text=t1, text2=t2, x=0.08, y=0.64,
                            size=fit_size(p, [t1], 64, 0.08), font="Segoe UI")["id"])
        elif o["type"] == "price":
            made.append(_mg(p, sc["id"], "price_tag", s + 0.05, dur - 0.05, text=o["text"], x=0.5, y=0.6,
                            size=fit_size(p, [o["text"]], 96, 0.5, 140, center=True), font="Segoe UI")["id"])
            if o.get("label"):
                made.append(_text(p, sc["id"], o["label"], s + 0.05, dur - 0.05, 0.5, 0.49,
                                  int(fit_size(p, [o["label"]], 64, 0.5, 40, center=True)))["id"])
        elif o["type"] == "fact":
            t1, _, t2 = o["text"].partition(" · ")          # ý dài có dấu · -> 2 dòng
            made.append(_mg(p, sc["id"], "lower_third", s + 0.05, dur - 0.05, text=t1, text2=t2, x=0.08, y=0.64,
                            size=fit_size(p, [t1, t2], 60, 0.08), font="Segoe UI")["id"])
        elif o["type"] == "title":
            made.append(_mg(p, sc["id"], "title_pop", s + 0.05, dur - 0.05, text=o["text"], x=0.5, y=0.24,
                            size=fit_size(p, [o["text"]], 92, 0.5, 120, center=True), bg="#101820", font="Segoe UI")["id"])
        elif o["type"] == "contact":
            l1, _, l2 = o["text"].partition("\n")
            made.append(_mg(p, sc["id"], "lower_third", s + 0.05, dur - 0.05, text=l1, text2=l2, x=0.08, y=0.62,
                            size=fit_size(p, [l1], 60, 0.08), font="Segoe UI")["id"])
        elif o["type"] == "logo":
            lid = _import_path(ctx, o["path"])
            tr = _overlay_track(p)
            c = _add_clip(ctx, lid, track=tr["id"], start=s, src_in=0.0, src_out=dur, mute=True, role="sfx",
                          pip=dict(LOGO_PIP), name="Logo")
            c["anim"] = "fade"
            c["ss"] = {"scene": sc["id"]}
            made.append(c["id"])
    return made


def place_voice(ctx, plan: dict) -> list[str]:
    from ..commands import _add_clip
    from ..commands_vlog import _import_path
    p = ctx.p
    _remove(p, lambda ss: ss.get("part") == "voice")
    a1 = P.audio_track(p, "voice")                 # 24/11: giọng -> track GIỌNG ĐỌC
    made = []
    v = plan["voice"]
    if v["mode"] == "file":
        mid = _import_path(ctx, v["path"])
        c = _add_clip(ctx, mid, track=a1["id"], start=0.0, role="voice", mute=False, name="Giọng đọc")
        c["ss"] = {"part": "voice"}
        made.append(c["id"])
    else:
        for sc in plan["scenes"]:
            au = sc["audio"]
            mid = _import_path(ctx, au["path"])
            p["media"][mid]["voice_v2"] = {k: au.get(k) for k in ("engine", "text", "seed", "sha256")}
            c = _add_clip(ctx, mid, track=a1["id"], start=float(sc["start"]), role="voice", mute=False,
                          name=f"{sc['id']} giọng")
            c["ss"] = {"part": "voice", "scene": None, "for": sc["id"]}
            made.append(c["id"])
    return made


def place_music(ctx, plan: dict, total: float) -> list[str]:
    from ..commands import _add_clip
    from ..commands_vlog import _import_path
    p = ctx.p
    _remove(p, lambda ss: ss.get("part") == "music")
    mu = plan.get("music") or {}
    if not mu.get("path"):
        return []
    tr = P.audio_track(p, "music")                 # 24/11: nhạc -> track NHẠC NỀN
    mid = _import_path(ctx, mu["path"])
    md = float(p["media"][mid]["duration"])
    made, t = [], 0.0
    while t < total - EPS:
        seg = min(md, total - t)
        c = _add_clip(ctx, mid, track=tr["id"], start=t, src_in=0.0, src_out=seg, role="music", mute=False,
                      volume=float(mu.get("volume", 0.12)), name="Nhạc nền",
                      fade_in=1.0 if t == 0 else 0.0, fade_out=2.0 if t + seg >= total - EPS else 0.0)
        c["ss"] = {"part": "music"}
        made.append(c["id"])
        t += seg
    return made


def captions_from_plan(plan: dict, max_words: int = 6) -> list[dict]:
    """Phụ đề đúng chữ kịch bản. File giọng: mốc từng chữ đã căn. Voice V2: rải đều trong câu (ước lượng)."""
    from ..align import items_from_lines
    items = []
    if plan["voice"]["mode"] == "file":
        words = plan["alignment"]["words"]
        for sc in plan["scenes"]:
            ws = words[sc["w0"]:sc["w1"]]
            if ws:
                items += items_from_lines([[w["w"] for w in ws]], ws, max_words)
    else:
        for sc in plan["scenes"]:
            toks = sc["text"].split()
            au = sc.get("audio") or {}
            lead = float(((au.get("trim") or {}).get("pad_start_s")) or 0.15)
            a = float(sc["start"]) + lead
            b = float(sc["start"]) + float(au.get("seconds") or (sc["end"] - sc["start"])) - 0.1
            step = max(0.05, (b - a) / max(1, len(toks)))
            ws = [{"w": w, "s": round(a + i * step, 3), "e": round(a + (i + 0.9) * step, 3)} for i, w in enumerate(toks)]
            if ws:
                items += items_from_lines([toks], ws, max_words)
    return items


def build(ctx, plan: dict, only: list[str] | None = None, force: bool = False) -> dict:
    p = ctx.p
    built = plan.setdefault("built", {})
    ids = {sc["id"] for sc in plan["scenes"]}
    # cảnh đã bị xóa khỏi kế hoạch -> gỡ clip
    stale = {ss for t in p["tracks"] for c in t["clips"] for ss in [(c.get("ss") or {}).get("scene")] if ss} - ids
    for sid in stale:
        _remove(p, lambda ss, sid=sid: ss.get("scene") == sid)
        built.pop(sid, None)
    todo = []
    for sc in plan["scenes"]:
        h = PL.scene_hash(sc)
        exists = any((c.get("ss") or {}).get("scene") == sc["id"] for t in p["tracks"] for c in t["clips"])
        if force or (only and sc["id"] in only) or built.get(sc["id"]) != h or not exists:
            todo.append((sc, h))
    for sc, _h in todo:                    # gỡ hết trước rồi mới đặt (tránh chồng clip khi mốc cảnh dời)
        _remove(p, lambda ss, sid=sc["id"]: ss.get("scene") == sid)
    made = {}
    for sc, h in todo:
        made[sc["id"]] = build_scene(ctx, plan, sc)
        built[sc["id"]] = h
    vh = PL.sha1_json([plan["voice"].get("sha256")] + [(sc.get("audio") or {}).get("sha256") for sc in plan["scenes"]]
                      + ([sc["start"] for sc in plan["scenes"]] if plan["voice"]["mode"] != "file" else []))
    voice_exists = any((c.get("ss") or {}).get("part") == "voice" for t in p["tracks"] for c in t["clips"])
    voice_placed = False
    if force or built.get("_voice") != vh or not voice_exists:
        place_voice(ctx, plan)
        built["_voice"] = vh
        voice_placed = True
    total = float(plan["scenes"][-1]["end"])
    mh = PL.sha1_json([(plan.get("music") or {}).get("path"), (plan.get("music") or {}).get("volume"), total])
    if built.get("_music") != mh or force:
        place_music(ctx, plan, total)
        built["_music"] = mh
    if plan.get("captions", True):
        p["captions"]["items"] = captions_from_plan(plan)
        p["captions"]["style"]["font"] = "Segoe UI"
    return {"rebuilt": [sc["id"] for sc, _ in todo], "kept": [sc["id"] for sc in plan["scenes"]
                                                             if sc["id"] not in {x["id"] for x, _ in todo}],
            "clips": made, "voice_replaced": voice_placed, "duration": round(total, 3)}
