"""Lệnh TTS chung (công cụ TTS độc lập). Bản âm thanh lưu trong dự án: assets/tts/<engine>/ + meta.tts.takes
(engine, giọng, model, tham số, lời, đường dẫn tương đối, sha256). KHÔNG lưu API key. Mọi thay đổi dự án Hoàn tác được.
Engine gọi lại bộ tạo giọng có sẵn (tts_hub) — không đụng Voice V2 / LoRA 120 / AI Remake."""
from __future__ import annotations

import time
from pathlib import Path

from .commands import A, B, I, N, O, S, Ctx, _add_clip, command


def _store(ctx: Ctx) -> dict:
    t = ctx.p.setdefault("meta", {}).setdefault("tts", {})
    t.setdefault("takes", [])
    return t


def _abs(ctx: Ctx, rel: str) -> Path:
    p = Path(rel)
    return p if p.is_absolute() else ctx.sess.dir / p


def _rel(ctx: Ctx, path: str | Path) -> str:
    p = Path(path).resolve()
    try:
        return p.relative_to(ctx.sess.dir.resolve()).as_posix()
    except ValueError:
        return str(p)


def _public(take: dict) -> dict:
    return {k: v for k, v in take.items() if k != "engine_detail"} | {"engine_detail": take.get("engine_detail")}


@command("tts_engines", "TTS: danh sách engine + trạng thái (Sẵn sàng / Chưa kết nối / Đang tải / Lỗi). Không gọi API "
         "tính phí.", {}, [], "query")
def tts_engines(ctx: Ctx):
    from . import tts_hub as H
    out = []
    for e in H.ENGINES.values():
        try:
            st = e.status()
        except Exception as ex:                    # một engine lỗi không làm hỏng danh sách
            st = {"state": "error", "detail": str(ex)[:200]}
        out.append({"id": e.id, "name": e.name, "where": e.where, "paid": e.paid, "state": st["state"],
                    "state_label": H.STATES[st["state"]], "detail": st.get("detail", ""),
                    "default": e.id == H.default_engine()})
    return {"engines": out}


@command("tts_takes", "TTS: các bản âm thanh đã tạo trong dự án (mới nhất trước).", {"group": S("lọc theo nhóm")}, [],
         "query")
def tts_takes(ctx: Ctx, group=None):
    takes = [t for t in _store(ctx)["takes"] if not t.get("hidden") and (not group or t.get("group") == group)]
    for t in takes:
        t["exists"] = _abs(ctx, t["path"]).is_file()
    return {"takes": list(reversed(takes))}


@command("tts_generate",
         "TTS: tạo giọng cho lời thoại bằng engine đã chọn (voice_v2 mặc định | voice_v3 | voice_v4 | lora120 | elevenlabs) rồi lưu thành 1 bản "
         "trong dự án. Cùng lời + giọng + tham số đã có bản -> dùng lại (không gọi engine / không tính phí), trừ khi "
         "regen=true (Tạo lại). ElevenLabs tính phí: cần params.confirm_paid=true do NGƯỜI DÙNG xác nhận.",
         {"engine": S("voice_v2 | voice_v3 | voice_v4 | lora120 | elevenlabs"), "text": S("lời thoại"),
          "voice": S("mã giọng (voice_v3: R08 | R02 | R07 | s0522; voice_v4: ke_chuyen | tam_su | quang_cao | "
                    "thuyet_minh | hai_huoc)"),
          "params": O("seed, speed, model_id, voice_settings, language_code, lexicon, trim, confirm_paid"),
          "regen": B("tạo bản mới dù đã có"), "group": S("nhóm (đoạn văn) để gom các câu"), "index": I("số thứ tự câu")},
         ["engine", "text"], "action")
def tts_generate(ctx: Ctx, engine, text, voice=None, params=None, regen=False, group=None, index=None):
    from . import tts_hub as H
    e = H.engine(engine)
    text = " ".join((text or "").split())
    if not text:
        raise H.TTSError("Chưa nhập lời thoại")
    if len(text) > 1000:
        raise H.TTSError("Lời quá dài cho 1 lần tạo (tối đa 1000 ký tự) — chia câu")
    params = dict(params or {})
    params.setdefault("lexicon", True)
    params.setdefault("trim", True)
    if engine in ("voice_v2", "voice_v3", "voice_v4") and params.get("seed") is None:
        from . import voice_v2 as V2
        params["seed"] = V2.new_seed() if regen else 20261110
    sent = H.text_for(engine, text, params.get("lexicon", True))
    key = H.request_key(engine, sent, voice, params)

    def cached(current):
        if regen:
            return None
        old = next((t for t in reversed(_store(current)["takes"])
                    if t.get("key") == key and _abs(current, t["path"]).is_file()), None)
        if old:
            return {"take": _public(old), "reused": True, "paid_call": False}

    def generate():
        t0 = time.time()
        r = e.synthesize(sent, ctx.sess.assets / "tts" / engine, voice, {**params, "regen": bool(regen)})
        path = Path(r["path"])
        return {"engine": engine, "engine_name": e.name, "voice": voice, "model": params.get("model_id"),
            "params": {k: v for k, v in params.items() if k not in ("confirm_paid", "regen")},
            "text": text, "text_sent": sent, "text_tts": r.get("text_tts"), "path": _rel(ctx, path),
            "original": _rel(ctx, r["original"]) if r.get("original") else None, "sha256": H.sha256(path),
            "seconds": H.duration(path) or r.get("seconds"), "seed": r.get("seed"), "trim": r.get("trim"),
            "key": key, "group": group, "index": index, "best": False, "created": time.strftime("%Y-%m-%dT%H:%M:%S"),
            "gen_s": round(time.time() - t0, 1), "cloud": e.where == "cloud", "engine_detail": r.get("engine_detail")}

    def save(current, take):
        reused = cached(current)
        if reused:
            return reused
        st = _store(current)
        last_id = max((int(t["id"].split("_")[-1]) for t in st["takes"] if t["id"].startswith("tk_")), default=0)
        take = {**take, "id": f"tk_{last_id + 1}"}
        st["takes"].append(take)
        st["last"] = {"engine": engine, "voice": voice, "params": take["params"]}
        current.label = f"TTS: tạo {take['id']} ({e.name})"
        return {"take": _public(take), "reused": False, "paid_call": e.paid}

    reused = cached(ctx)
    if reused:
        return {**reused, "revision": ctx.p["revision"]}
    if e.paid:
        # Giữ kiểm tra cache và yêu cầu tính phí trong cùng giao dịch như trước.
        return ctx.sess._edit(lambda current: cached(current) or save(current, generate()),
                              "tts_generate", ctx.actor)
    take = generate()
    return ctx.sess._edit(lambda current: save(current, take), "tts_generate", ctx.actor)


@command("tts_take_set", "TTS: chọn bản tốt nhất (best — mỗi câu 1 bản), ẩn bản (hidden).",
         {"take": S("mã bản"), "best": B("bản tốt nhất"), "hidden": B("ẩn khỏi danh sách")}, ["take"])
def tts_take_set(ctx: Ctx, take, best=None, hidden=None):
    st = _store(ctx)
    t = next((x for x in st["takes"] if x["id"] == take), None)
    if t is None:
        raise KeyError(f"Không có bản {take}")
    if best is not None:
        if best:
            for x in st["takes"]:
                if x is not t and x.get("group") == t.get("group") and x.get("index") == t.get("index"):
                    x["best"] = False
        t["best"] = bool(best)
    if hidden is not None:
        t["hidden"] = bool(hidden)
    ctx.label = f"TTS: sửa {take}"
    return {"take": take, "best": t["best"], "hidden": t.get("hidden", False)}


@command("tts_take_place",
         "TTS: đưa các bản đã chọn vào Timeline (nối tiếp nhau từ 'start', cách nhau 'gap' giây) trên track audio còn "
         "trống (role=voice: nhạc nền tự hạ). Một lần Hoàn tác gỡ hết.",
         {"takes": A("mã bản theo thứ tự"), "start": N("giây trên timeline"), "gap": N("khoảng nghỉ giữa các câu, "
                                                                                       "mặc định 0.15"),
          "track": S("track audio (tùy chọn)"), "volume": N("âm lượng, mặc định 1"),
          "captions": B("tự tạo phụ đề đúng lời thoại theo giọng (thay phụ đề cũ trong đoạn đó), mặc định true"),
          "caption_timing": S("auto (căn theo giọng bằng Whisper nếu có sẵn model, không thì chia đều) | even")},
         ["takes"])
def tts_take_place(ctx: Ctx, takes, start=None, gap=0.15, track=None, volume=1.0, captions=True,
                   caption_timing="auto"):
    from .commands_vlog import _import_path
    from .commands_voice_v2 import pick_audio_track
    st = _store(ctx)
    by = {t["id"]: t for t in st["takes"]}
    items = []
    for tid in takes or []:
        t = by.get(tid)
        if t is None:
            raise KeyError(f"Không có bản {tid}")
        f = _abs(ctx, t["path"])
        if not f.is_file():
            raise FileNotFoundError(f"Thiếu file âm thanh của {tid}: {f}")
        items.append((t, f))
    if not items:
        raise RuntimeError("Chưa chọn bản nào")
    t0 = max(0.0, float(start or 0.0))
    mids = []
    cur = t0
    for t, f in items:
        mid = _import_path(ctx, f)
        m = ctx.p["media"][mid]
        m["name"] = f"TTS {t['engine']}: " + t["text"][:28]
        m["tts"] = {k: t.get(k) for k in ("id", "engine", "voice", "model", "params", "text", "sha256", "created")}
        mids.append((mid, cur))
        cur += float(m["duration"]) + float(gap or 0)
    end = cur - float(gap or 0)
    tr = pick_audio_track(ctx, t0, end, track, "Giọng TTS")
    clips = []
    for (mid, at), (t, _f) in zip(mids, items):
        c = _add_clip(ctx, mid, track=tr["id"], start=at, role="voice", mute=False, volume=float(volume or 1.0),
                      name=ctx.p["media"][mid]["name"])
        c["tts_take"] = t["id"]
        clips.append({"clip": c["id"], "take": t["id"], "start": round(at, 3)})
    ctx.label = f"TTS: đưa {len(clips)} bản vào {tr['id']} @ {t0:.2f}s"
    out = {"track": tr["id"], "start": round(t0, 3), "end": round(end, 3), "clips": clips}
    if captions:
        from .tts_captions import place
        out["captions"] = place(ctx.p, [{"text": t["text"], "path": ctx.p["media"][mid]["path"], "start": at,
                                         "duration": float(ctx.p["media"][mid]["duration"])}
                                        for (mid, at), (t, _f) in zip(mids, items)], caption_timing or "auto")
        ctx.label += f" + {out['captions']['items']} phụ đề"
    return out
