"""Lệnh mở rộng đa thể loại: nhịp nhạc (clip nhảy, montage), Ken Burns, hiệu ứng hạt, tách giọng."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

from . import project as P
from .commands import A, B, I, N, O, S, Ctx, _add_clip, _brief, _r, command
from .commands_vlog import _ensure_track, _import_path, content_end, music_add, mg_add

# =================================================================== NHỊP NHẠC
def _beats_for_media(ctx: Ctx, mid: str, bpm_hint=None) -> dict:
    from . import beats as BT
    m = ctx.media(mid)
    key = hashlib.md5(f"{m['path']}|{m.get('duration')}|{bpm_hint}|v1".encode()).hexdigest()[:10]
    f = ctx.sess.assets / "beats" / f"{mid}_{key}.json"
    if f.exists():
        return json.loads(f.read_text(encoding="utf-8"))
    r = BT.analyze(m["path"], bpm_hint=bpm_hint)
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(json.dumps(r), encoding="utf-8")
    return r


def _music_source(ctx: Ctx, music=None) -> tuple[str, dict | None]:
    """Trả về (media id của nhạc, clip nhạc trên timeline nếu có)."""
    if music:
        for t in ctx.p["tracks"]:
            for c in t["clips"]:
                if c["id"] == music:
                    return c["media"], c
        ctx.media(music)
        clip = next((c for t in ctx.p["tracks"] if t["kind"] == "audio" for c in t["clips"] if c.get("media") == music), None)
        return music, clip
    for t in ctx.p["tracks"]:
        if t["kind"] != "audio":
            continue
        for c in sorted(t["clips"], key=lambda c: c["start"]):
            if c.get("role") == "music":
                return c["media"], c
    raise RuntimeError("Chưa có nhạc nền. Thêm bằng music_add hoặc chỉ định music=<mã media/clip>")


def timeline_beats(ctx: Ctx, music=None, downbeats=False, bpm_hint=None) -> tuple[list[float], dict]:
    mid, clip = _music_source(ctx, music)
    r = _beats_for_media(ctx, mid, bpm_hint)
    src = r["downbeats"] if downbeats else r["beats"]
    out = []
    clips = [clip] if clip else []
    if clip:   # nhạc có thể bị lặp thành nhiều clip -> gom hết clip cùng media trên track đó
        tr = P.find_clip(ctx.p, clip["id"])[0]
        clips = [c for c in tr["clips"] if c.get("media") == mid]
    if not clips:
        out = list(src)
    for c in clips:
        sp = float(c.get("speed", 1.0))
        for b in src:
            if float(c["src_in"]) - 1e-6 <= b <= float(c["src_out"]):
                out.append(float(c["start"]) + (b - float(c["src_in"])) / sp)
    return sorted(round(x, 3) for x in out), r


@command("analyze_beats", "Bắt nhịp bài nhạc: BPM, vị trí beat, phách mạnh (downbeat). Dùng trước khi dựng clip nhảy/montage.",
         {"media": S("mã media nhạc (hoặc video có nhạc)"), "bpm_hint": N("BPM gần đúng nếu máy bắt nhầm gấp đôi/nửa")},
         ["media"], "query")
def analyze_beats(ctx: Ctx, media, bpm_hint=None):
    r = _beats_for_media(ctx, media, bpm_hint)
    return {"bpm": r["bpm"], "beat_count": len(r["beats"]), "confidence": r["confidence"],
            "first_beats": r["beats"][:32], "first_downbeats": r["downbeats"][:16],
            "note": "confidence < 2: nhịp không rõ (nhạc không trống) - nên kiểm tra bằng tai"}


@command("beat_markers", "Đặt dấu mốc ♪ lên timeline tại beat của nhạc nền (để nhìn và căn tay).",
         {"music": S("mã media/clip nhạc (mặc định: nhạc nền đầu tiên)"), "every": I("mỗi N beat, mặc định 1"),
          "downbeats": B("chỉ phách mạnh"), "replace": B("xóa mốc ♪ cũ, mặc định true")})
def beat_markers(ctx: Ctx, music=None, every=1, downbeats=False, replace=True):
    bt, r = timeline_beats(ctx, music, downbeats)
    end = content_end(ctx.p) or (bt[-1] if bt else 0)
    if replace:
        ctx.p["markers"] = [mk for mk in ctx.p.get("markers", []) if not str(mk.get("label", "")).startswith("♪")]
    sel = [t for i, t in enumerate(bt) if i % max(1, int(every)) == 0 and t <= end + 1e-3]
    for i, t in enumerate(sel):
        ctx.p["markers"].append({"time": t, "label": f"♪{i + 1}"})
    ctx.label = f"Mốc beat ({len(sel)})"
    return {"bpm": r["bpm"], "markers": len(sel)}


def _nearest(times: list[float], t: float) -> float | None:
    if not times:
        return None
    import bisect
    i = bisect.bisect_left(times, t)
    c = [times[j] for j in (i - 1, i) if 0 <= j < len(times)]
    return min(c, key=lambda x: abs(x - t))


@command("beat_snap", "Kéo điểm cắt, chữ, đồ họa, chữ 3D, B-roll, SFX về beat gần nhất (chỉ khi lệch ít hơn max_shift).",
         {"targets": A("cuts, mg, text, textart, broll, sfx (mặc định tất cả)"), "music": S("mã media/clip nhạc"),
          "max_shift": N("lệch tối đa được kéo (giây), mặc định 0.15"), "downbeats": B("chỉ kéo về phách mạnh")})
def beat_snap(ctx: Ctx, targets=None, music=None, max_shift=0.15, downbeats=False):
    from .sfx import CATALOG
    bt, _ = timeline_beats(ctx, music, downbeats)
    targets = set(targets or ["cuts", "mg", "text", "textart", "broll", "sfx"])
    ms = float(max_shift)
    moved = {k: 0 for k in targets}
    vids = [t for t in ctx.p["tracks"] if t["kind"] == "video"]
    if "cuts" in targets and vids:
        cl = sorted(vids[0]["clips"], key=lambda c: c["start"])
        for a, b in zip(cl, cl[1:]):
            t = float(b["start"])
            if abs(P.clip_end(a) - t) > 0.02:
                continue
            nb = _nearest(bt, t)
            if nb is None or abs(nb - t) > ms or abs(nb - t) < 0.005:
                continue
            d = nb - t
            ma, mb = ctx.p["media"][a["media"]], ctx.p["media"][b["media"]]
            na = float(a["src_out"]) + d * float(a.get("speed", 1))
            nb_in = float(b["src_in"]) + d * float(b.get("speed", 1))
            okA = na > float(a["src_in"]) + 0.2 and (ma["kind"] == "image" or na <= float(ma["duration"]))
            okB = nb_in >= 0 and nb_in < float(b["src_out"]) - 0.2
            if okA and okB:
                a["src_out"], b["src_in"], b["start"] = round(na, 4), round(nb_in, 4), round(nb, 4)
                moved["cuts"] += 1

    def shift(c, key, offset=0.0):
        t = float(c["start"]) + offset
        nb = _nearest(bt, t)
        if nb is not None and 0.005 < abs(nb - t) <= ms:
            c["start"] = round(max(0.0, nb - offset), 4)
            moved[key] += 1
    for t in ctx.p["tracks"]:
        for c in t["clips"]:
            if t["kind"] == "text":
                k = "mg" if c.get("kind") == "mg" else "text"
                if k in targets:
                    shift(c, k)
            elif t["kind"] == "video" and t is not vids[0] and not c.get("fx"):
                k = "textart" if c.get("textart") else "broll"
                if k in targets:
                    shift(c, k)
            elif t["kind"] == "audio" and c.get("role") == "sfx" and "sfx" in targets:
                name = str(c.get("name", "")).replace("SFX ", "")
                shift(c, "sfx", CATALOG.get(name, ("", 0.0))[1])
    ctx.label = f"Khớp beat ({sum(moved.values())})"
    return {"moved": moved}


@command("beat_montage", "TỰ ĐỘNG dựng montage/clip nhảy theo nhạc: cắt các video/ảnh thành đoạn dài đúng N beat, "
         "xếp liền nhau trên V1, chèn nhạc khớp beat. pattern ví dụ [4,2,2,1,1] = độ dài từng đoạn (số beat), lặp lại.",
         {"media": A("danh sách mã media video/ảnh (theo thứ tự muốn dùng)"), "music": S("mã media nhạc"),
          "music_path": S("hoặc đường dẫn file nhạc"), "pattern": A("số beat mỗi đoạn, mặc định [2]", {"type": "number"}),
          "start_beat": I("bắt đầu từ beat thứ mấy của bài (bỏ intro), mặc định 0"),
          "max_total": N("độ dài tối đa (giây), mặc định hết nhạc hoặc 60"), "fit": {"type": "string", "enum": ["cover", "blur", "contain"],
                                                                                    "description": "mặc định cover"},
          "order": {"type": "string", "enum": ["sequential", "shuffle"], "description": "lấy media lần lượt hay xáo trộn"},
          "kenburns": B("ảnh tĩnh tự phóng/lia, mặc định true"), "music_volume": N("mặc định 0.9"),
          "clear": B("xóa V1 trước, mặc định true"), "bpm_hint": N("BPM gần đúng"), "seed": I("hạt ngẫu nhiên khi shuffle")},
         ["media"])
def beat_montage(ctx: Ctx, media, music=None, music_path=None, pattern=None, start_beat=0, max_total=None, fit="cover",
                 order="sequential", kenburns=True, music_volume=0.9, clear=True, bpm_hint=None, seed=1):
    import random
    if not music and not music_path:
        raise KeyError("Cần 'music' (mã media) hoặc 'music_path'")
    mid = music or _import_path(ctx, music_path)
    r = _beats_for_media(ctx, mid, bpm_hint)
    B = [b for b in r["beats"]]
    sb = max(0, int(start_beat))
    if len(B) - sb < 3:
        raise RuntimeError("Bài nhạc quá ít beat bắt được")
    pat = [max(0.5, float(x)) for x in (pattern or [2])]
    max_total = float(max_total) if max_total else min(60.0, B[-1] - B[sb])
    meds = list(media)
    for m_ in meds:
        if ctx.media(m_)["kind"] == "audio":
            raise RuntimeError(f"{m_} là âm thanh, montage cần video/ảnh")
    base = next(t for t in ctx.p["tracks"] if t["kind"] == "video")
    if clear:
        base["clips"].clear()
    R = random.Random(int(seed))
    seq = []
    cursor = {m_: 0.0 for m_ in meds}
    kb_modes = ["in", "panR", "out", "panL", "up"]
    t0 = B[sb]
    j, k, used = sb, 0, 0.0

    def beat_time(idx: float) -> float:            # cho phép nửa beat (pattern 0.5)
        lo = int(idx)
        if lo + 1 >= len(B):
            return B[-1]
        return B[lo] + (B[lo + 1] - B[lo]) * (idx - lo)
    idx = float(sb)
    while True:
        step = pat[k % len(pat)]
        nxt = idx + step
        if nxt > len(B) - 1:
            break
        a, b = beat_time(idx) - t0, beat_time(nxt) - t0
        if b > max_total + 1e-3:
            break
        if order == "shuffle":
            if not seq:
                seq = meds[:]
                R.shuffle(seq)
            m_ = seq.pop()
        else:
            m_ = meds[k % len(meds)]
        md = ctx.media(m_)
        dur = b - a
        if md["kind"] == "image":
            s_in, s_out = 0.0, dur
        else:
            total = float(md["duration"])
            if dur >= total:
                s_in, s_out = 0.0, total
            else:
                if cursor[m_] + dur > total:
                    cursor[m_] = 0.0
                s_in, s_out = cursor[m_], cursor[m_] + dur
                cursor[m_] = s_out + min(1.5, max(0.0, (total - dur) * 0.1))   # nhảy cóc để đỡ lặp
        c = _add_clip(ctx, m_, track=base["id"], start=round(a, 4), src_in=s_in, src_out=s_out, fit=fit, role="main",
                      mute=True)
        if md["kind"] == "image" and kenburns:
            c["kenburns"] = {"mode": kb_modes[k % len(kb_modes)], "strength": 0.14}
        idx, k = nxt, k + 1
        used = b
    if k == 0:
        raise RuntimeError("Không dựng được đoạn nào (kiểm tra nhạc/pattern)")
    music_add(Ctx(ctx.sess, ctx.p, ctx.actor), media=mid, src_in=t0, volume=float(music_volume), fade_in=0.0, fade_out=1.5,
              loop=False)
    ctx.label = f"Montage theo beat ({k} đoạn)"
    return {"clips": k, "duration": _r(used), "bpm": r["bpm"], "pattern": pat}


@command("beat_fx", "Hiệu ứng theo nhịp: flash (chớp sáng) hoặc zoom (giật phóng to) tại beat. Hợp clip nhảy, montage.",
         {"kind": {"type": "string", "enum": ["flash", "zoom"], "description": "loại hiệu ứng"},
          "every": I("mỗi N beat, mặc định 4"), "offset": I("lệch bao nhiêu beat, mặc định 0"),
          "downbeats": B("chỉ phách mạnh"), "start": N("từ giây"), "end": N("đến giây"),
          "amount": N("độ mạnh: flash 0-1 (mặc định 0.6), zoom 0.03-0.3 (mặc định 0.08)"),
          "color": S("màu flash, mặc định trắng"), "music": S("mã media/clip nhạc"), "replace": B("thay hiệu ứng beat cũ")})
def beat_fx(ctx: Ctx, kind="flash", every=4, offset=0, downbeats=False, start=0.0, end=None, amount=None, color=None,
            music=None, replace=True):
    bt, r = timeline_beats(ctx, music, downbeats)
    end = float(end) if end is not None else content_end(ctx.p)
    sel = [t for i, t in enumerate(bt) if (i - int(offset)) % max(1, int(every)) == 0 and float(start) <= t <= end - 0.1]
    vids = [t for t in ctx.p["tracks"] if t["kind"] == "video"]
    if kind == "flash":
        tr = next((t for t in ctx.p["tracks"] if t["kind"] == "text"), None)
        if replace and tr:
            tr["clips"] = [c for c in tr["clips"] if not c.get("beatfx")]
        for t in sel:
            res = mg_add(Ctx(ctx.sess, ctx.p, ctx.actor), "flash", t, duration=0.28,
                         value=float(amount) if amount is not None else 0.6, color=color)
            P.find_clip(ctx.p, res["id"])[1]["beatfx"] = True
    else:
        amt = float(amount) if amount is not None else 0.08
        if replace:
            for c in vids[0]["clips"]:
                c.pop("punch", None)
        for t in sel:
            for c in vids[0]["clips"]:
                if float(c["start"]) <= t < P.clip_end(c):
                    pu = c.setdefault("punch", {"times": [], "amount": amt})
                    pu["amount"] = amt
                    pu["times"].append(round(t - float(c["start"]), 3))
                    break
    ctx.label = f"Beat {kind} ({len(sel)})"
    return {"count": len(sel), "bpm": r["bpm"]}


# =================================================================== KEN BURNS
@command("clip_motion", "Máy quay chậm cho clip (Ken Burns): phóng vào/ra, lia trái/phải/lên/xuống. Hợp ảnh tĩnh, cảnh khám phá, tự sự.",
         {"clip": S("mã clip"), "mode": {"type": "string", "enum": ["in", "out", "panL", "panR", "up", "down", "none"],
                                         "description": "kiểu chuyển động"},
          "strength": N("độ mạnh 0.05-0.4, mặc định 0.15"), "focus_x": N("0-1 điểm phóng vào"), "focus_y": N("0-1")},
         ["clip", "mode"])
def clip_motion(ctx: Ctx, clip, mode, strength=0.15, focus_x=0.5, focus_y=0.5):
    tr, c = P.find_clip(ctx.p, clip)
    if c.get("kind") in ("text", "mg") or tr["kind"] != "video":
        raise RuntimeError("Chỉ áp cho clip video/ảnh")
    if mode == "none":
        c.pop("kenburns", None)
    else:
        c["kenburns"] = {"mode": mode, "strength": float(strength), "focus_x": float(focus_x), "focus_y": float(focus_y)}
    ctx.label = f"Chuyển động {clip}: {mode}"
    return _brief(c)


# =================================================================== HIỆU ỨNG HẠT
@command("fx_add", "Phủ hiệu ứng hạt/ánh sáng lên video: sparkle (lấp lánh), dust (bụi sáng), bokeh, rays (tia nắng), "
         "petals (cánh hoa), snow (tuyết), rain (mưa), confetti (giấy màu), lightleak (vệt sáng lóe chuyển cảnh, nên 0.6-1.5s).",
         {"kind": {"type": "string", "enum": ["sparkle", "dust", "bokeh", "rays", "petals", "snow", "rain", "confetti", "lightleak"],
                   "description": "loại hiệu ứng"},
          "start": N("giây bắt đầu"), "duration": N("thời lượng giây (tối đa 60), mặc định 5"),
          "intensity": N("mật độ 0.3-3, mặc định 1"), "speed": N("tốc độ 0.3-3, mặc định 1"), "color": S("#RRGGBB (tùy loại)")},
         ["kind", "start"])
def fx_add(ctx: Ctx, kind, start, duration=5.0, intensity=1.0, speed=1.0, color=None):
    from . import fxgen
    st = ctx.p["settings"]
    W, H, fps = int(st["width"]), int(st["height"]), int(st["fps"])
    dur = max(0.3, min(60.0, float(duration)))
    f = ctx.sess.assets / "fx" / fxgen.cache_name(kind, W, H, fps, dur, float(intensity), color, float(speed), 7)
    if not f.exists():
        fxgen.render(kind, f, W, H, fps, dur, float(intensity), color, float(speed))
    mid = _import_path(ctx, f)
    tr = _ensure_track(ctx, "video", "V4", "Hiệu ứng")
    c = _add_clip(ctx, mid, track=tr["id"], start=float(start), src_in=0.0, src_out=min(dur, ctx.media(mid)["duration"]),
                  fit="contain", role="sfx", mute=True, name=f"FX {kind}", pip={"x": 0.5, "y": 0.5, "scale": 1.0})
    c["anim"] = "fade"
    c["fx"] = kind
    ctx.label = f"Hiệu ứng {kind}"
    return _brief(c)


# =================================================================== TÁCH GIỌNG
@command("audio_separate", "Tách GIỌNG NÓI/HÁT khỏi NHẠC NỀN (Spleeter qua sherpa-onnx, lần đầu tải model ~300 MB). "
         "Tạo 2 media mới: vocals + nhạc. Dùng khi video có nhạc to làm Whisper nghe sai, hoặc muốn thay nhạc.",
         {"media": S("mã media video/âm thanh")}, ["media"])
def audio_separate(ctx: Ctx, media):
    from . import separate
    m = ctx.media(media)
    if not m.get("has_audio"):
        raise RuntimeError("Media không có âm thanh")
    out_dir = ctx.sess.assets / "separated"
    voc, acc = separate.separate(m["path"], out_dir)
    v_id, a_id = _import_path(ctx, voc), _import_path(ctx, acc)
    m["vocals"] = v_id
    ctx.label = f"Tách giọng {media}"
    return {"vocals": v_id, "accompaniment": a_id,
            "next": "captions_generate sẽ tự dùng giọng đã tách cho media này"}


# =================================================================== STICKER / EMOJI
@command("sticker_add", "Chèn sticker: emoji màu (🤯 🔥 💰 👍... hoặc tên: sốc, lửa, tiền, like, tiệc, mắt, sao...) "
         "hoặc ảnh PNG nền trong của bạn (nhân vật 3D, logo...). Có hiệu ứng nảy/lắc/nhún/trôi.",
         {"emoji": S("emoji hoặc tên emoji"), "path": S("hoặc đường dẫn ảnh PNG"), "start": N("giây bắt đầu"),
          "duration": N("thời lượng, mặc định 2.5"), "x": N("0-1 tâm ngang, mặc định 0.8"), "y": N("0-1 tâm dọc, mặc định 0.3"),
          "size": N("bề rộng theo khung 0-1, mặc định 0.22"),
          "anim": {"type": "string", "enum": ["pop", "wiggle", "bounce", "float", "zoom", "slide", "fade", "none"],
                   "description": "pop=nảy | wiggle=lắc | bounce=nhún | float=trôi | zoom | slide | fade"},
          "sfx": S("SFX đi kèm (pop mặc định, 'none' để tắt)")}, ["start"])
def sticker_add(ctx: Ctx, start, emoji=None, path=None, duration=2.5, x=0.8, y=0.3, size=0.22, anim="pop", sfx="pop"):
    from . import emoji as E
    from .commands_vlog import _place_sfx
    if not emoji and not path:
        raise KeyError("Cần 'emoji' hoặc 'path'")
    f = E.get_png(emoji) if emoji else Path(path).expanduser()
    if not f.is_absolute():
        f = ctx.sess.dir / f
    mid = _import_path(ctx, f)
    tr = _ensure_track(ctx, "video", "V3", "Chữ 3D / sticker")
    c = _add_clip(ctx, mid, track=tr["id"], start=float(start), src_in=0.0, src_out=float(duration), fit="contain",
                  role="sfx", mute=True, name=f"Sticker {emoji or Path(path).name}",
                  pip={"x": float(x), "y": float(y), "scale": max(0.03, min(1.0, float(size)))})
    c["anim"] = anim
    c["sticker"] = emoji or str(path)
    if sfx and sfx != "none":
        _place_sfx(ctx, sfx, float(start) + 0.05, 0.6, tag="sfx_auto")
    ctx.label = f"Sticker {emoji or Path(path).name}"
    return _brief(c)


# =================================================================== TÁCH NGƯỜI / THAY NỀN
def _ensure_matte(ctx: Ctx, mid: str, progress=None) -> dict:
    from . import matte
    m = ctx.media(mid)
    if m["kind"] != "video":
        raise RuntimeError("Chỉ tách người được trên video")
    mt = m.get("matte") or {}
    if mt.get("path") and Path(mt["path"]).exists():
        return mt
    r = matte.create(m["path"], ctx.sess.assets / "matte", int(m.get("width") or 1080), int(m.get("height") or 1920),
                     float(m.get("fps") or 30), float(m["duration"]), progress=progress)
    m["matte"] = {"path": r["path"]}
    return {**m["matte"], **r}


@command("matte_create", "Tách NGƯỜI khỏi nền cho 1 video (AI Robust Video Matting; GPU nếu có onnxruntime-gpu). "
         "Cần trước khi: thay nền, chữ sau người, viền sáng quanh người. Lần đầu tải model ~15 MB.",
         {"media": S("mã media video")}, ["media"])
def matte_create(ctx: Ctx, media):
    r = _ensure_matte(ctx, media)
    ctx.label = f"Tách người {media}"
    return r


@command("clip_background", "Thay NỀN sau người cho clip (tự tách người nếu chưa có): color (màu trơn), gradient "
         "(chuyển màu, có thể chạy chậm), blur (làm mờ nền gốc), mono (nền gốc đen trắng, người giữ màu - nhấn ý), "
         "image (ảnh nền; mono=true để ảnh đen trắng), none (giữ nền gốc).",
         {"clip": S("mã clip video trên V1"), "type": {"type": "string", "enum": ["color", "gradient", "blur", "mono", "image", "none"],
                                                     "description": "kiểu nền"},
          "color": S("#RRGGBB"), "color2": S("#RRGGBB màu thứ 2 (gradient)"), "speed": N("gradient: tốc độ xoay màu, 0 = đứng yên"),
          "amount": N("blur: độ mờ 8-60, mặc định 30"), "image": S("đường dẫn ảnh nền hoặc mã media ảnh"),
          "mono": B("image: chuyển ảnh nền sang đen trắng")}, ["clip", "type"])
def clip_background(ctx: Ctx, clip, type, color=None, color2=None, speed=0.004, amount=30, image=None, mono=None):
    _, c = P.find_clip(ctx.p, clip)
    if type == "none":
        c.pop("bg", None)
    else:
        _ensure_matte(ctx, c["media"])
        bg = {"type": type, "color": color, "color2": color2, "speed": float(speed), "amount": float(amount),
              "mono": bool(mono) or None}
        if type == "image":
            if not image:
                raise KeyError("Cần 'image'")
            bg["path"] = ctx.p["media"][image]["path"] if image in ctx.p["media"] else str(Path(image).expanduser())
        c["bg"] = {k: v for k, v in bg.items() if v is not None}
    ctx.label = f"Nền {clip}: {type}"
    return _brief(c)


@command("clip_outline", "Viền sáng quanh NGƯỜI (glow) cho clip (tự tách người nếu chưa có).",
         {"clip": S("mã clip"), "color": S("#RRGGBB, mặc định trắng"), "size": N("độ dày/độ lan 4-30, mặc định 10"),
          "off": B("tắt viền")}, ["clip"])
def clip_outline(ctx: Ctx, clip, color="#FFFFFF", size=10, off=False):
    _, c = P.find_clip(ctx.p, clip)
    if off:
        c.pop("outline", None)
    else:
        _ensure_matte(ctx, c["media"])
        c["outline"] = {"color": color, "size": float(size)}
    ctx.label = f"Viền người {clip}"
    return _brief(c)


@command("set_behind", "Đặt chữ / motion graphics / phụ đề nằm SAU người (người che chữ, kiểu chữ to làm nền). "
         "Cần clip video trên V1 đã tách người (matte_create).",
         {"clip": S("mã chữ/MG (t1, g1...) hoặc 'captions' cho phụ đề"), "behind": B("true = sau người, false = trước")},
         ["clip"])
def set_behind(ctx: Ctx, clip, behind=True):
    if clip == "captions":
        ctx.p["captions"]["style"]["behind"] = bool(behind)
    else:
        _, c = P.find_clip(ctx.p, clip)
        if c.get("kind") not in ("text", "mg"):
            raise RuntimeError("Chỉ áp cho chữ / motion graphics / phụ đề")
        c["behind"] = bool(behind)
    ctx.label = f"{'Sau' if behind else 'Trước'} người: {clip}"
    return {"clip": clip, "behind": bool(behind)}


from .transitions import ALL as _TR_ALL, XFADE as _XF, default_duration as _tr_dur, label as _tr_label

TRANS = list(_TR_ALL) + ["none"]


@command("transition_add", "Chuyển cảnh VÀO clip trên V1: blur (mờ + zoom, kiểu agency), whip (lia ngang nhòe), zoom (giật), "
         "flash (chớp trắng), dip (từ đen); 40 kiểu chuyển giữa 2 clip liền nhau (x_*: " +
         ", ".join(f"{k}={v[1]}" for k, v in _XF.items()) + "); none (bỏ). all=true áp cho mọi chỗ nối (trừ clip đầu); "
         "min_gap: bỏ qua clip ngắn hơn số giây này (tránh rối khi jump-cut dày).",
         {"clip": S("mã clip (bỏ trống khi all=true)"), "kind": {"type": "string", "enum": TRANS, "description": "kiểu"},
          "duration": N("giây, mặc định 0.35 (x_*: 0.5)"), "all": B("áp cho mọi chỗ nối"), "every": I("all: cứ mỗi N chỗ nối áp 1 lần, mặc định 1"),
          "min_gap": N("all: chỉ áp khi clip dài >= số giây này, mặc định 0"),
          "dir": {"type": "string", "enum": ["left", "right"], "description": "whip: hướng lia"},
          "sfx": B("chèn whoosh (thư viện của bạn nếu có) đúng chỗ chuyển, mặc định false")}, ["kind"])
def transition_add(ctx: Ctx, kind, clip=None, duration=None, all=False, every=1, min_gap=0.0, dir=None, sfx=False):
    from .commands_vlog import _place_sfx
    if kind not in TRANS:
        raise KeyError(f"Không có kiểu chuyển cảnh '{kind}'")
    duration = float(duration) if duration is not None else _tr_dur(kind)
    base = next(t for t in ctx.p["tracks"] if t["kind"] == "video")
    clips = sorted(base["clips"], key=lambda c: c["start"])
    if all:
        targets = [c for c in clips[1:] if P.clip_duration(c) >= float(min_gap or 0)][::max(1, int(every or 1))]
    else:
        if not clip:
            raise KeyError("Cần 'clip' hoặc all=true")
        targets = [P.find_clip(ctx.p, clip)[1]]
    n = 0
    for c in targets:
        if kind == "none":
            c.pop("trans_in", None)
        else:
            c["trans_in"] = {k: v for k, v in {"kind": kind, "duration": float(duration), "dir": dir}.items() if v is not None}
            if sfx:
                try:
                    from . import audiolib
                    it = audiolib.pick_for_role("whoosh_fast", n)
                    _place_sfx(ctx, "lib:" + it["id"] if it else "whoosh", float(c["start"]) + 0.05, 0.6, tag="trans")
                except Exception:
                    pass
        n += 1
    ctx.label = f"Chuyển cảnh {_tr_label(kind)} x{n}"
    return {"applied": n, "clips": [c["id"] for c in targets][:40]}
