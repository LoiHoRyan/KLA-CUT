"""Lệnh cho vlog / review sản phẩm đã có sẵn tiếng nói: auto cắt, SFX, nhạc nền, motion graphics, preset phụ đề."""
from __future__ import annotations

from pathlib import Path

from . import media as M, motion, project as P, sfx as SFX
from .commands import (A, B, I, N, O, S, Ctx, _add_clip, _brief, _r, command, captions_generate)
from .subtitles import CAPTION_PRESETS

FILLERS_VI = ["ừm", "ừ", "ờ", "à", "ơ", "ê", "hừm", "ưm", "uhm", "um", "uh", "ầy", "ờm", "ừmm", "ừm."]


# ------------------------------------------------------------------ tiện ích
def content_end(p: dict) -> float:
    """Hết phần hình (video + chữ). SFX/nhạc không được dài hơn mốc này."""
    return max(P.timeline_duration(p), 0.0)


def _import_path(ctx: Ctx, path: Path | str) -> str:
    info = M.probe(path)
    ex = next((k for k, v in ctx.p["media"].items() if v["path"] == info["path"]), None)
    if ex:
        return ex
    mid = P.next_id(ctx.p, "m")
    ctx.p["media"][mid] = info
    return mid


def _ensure_track(ctx: Ctx, kind: str, tid: str, name: str) -> dict:
    for t in ctx.p["tracks"]:
        if t["id"] == tid:
            return t
    t = {"id": tid, "kind": kind, "name": name, "clips": []}
    ctx.p["tracks"].append(t)
    return t


def _first_audio_track(ctx: Ctx) -> dict:
    """Nhạc nền -> track NHẠC NỀN (24/11: theo vai trò, không còn 'track audio đầu tiên')."""
    return P.audio_track(ctx.p, "music")


def _sfx_track(ctx: Ctx) -> dict:
    return P.audio_track(ctx.p, "sfx")


def _clear_auto(tr: dict, tag: str) -> int:
    n = len(tr["clips"])
    tr["clips"] = [c for c in tr["clips"] if c.get("auto") != tag]
    return n - len(tr["clips"])


def _sfx_label(name: str) -> str:
    if name.startswith("lib:"):
        from . import audiolib
        it = audiolib.get(name)
        return it["name"] if it else name
    return name


def _place_sfx(ctx: Ctx, name: str, at: float, volume: float, tag: str | None = None, align_peak: bool = True):
    f, peak = SFX.resolve(name, ctx.sess.dir)
    mid = _import_path(ctx, f)
    m = ctx.p["media"][mid]
    start = at - (peak if align_peak else 0.0)
    src_in = 0.0
    if start < 0:
        src_in, start = -start, 0.0
    limit = content_end(ctx.p) - start
    avail = float(m["duration"]) - src_in
    if limit <= 0.05 or avail <= 0.03:
        return None
    # file SFX thư viện có thể dài cả chục giây (nhiều tiếng whoosh nối nhau) -> chỉ lấy 1 tiếng quanh đỉnh: tối đa
    # 1,2 s sau đỉnh, cả clip ≤ 3 s, có fade out (không cụt tiếng, không kéo dài lệch hình)
    keep = min(3.0, max(0.6, (peak - src_in if align_peak else 0.0) + 1.2))
    c = _add_clip(ctx, mid, track=_sfx_track(ctx)["id"], start=start, src_in=src_in,
                  src_out=src_in + min(avail, limit, keep), volume=volume, role="sfx", name=f"SFX {_sfx_label(name)}")
    if avail > keep + 0.05:
        c["fade_out"] = 0.15
    if tag:
        c["auto"] = tag
    return c


def _subtract(ranges, cuts):
    out = []
    for a, b in ranges:
        parts = [(a, b)]
        for ca, cb in cuts:
            nxt = []
            for x, y in parts:
                if cb <= x or ca >= y:
                    nxt.append((x, y))
                else:
                    if ca > x:
                        nxt.append((x, ca))
                    if cb < y:
                        nxt.append((cb, y))
            parts = nxt
        out += parts
    return out


# ------------------------------------------------------------------ SFX
@command("sfx_list", "Liệt kê SFX có sẵn (tự tạo) và SFX riêng của bạn (~/.klacut/sfx hoặc <dự án>/sfx).", kind="query")
def sfx_list(ctx: Ctx):
    return {"sfx": SFX.list_sfx(ctx.sess.dir)}


@command("sfx_add", "Chèn 1 hiệu ứng âm thanh (SFX) tại thời điểm 'at'. Mặc định căn ĐỈNH của SFX trùng 'at'.",
         {"name": S("tên SFX (xem sfx_list) hoặc đường dẫn file"), "at": N("giây trên timeline"),
          "volume": N("0-4, mặc định 0.8"), "align_peak": B("căn đỉnh SFX vào 'at' (mặc định true)")}, ["name", "at"])
def sfx_add(ctx: Ctx, name, at, volume=0.8, align_peak=True):
    c = _place_sfx(ctx, name, float(at), float(volume), align_peak=bool(align_peak))
    if not c:
        raise RuntimeError("SFX nằm ngoài phần hình của timeline")
    ctx.label = f"Thêm SFX {name}"
    return _brief(c)


_MG_SFX = {"lower_third": "whoosh_fast", "title_pop": "swoosh_up", "callout": "pop", "price_tag": "cash",
           "rating": "ding", "bullets": "click", "badge": "bubble", "highlight_box": "click", "arrow": "pop"}


@command("sfx_auto", "TỰ ĐỘNG chèn SFX vào các điểm nhấn: cắt gắt (cuts), B-roll xuất hiện (broll), chữ (text), "
         "motion graphics (mg), dấu mốc (markers). Chạy lại sẽ thay các SFX tự động trước đó.",
         {"on": A("điểm nhấn: cuts, broll, text, mg, markers (mặc định broll,text,mg)"),
          "volume": N("mặc định 0.6"), "min_gap": N("giãn cách tối thiểu giữa 2 SFX (giây), mặc định 0.6"),
          "max_count": I("tối đa bao nhiêu SFX (0 = không giới hạn)"),
          "cut_sfx": S("SFX cho cắt gắt, mặc định whoosh_fast"), "broll_sfx": S("mặc định whoosh"),
          "text_sfx": S("mặc định pop"), "marker_sfx": S("mặc định click"),
          "replace": B("xóa SFX tự động cũ trước, mặc định true"),
          "use_library": B("lấy tiếng từ thư viện SFX của bạn (nếu đã nối), mặc định true")})
def sfx_auto(ctx: Ctx, on=None, volume=0.6, min_gap=0.6, max_count=0, cut_sfx="whoosh_fast", broll_sfx="whoosh",
             text_sfx="pop", marker_sfx="click", replace=True, use_library=True):
    on = [x.strip().lower() for x in (on or ["broll", "text", "mg"])]
    tr = _sfx_track(ctx)
    removed = _clear_auto(tr, "sfx_auto") if replace else 0
    ev: list[tuple[float, str, int]] = []   # (thời điểm, sfx, độ ưu tiên: nhỏ = quan trọng)
    vids = [t for t in ctx.p["tracks"] if t["kind"] == "video"]
    if "cuts" in on and vids:
        prev = None
        for c in sorted(vids[0]["clips"], key=lambda c: c["start"]):
            if prev and abs(float(c["start"]) - P.clip_end(prev)) < 0.05:
                continuous = c["media"] == prev["media"] and abs(float(c["src_in"]) - float(prev["src_out"])) < 0.05
                if not continuous:
                    ev.append((float(c["start"]), cut_sfx, 3))
            prev = c
    for t in vids[1:]:
        for c in t["clips"]:
            if c.get("textart"):
                name = c["textart"].get("sfx") or "cash"
                if "mg" in on and name != "none":
                    ev.append((float(c["start"]) + 0.12, name, 0))
            elif "broll" in on:
                ev.append((float(c["start"]), broll_sfx, 1))
    for t in ctx.p["tracks"]:
        if t["kind"] != "text":
            continue
        for c in t["clips"]:
            if c.get("kind") == "mg" and "mg" in on:
                name = _MG_SFX.get((c.get("mg") or {}).get("template"))
                if name:
                    ev.append((float(c["start"]) + 0.12, name, 0))
            elif c.get("kind") == "text" and "text" in on:
                ev.append((float(c["start"]), text_sfx, 2))
    if "markers" in on:
        for mk in ctx.p.get("markers", []):
            ev.append((float(mk["time"]), marker_sfx, 2))
    ev.sort(key=lambda e: (e[0], e[2]))
    kept: list[tuple[float, str, int]] = []
    for e in ev:
        if kept and e[0] - kept[-1][0] < float(min_gap):
            if e[2] < kept[-1][2]:
                kept[-1] = e
            continue
        kept.append(e)
    if max_count and len(kept) > int(max_count):
        kept = sorted(sorted(kept, key=lambda e: e[2])[:int(max_count)])
    added = []
    lib_ok = False
    if use_library:
        try:
            from . import audiolib
            lib_ok = bool(audiolib.load()["items"])
        except Exception:
            lib_ok = False
    for k, (t, name, _) in enumerate(kept):
        if lib_ok and not name.startswith("lib:"):
            it = audiolib.pick_for_role(name, seed=k)
            if it:
                name = "lib:" + it["id"]
        c = _place_sfx(ctx, name, t, float(volume), tag="sfx_auto")
        if c:
            added.append({"at": _r(t), "sfx": name, "id": c["id"]})
    ctx.label = f"Tự động SFX ({len(added)})"
    return {"added": added, "replaced": removed}


# ------------------------------------------------------------------ nhạc nền
@command("music_add", "Chèn nhạc nền phủ hết video (tự lặp nếu ngắn, cắt nếu dài, fade vào/ra). Nhạc tự hạ khi có tiếng nói.",
         {"media": S("mã media đã import"), "path": S("hoặc đường dẫn file nhạc"),
          "library": S("hoặc id nhạc trong thư viện của bạn (lib:xxxx, tìm bằng sfx_search kind=music)"),
          "start": N("giây bắt đầu, mặc định 0"),
          "end": N("giây kết thúc, mặc định hết video"), "volume": N("0-4, mặc định 0.18"),
          "fade_in": N("giây, mặc định 1"), "fade_out": N("giây, mặc định 2"), "loop": B("lặp nếu nhạc ngắn, mặc định true"),
          "src_in": N("bắt đầu từ giây thứ mấy của bài nhạc, mặc định 0"), "replace": B("thay nhạc nền cũ, mặc định true")})
def music_add(ctx: Ctx, media=None, path=None, library=None, start=0.0, end=None, volume=0.18, fade_in=1.0, fade_out=2.0,
              loop=True, src_in=0.0, replace=True):
    if library:
        from . import audiolib
        it = audiolib.get(library)
        if not it:
            raise KeyError(f"Không thấy '{library}' trong thư viện")
        path = it["path"]
    if not media and not path:
        raise KeyError("Cần 'media', 'path' hoặc 'library'")
    mid = media or _import_path(ctx, path)
    m = ctx.media(mid)
    if m["kind"] != "audio" and not m.get("has_audio"):
        raise RuntimeError("File này không có âm thanh")
    tr = _first_audio_track(ctx)
    if replace:
        _clear_auto(tr, "music")
    end = float(end) if end is not None else content_end(ctx.p)
    start = float(start)
    if end - start < 0.2:
        raise RuntimeError("Timeline chưa có hình, hãy dựng clip trước rồi mới thêm nhạc nền")
    t, a = start, float(src_in)
    added = []
    guard = 0
    while t < end - 0.02 and guard < 200:
        guard += 1
        take = min(float(m["duration"]) - a, end - t)
        if take < 0.1:
            if not loop:
                break
            a = 0.0
            continue
        c = _add_clip(ctx, mid, track=tr["id"], start=t, src_in=a, src_out=a + take, volume=float(volume),
                      role="music", name="Nhạc nền")
        c["auto"] = "music"
        added.append(c)
        t += take
        a = 0.0
        if not loop:
            break
    if added:
        added[0]["fade_in"] = min(float(fade_in), P.clip_duration(added[0]))
        added[-1]["fade_out"] = min(float(fade_out), P.clip_duration(added[-1]))
    ctx.label = f"Thêm nhạc nền ({len(added)} đoạn)"
    return {"clips": [c["id"] for c in added], "covers": [_r(start), _r(t)]}


# ------------------------------------------------------------------ B-roll
@command("broll_add", "Chèn B-roll/ảnh sản phẩm toàn khung đè lên video chính (track V2), giữ nguyên tiếng gốc bên dưới.",
         {"media": S("mã media"), "at": N("giây trên timeline"), "duration": N("giây, mặc định 3"),
          "src_in": N("điểm vào trong file nguồn, mặc định 0"), "fit": {"type": "string", "enum": ["cover", "contain", "blur"],
                                                                       "description": "mặc định cover"},
          "zoom": N(">=1"), "focus_x": N("0-1"), "focus_y": N("0-1")}, ["media", "at"])
def broll_add(ctx: Ctx, media, at, duration=3.0, src_in=0.0, fit="cover", zoom=1.0, focus_x=0.5, focus_y=0.5):
    m = ctx.media(media)
    tr = next((t for t in ctx.p["tracks"] if t["kind"] == "video" and t["id"] != "V1"), None) \
        or _ensure_track(ctx, "video", "V2", "B-roll")
    dur = float(duration)
    if m["kind"] == "video":
        dur = min(dur, float(m["duration"]) - float(src_in))
    c = _add_clip(ctx, media, track=tr["id"], start=float(at), src_in=float(src_in), src_out=float(src_in) + dur,
                  fit=fit, zoom=float(zoom), focus_x=float(focus_x), focus_y=float(focus_y), role="sfx", mute=True)
    ctx.label = f"B-roll {c['id']}"
    return _brief(c)


# ------------------------------------------------------------------ auto cắt vlog
@command("auto_vlog_cut", "TỰ ĐỘNG cắt vlog/review có sẵn tiếng nói: bỏ khoảng lặng, (tùy chọn) bỏ từ đệm 'ừm/à/ờ', "
         "zoom nhẹ xen kẽ để che chỗ nhảy (jump-cut), fade 15ms để không bị tiếng 'tách'. "
         "Chạy TRƯỚC khi tạo phụ đề.",
         {"clip": S("mã clip cần cắt (vd. c1)"), "noise_db": N("ngưỡng im lặng dB, mặc định -33"),
          "min_silence": N("khoảng lặng tối thiểu bị cắt (giây), mặc định 0.45"),
          "pad": N("giữ thêm ở mỗi đầu đoạn (giây), mặc định 0.08 - tăng lên 0.15 cho nhịp thong thả"),
          "min_keep": N("đoạn ngắn hơn số này bị bỏ (giây), mặc định 0.35"),
          "zoom_alt": N("zoom xen kẽ (vd. 1.12) để che jump-cut; chỉ có tác dụng khi fit=cover; mặc định 1 = tắt"),
          "fillers": B("bỏ từ đệm bằng Whisper (cần faster-whisper), mặc định false"),
          "filler_words": A("từ đệm cần bỏ, mặc định ừm/ừ/ờ/à/ơ/..."), "language": S("mặc định vi"),
          "model": S("model whisper")}, ["clip"])
def auto_vlog_cut(ctx: Ctx, clip, noise_db=-33.0, min_silence=0.45, pad=0.08, min_keep=0.35, zoom_alt=1.0,
                  fillers=False, filler_words=None, language=None, model=None):
    from . import analysis
    tr, c = P.find_clip(ctx.p, clip)
    m = ctx.media(c["media"])
    if not m["has_audio"]:
        raise RuntimeError("Clip không có âm thanh, không thể tìm khoảng lặng")
    a0, b0 = float(c["src_in"]), float(c["src_out"])
    rng = analysis.speech_ranges(m["path"], a0, b0, float(noise_db), float(min_silence), float(pad), float(min_keep))
    if not rng:
        raise RuntimeError("Không tìm thấy đoạn có tiếng (thử tăng noise_db, vd. -40)")
    filler_found = 0
    if fillers:
        from .transcribe import transcribe_range
        norm = lambda w: "".join(ch for ch in w.lower() if ch.isalpha())
        want = {norm(x) for x in (filler_words or FILLERS_VI)}
        words = transcribe_range(m["path"], a0, b0, language, model)
        cuts = [(w["s"] - 0.03, w["e"] + 0.06) for w in words if norm(w["w"]) in want]
        filler_found = len(cuts)
        rng = [(a, b) for a, b in _subtract(rng, cuts) if b - a >= min(float(min_keep), 0.25)]
        if not rng:
            raise RuntimeError("Sau khi bỏ từ đệm không còn đoạn nào")
    start, old = float(c["start"]), P.clip_duration(c)
    tr["clips"].remove(c)
    new, t = [], start
    za = max(1.0, float(zoom_alt))
    for i, (a, b) in enumerate(rng):
        n = P.deep(c)
        n["id"] = P.next_id(ctx.p, "c")
        n["start"], n["src_in"], n["src_out"] = t, a, b
        n["fade_in"] = n["fade_out"] = 0.015
        if za > 1.0 and i % 2 == 1:
            n["zoom"] = za * float(c.get("zoom", 1.0))
        tr["clips"].append(n)
        new.append(n["id"])
        t = P.clip_end(n)
    delta = old - (t - start)
    for o in tr["clips"]:
        if o["id"] not in new and float(o["start"]) >= start + old - 1e-6:
            o["start"] = float(o["start"]) - delta
    P.sort_track(tr)
    warn = None
    if za > 1.0 and c.get("fit", "cover") != "cover":
        warn = "zoom_alt chỉ có tác dụng khi fit=cover (clip đang dùng fit=%s)" % c.get("fit")
    ctx.label = f"Auto cắt vlog {clip}: -{_r(delta)}s"
    r = {"segments": len(new), "removed_seconds": _r(delta), "new_duration": _r(t - start),
         "clips": new[:60]}
    if fillers:
        r["fillers_removed"] = filler_found
    if warn:
        r["warning"] = warn
    return r


# ------------------------------------------------------------------ motion graphics
MG_PARAMS = {
    "template": {"type": "string", "enum": list(motion.TEMPLATES), "description": "mẫu (xem mg_templates)"},
    "text": S("chữ chính (tên / tiêu đề / giá / nhãn)"), "text2": S("chữ phụ; với bullets: 'ý 1|ý 2|ý 3'"),
    "start": N("giây bắt đầu"), "duration": N("thời lượng giây (mặc định theo mẫu)"),
    "x": N("0-1 vị trí ngang"), "y": N("0-1 vị trí dọc"), "w": N("0-1 rộng (highlight_box)"), "h": N("0-1 cao (highlight_box)"),
    "tx": N("0-1 điểm cần chỉ (callout)"), "ty": N("0-1 điểm cần chỉ (callout)"),
    "color": S("#RRGGBB màu nhấn"), "bg": S("#RRGGBB màu nền"), "text_color": S("#RRGGBB màu chữ"),
    "size": N("cỡ chữ/kích thước (theo khung 1080)"), "value": N("điểm sao 0-5 (rating)"),
    "icon": S("bullets: check|cross|dot; counter: eye|heart|star|up|none; icon / diagram grid: tên icon nét mảnh "
              "(xem mg_templates hoặc icon_list: person, people, calendar, camera, eye, scissors, check, cross, play, idea, "
              "clock, gear, phone, monitor, prompt, chat, question, star, heart, flag, target, arrow, trend, film, mic, "
              "music, home, shop, truck, box, tag, percent, wrench, hammer, shirt, racket, shuttle, bearing, lock, bolt, "
              "search, warning, factory, rocket, money2, like, ban, doc, money, card, chart, bell, cart)"),
    "layout": {"type": "string", "enum": ["stagger", "center", "left", "flow", "timeline", "compare", "checklist", "grid",
                                          "icons"],
               "description": "editorial/explainer: stagger|center|left; diagram: flow|timeline|compare|checklist|grid|icons"},
    "shape": {"type": "string", "enum": ["circle", "underline", "double", "cross", "arrow", "box", "card", "ring", "phone"],
              "description": "scribble: circle|underline|double|cross|arrow|box; frame: card|ring|phone"},
    "pick": N("diagram grid: số thứ tự ô được nhấn (1 = ô đầu)"),
    "glow": B("icon: quầng sáng (mặc định bật)"),
    "dir": {"type": "string", "enum": ["down", "up", "left", "right"], "description": "arrow"},
    "position": {"type": "string", "enum": ["top", "bottom"], "description": "progress_bar"}, "font": S("font"),
    "items": A("bullets: danh sách ý (thay cho text2); data_table: 'nhãn|giá trị|ghi chú'; diagram: các thành phần "
               "('icon:nhãn' với flow/timeline/icons, 'cột A|cột B' với compare — '+ ' = ✓, '- ' = ✗)"),
    "tf_x": N("dời cả khối theo ngang (0-1 bề rộng khung)"), "tf_y": N("dời cả khối theo dọc (0-1 chiều cao khung)"),
    "tf_k": N("tỷ lệ cả khối (1 = gốc)"), "tf_rot": N("xoay cả khối, độ (chiều kim đồng hồ)"),
}
_TF_KEYS = {"tf_x": "x", "tf_y": "y", "tf_k": "k", "tf_rot": "rot"}


def _put_tf(spec: dict, kw: dict) -> None:
    """Dời / tỷ lệ / xoay cả khối mẫu (xem mg_transform.py). Về đúng gốc -> bỏ khóa tf (dự án gọn như cũ)."""
    t = dict(spec.get("tf") or {})
    hit = False
    for k, name in _TF_KEYS.items():
        v = kw.pop(k, None)
        if v is None:
            continue
        hit = True
        v = float(v)
        if name == "k":
            v = max(0.05, min(20.0, v))
        elif name == "rot":
            v = ((v + 180.0) % 360.0) - 180.0
        t[name] = round(v, 6)
    if not hit:
        return
    from . import mg_transform as MT
    full = MT.tf_of({"tf": t})
    if MT.is_identity(full):
        spec.pop("tf", None)
    else:
        spec["tf"] = {k: full[k] for k in ("x", "y", "k", "rot")}
_MG_KEYS = [k for k in MG_PARAMS if k not in ("start", "duration", "items")]


@command("mg_templates", "Liệt kê các mẫu motion graphics và cách dùng.", kind="query")
def mg_templates(ctx: Ctx):
    return {"templates": [{"name": n, "default_duration": d, "desc": desc} for n, (_f, d, desc) in motion.TEMPLATES.items()]}


@command("mg_add", "Thêm motion graphics (thanh tên, tiêu đề, callout, thẻ giá, sao, ưu/nhược điểm, huy hiệu, khung nhấn, mũi tên, "
         "thanh tiến trình, icon nét mảnh tự vẽ, CẢNH SƠ ĐỒ explainer template=diagram layout=flow|timeline|compare|"
         "checklist|grid|icons, khung frame) lên video. Màu mặc định = màu chủ đạo dự án (theme_set).",
         MG_PARAMS, ["template", "start"])
def mg_add(ctx: Ctx, template, start, duration=None, items=None, **kw):
    if template not in motion.TEMPLATES:
        raise KeyError(f"Mẫu '{template}' không có. Có: {list(motion.TEMPLATES)}")
    tfkw = {k: kw.pop(k) for k in list(kw) if k in _TF_KEYS}
    spec = {k: v for k, v in kw.items() if v is not None}
    _put_tf(spec, tfkw)
    spec["template"] = template
    if items:
        if template in ("data_table", "diagram"):
            spec["items"] = [str(x) for x in items]
        else:
            spec["text2"] = "|".join(items)
    tr = next((t for t in ctx.p["tracks"] if t["kind"] == "text"), None) or _ensure_track(ctx, "text", "T1", "Chu")
    dur = float(duration) if duration is not None else motion.TEMPLATES[template][1]
    c = {"id": P.next_id(ctx.p, "g"), "kind": "mg", "text": spec.get("text") or template, "start": float(start),
         "duration": dur, "mg": spec}
    tr["clips"].append(c)
    P.sort_track(tr)
    ctx.label = f"MG {template}"
    return _brief(c)


@command("mg_set", "Sửa motion graphics đã thêm (đổi chữ, màu, vị trí, thời gian...).",
         {"clip": S("mã (g1...)"), **{k: v for k, v in MG_PARAMS.items() if k != "template"}}, ["clip"])
def mg_set(ctx: Ctx, clip, items=None, **kw):
    _, c = P.find_clip(ctx.p, clip)
    if c.get("kind") != "mg":
        raise RuntimeError(f"{clip} không phải motion graphics")
    for k in ("start", "duration"):
        if kw.get(k) is not None:
            c[k] = float(kw.pop(k))
        else:
            kw.pop(k, None)
    _put_tf(c["mg"], kw)
    for k, v in kw.items():
        if v is not None:
            c["mg"][k] = v
    if items:
        if c["mg"].get("template") in ("data_table", "diagram"):
            c["mg"]["items"] = [str(x) for x in items]
        else:
            c["mg"]["text2"] = "|".join(items)
    c["text"] = c["mg"].get("text") or c["mg"]["template"]
    ctx.label = f"Sửa MG {clip}"
    return _brief(c)


# ------------------------------------------------------------------ chữ nghệ thuật 3D
TEXTART_PARAMS = {
    "text": S("chữ cần vẽ, vd. 200K, 299.000đ, -50%, SALE"),
    "start": N("giây bắt đầu"), "duration": N("thời lượng giây, mặc định 3"),
    "style": {"type": "string", "enum": ["gold", "silver", "red", "neon", "green"], "description": "kiểu, mặc định gold (vàng 3D)"},
    "x": N("0-1 tâm ngang, mặc định 0.5"), "y": N("0-1 tâm dọc, mặc định 0.62"),
    "width": N("bề rộng theo khung (0-1), mặc định 0.7"),
    "anim": {"type": "string", "enum": ["pop", "zoom", "slide", "fade", "none"], "description": "hiệu ứng xuất hiện, mặc định pop"},
    "italic": B("nghiêng"), "font": S("đường dẫn/tên file font (mặc định Arial Black)"),
    "sfx": S("SFX đi kèm: cash (mặc định), pop, hit, ding... hoặc 'none'"),
}


def _textart_media(ctx: Ctx, text, style, font, italic) -> str:
    from . import textart
    f = ctx.sess.assets / "textart" / textart.cache_name(text, style, font, bool(italic))
    if not f.exists():
        textart.render(text, f, style=style, size=320, font=font, italic=bool(italic))
    return _import_path(ctx, f)


@command("textart_add", "Chèn CHỮ NGHỆ THUẬT 3D (vàng/bạc/đỏ/neon/xanh) nảy ra trên video: giá tiền, % giảm, SALE... "
         "Vẽ được mọi nội dung (200K, 299.000đ, GIẢM 30%).", TEXTART_PARAMS, ["text", "start"])
def textart_add(ctx: Ctx, text, start, duration=3.0, style="gold", x=0.5, y=0.62, width=0.7, anim="pop",
                italic=False, font=None, sfx="cash"):
    mid = _textart_media(ctx, text, style, font, italic)
    tr = _ensure_track(ctx, "video", "V3", "Chữ 3D / sticker")
    c = _add_clip(ctx, mid, track=tr["id"], start=float(start), src_in=0.0, src_out=float(duration), fit="contain",
                  role="sfx", mute=True, name=f"3D {text}",
                  pip={"x": float(x), "y": float(y), "scale": max(0.05, min(1.0, float(width)))})
    c["anim"] = anim
    c["textart"] = {"text": text, "style": style, "italic": bool(italic), "font": font, "sfx": sfx or "none"}
    if sfx and sfx != "none":
        _place_sfx(ctx, sfx, float(start) + 0.12, 0.7, tag="sfx_auto")
    ctx.label = f"Chữ 3D '{text}'"
    return {**_brief(c), "media": mid}


@command("textart_set", "Sửa chữ nghệ thuật 3D đã chèn (đổi chữ/kiểu/vị trí/thời gian/hiệu ứng). Tự vẽ lại ảnh.",
         {"clip": S("mã clip chữ 3D"), **{k: v for k, v in TEXTART_PARAMS.items() if k != "sfx"}}, ["clip"])
def textart_set(ctx: Ctx, clip, **kw):
    _, c = P.find_clip(ctx.p, clip)
    ta = c.get("textart")
    if not ta:
        raise RuntimeError(f"{clip} không phải chữ nghệ thuật 3D")
    for k in ("text", "style", "italic", "font"):
        if kw.get(k) is not None:
            ta[k] = kw[k]
    if any(kw.get(k) is not None for k in ("text", "style", "italic", "font")):
        c["media"] = _textart_media(ctx, ta["text"], ta["style"], ta.get("font"), ta.get("italic"))
        c["name"] = f"3D {ta['text']}"
    if kw.get("start") is not None:
        c["start"] = float(kw["start"])
    if kw.get("duration") is not None:
        c["src_in"], c["src_out"] = 0.0, float(kw["duration"])
    for k, pk in (("x", "x"), ("y", "y"), ("width", "scale")):
        if kw.get(k) is not None:
            c["pip"][pk] = float(kw[k])
    if kw.get("anim"):
        c["anim"] = kw["anim"]
    ctx.label = f"Sửa chữ 3D {clip}"
    return _brief(c)


# ------------------------------------------------------------------ preset phụ đề
@command("captions_preset", "Áp bộ kiểu phụ đề có hiệu ứng: " + ", ".join(CAPTION_PRESETS) + ".",
         {"name": {"type": "string", "enum": list(CAPTION_PRESETS), "description": "tên preset"},
          "emphasis": A("từ khóa cần nhấn thêm (tên sản phẩm, giá)")}, ["name"])
def captions_preset(ctx: Ctx, name, emphasis=None):
    if name not in CAPTION_PRESETS:
        raise KeyError(f"Preset '{name}' không có. Có: {list(CAPTION_PRESETS)}")
    st = ctx.p["captions"]["style"]
    keep = {k: st[k] for k in ("pos_x", "pos_y", "pos_user") if k in st} if st.get("pos_user") else {}
    for k in ("pos_x", "pos_y", "anim", "sub_font", "glow", "glow_color", "main_words", "sub_ratio", "main_upper",
              "label", "max_width", "sub_upper", "emphasis_color"):
        st.pop(k, None)                          # bỏ thông số riêng của mẫu trước (mẫu mới tự đặt lại)
    st.update(CAPTION_PRESETS[name])
    st.update(keep)
    if emphasis:
        st["emphasis"] = list(emphasis)
    ctx.label = f"Preset phụ đề {name}"
    from .caption_ai import pending
    return {**st, "ai_pending": len(pending(ctx.p))}     # chữ 2 tầng: giao diện chạy AI chia thẻ ở nền


# ------------------------------------------------------------------ một chạm
@command("vlog_auto", "MỘT CHẠM cho vlog/review có sẵn tiếng nói: cắt khoảng lặng → phụ đề hiệu ứng → SFX tự động → nhạc nền. "
         "Mỗi bước có thể tắt. Nên cho người dùng xem bản nháp sau đó.",
         {"clip": S("clip video chính (vd. c1) - đã đặt trên V1"), "silence": B("cắt khoảng lặng, mặc định true"),
          "fillers": B("bỏ từ đệm ừm/à/ờ, mặc định false"), "zoom_alt": N("zoom xen kẽ che jump-cut, vd. 1.1; mặc định 1.1"),
          "captions": B("tạo phụ đề Whisper, mặc định true"),
          "caption_preset": {"type": "string", "enum": list(CAPTION_PRESETS), "description": "mặc định tiktok_pop"},
          "emphasis": A("từ khóa cần nhấn trong phụ đề"), "sfx": B("chèn SFX tự động, mặc định true"),
          "music": S("đường dẫn file nhạc nền (bỏ trống = không thêm)"), "music_volume": N("mặc định 0.18"),
          "language": S("mặc định vi")}, ["clip"])
def vlog_auto(ctx: Ctx, clip, silence=True, fillers=False, zoom_alt=1.1, captions=True, caption_preset="tiktok_pop",
              emphasis=None, sfx=True, music=None, music_volume=0.18, language=None):
    out: dict = {}
    if silence:
        out["cut"] = auto_vlog_cut(Ctx(ctx.sess, ctx.p, ctx.actor), clip, zoom_alt=zoom_alt, fillers=fillers, language=language)
    if captions:
        captions_preset(Ctx(ctx.sess, ctx.p, ctx.actor), caption_preset, emphasis)
        out["captions"] = captions_generate(Ctx(ctx.sess, ctx.p, ctx.actor), language=language)
    if music:
        out["music"] = music_add(Ctx(ctx.sess, ctx.p, ctx.actor), path=music, volume=music_volume)
    if sfx:
        out["sfx"] = sfx_auto(Ctx(ctx.sess, ctx.p, ctx.actor), on=["cuts"] if not any(
            t["kind"] == "text" and t["clips"] for t in ctx.p["tracks"]) else ["cuts", "broll", "text", "mg"],
            min_gap=1.5)
    ctx.label = "Vlog auto"
    return out


# ------------------------------------------------------------------ căn phụ đề theo kịch bản
@command("captions_align_script", "Căn KỊCH BẢN/LỜI có sẵn vào giọng nói: phụ đề dùng đúng chữ trong kịch bản (đúng chính tả "
         "tên sản phẩm, thương hiệu), thời gian theo giọng thật. Mỗi dòng kịch bản = 1 câu phụ đề. "
         "Nếu chưa có phụ đề Whisper thì tự chạy captions_generate trước.",
         {"text": S("nội dung kịch bản (mỗi câu một dòng; dòng [Nhãn] bị bỏ qua)"), "path": S("hoặc file .txt kịch bản"),
          "max_words": I("tối đa số chữ mỗi câu phụ đề, mặc định 10"), "language": S("mặc định vi"),
          "regenerate": B("chạy lại Whisper dù đã có phụ đề")})
def captions_align_script(ctx: Ctx, text=None, path=None, max_words=10, language=None, regenerate=False):
    from .align import align, items_from_lines, parse_script
    if not text and not path:
        raise KeyError("Cần 'text' hoặc 'path'")
    if path:
        f = Path(path).expanduser()
        if not f.is_absolute():
            f = ctx.sess.dir / f
        text = f.read_text(encoding="utf-8-sig")
    lines = parse_script(text)
    if not lines:
        raise RuntimeError("Kịch bản trống")
    have = [w for it in ctx.p["captions"]["items"] for w in (it.get("words") or [])]
    if regenerate or not have:
        captions_generate(Ctx(ctx.sess, ctx.p, ctx.actor), language=language)
        have = [w for it in ctx.p["captions"]["items"] for w in (it.get("words") or [])]
    asr = sorted(have, key=lambda w: w["s"])
    words = [w for l in lines for w in l]
    aligned, ok = align(words, asr)
    items = items_from_lines(lines, aligned, int(max_words))
    ctx.p["captions"]["items"] = items
    # câu nên xem lại: ít hơn một nửa số chữ khớp được giọng nói
    from .align import clean, score
    asr_set = [clean(w["w"]) for w in asr]
    weak = []
    k = 0
    for ln in lines:
        hits = sum(1 for w in ln if any(score(clean(w), a) > 0 for a in asr_set))
        if hits < max(1, len(ln) // 2):
            weak.append(" ".join(ln))
        k += len(ln)
    ctx.label = f"Căn phụ đề theo kịch bản ({ok}/{len(words)} chữ khớp)"
    return {"items": len(items), "matched_words": ok, "script_words": len(words),
            "match_ratio": round(ok / len(words), 2), "check_lines": weak[:20]}
