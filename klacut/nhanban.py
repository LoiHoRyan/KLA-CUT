"""NHÂN BẢN VIDEO — từ N video nguồn cùng 1 sản phẩm dựng ra M bản KHÁC NHAU THẬT (cảnh, thứ tự, nhịp, nhạc, màu,
chuyển cảnh, kiểu phụ đề; đợt 2: kịch bản + giọng). Mỗi bản = 1 dự án KLACUT riêng (thư mục con), dựng qua đường
Quick Edit có sẵn (qe_apply_edl) nên mở ra timeline sửa được như dự án thường.

Không làm mẹo qua mặt bộ quét (metadata giả, nhiễu vô hình, lật ảnh): khác nhau bằng nội dung dựng.
Lô lưu ở <dự án>/nhanban/<id>/batch.json; bản i ở <dự án>/nhanban/<id>/ban_001…; hạt giống cố định -> dựng lại ra
y hệt."""
from __future__ import annotations

import json
import os
import random
import shutil
import time
import uuid
from pathlib import Path

SCHEMA = 1
LEVERS = {"order": "Thứ tự + chọn cảnh", "script": "Kịch bản + hook + giọng", "audio": "Nhạc + SFX + phụ đề",
          "look": "Màu + chuyển cảnh + khung"}
TRANS_POOL = ["none", "x_fade", "x_dissolve", "zoom", "whip", "flash", "x_slideleft", "x_slideup", "x_smoothleft",
              "x_circleopen", "blur", "x_wipeleft"]
CAP_POOL = ["tiktok_pop", "boxed", "review_bold", "clean", "slide_up", "neon", "tm_vang_nay", "tm_do_sale",
            "tm_xanh_phat_sang", "tm_phong_to"]
COLOR_POOL = ["auto", "vivid", "soft", "warm", "none"]
MOTION_POOL = ["none", "all"]
SHOT_MIN, SHOT_MAX = 1.2, 3.2
WARN_DIFF = 35
TAIL = 0.4


class CloneError(RuntimeError):
    pass


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S")


def root(project_dir) -> Path:
    return Path(project_dir) / "nhanban"


def batch_dir(project_dir, bid: str) -> Path:
    return root(project_dir) / bid


def _write(p: Path, data: dict) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1,
                              default=lambda o: o.tolist() if hasattr(o, "tolist") else str(o)), encoding="utf-8")
    os.replace(tmp, p)


def default_opts() -> dict:
    return {"count": 10, "dmin": 20.0, "dmax": 45.0, "aspect": "9:16", "seed": 20261205, "music_dir": "",
            "levers": {k: True for k in LEVERS}, "fit": "auto",
            # đợt 2: giọng đọc — tts (đọc kịch bản, xoay vòng 'voices') | folder (file giọng có sẵn) | none (chỉ phụ đề)
            "voice_mode": "tts", "voices": [], "voice_dir": "", "el_model": ""}


def check_opts(o: dict) -> dict:
    out = default_opts()
    out.update({k: v for k, v in (o or {}).items() if k in out})
    out["levers"] = {k: bool((o or {}).get("levers", {}).get(k, True)) for k in LEVERS}
    out["count"] = int(out["count"])
    if not 1 <= out["count"] <= 100:
        raise CloneError("Số bản phải từ 1 đến 100")
    out["dmin"], out["dmax"] = float(out["dmin"]), float(out["dmax"])
    if not 5 <= out["dmin"] <= out["dmax"] <= 180:
        raise CloneError("Thời lượng mỗi bản: 5–180 giây, tối thiểu ≤ tối đa")
    from .quickedit import modes
    if out["aspect"] not in modes.ASPECTS:
        raise CloneError(f"Tỷ lệ khung không hợp lệ: {out['aspect']}")
    out["seed"] = int(out["seed"])
    if out["voice_mode"] not in ("tts", "folder", "none"):
        raise CloneError("Giọng đọc: tts | folder | none")
    out["voices"] = [{"engine": str(v["engine"]), "voice": v.get("voice")} for v in (out.get("voices") or [])
                     if isinstance(v, dict) and v.get("engine")]
    return out


# ------------------------------------------------------------------ lô
def create(project_dir, name: str, sources: list[str], opts: dict | None = None, product: dict | None = None) -> dict:
    if not sources:
        raise CloneError("Chọn thư mục / file video nguồn trước")
    bid = "nb_" + time.strftime("%Y%m%d_%H%M%S_") + uuid.uuid4().hex[:4]
    b = {"schema": SCHEMA, "id": bid, "name": (name or "Nhân bản").strip(), "created": _now(), "updated": _now(),
         "project_dir": str(Path(project_dir).resolve()), "sources": [str(s) for s in sources],
         "product": dict(product or {}), "opts": check_opts(opts or {}), "state": None, "analysis_errors": [],
         "variants": []}
    save(b)
    return b


def save(b: dict) -> dict:
    b["updated"] = _now()
    _write(batch_dir(b["project_dir"], b["id"]) / "batch.json", b)
    return b


def load(project_dir, bid: str) -> dict:
    p = batch_dir(project_dir, bid) / "batch.json"
    if not p.exists():
        raise CloneError(f"Không có lô {bid}")
    return json.loads(p.read_text(encoding="utf-8"))


def list_batches(project_dir) -> list[dict]:
    out = []
    r = root(project_dir)
    for d in sorted(r.iterdir()) if r.is_dir() else []:
        f = d / "batch.json"
        if f.is_file():
            try:
                b = json.loads(f.read_text(encoding="utf-8"))
                out.append({"id": b["id"], "name": b["name"], "created": b["created"],
                            "variants": len(b.get("variants") or []), "sources": len(b.get("sources") or [])})
            except (OSError, ValueError, KeyError):
                continue
    return out


def _analyses_file(b: dict) -> Path:
    return batch_dir(b["project_dir"], b["id"]) / "analyses.json"


def prepare(b: dict, progress=None, cancel=None) -> dict:
    """Quét nguồn (video / ảnh / nhạc trong thư mục nhạc) + phân tích cảnh. Lưu kết quả vào lô."""
    from .quickedit import analyze, ingest, store
    say = progress or (lambda s: None)
    st = store.new_state()
    st["mode"] = "auto"
    say("Đang đọc video nguồn…")
    rep = ingest.add_sources(st, b["sources"], cancelled=cancel)
    for key, origin in (("music_dir", "music"), ("voice_dir", "voice")):
        md = (b["opts"].get(key) or "").strip()
        if md:
            r2 = ingest.add_sources(st, [md], origin=origin, cancelled=cancel)
            rep["added"] += r2["added"]
    vids = [s for s in st["sources"] if s["kind"] in ("video", "image") and s["status"] == "ok"]
    if not vids:
        raise CloneError("Không có video / ảnh nguồn dùng được")

    def pg(i, n, nm):
        say(f"Đang phân tích cảnh {i + 1}/{n}: {nm}" if i < n else "Phân tích xong")
    res, errors = analyze.analyze_all(st["sources"], progress=pg, cancelled=cancel)
    b["state"] = st
    b["analysis_errors"] = errors
    _write(_analyses_file(b), {sid: {"segments": r.get("segments", [])} for sid, r in res.items()})
    b["prepared"] = {"time": _now(), "videos": len(vids),
                     "music": len(_audio(st, "music")), "voice_files": len(_audio(st, "voice")),
                     "segments": sum(len(r.get("segments", [])) for r in res.values()),
                     "broken": [x["name"] for x in rep.get("broken", [])]}
    save(b)
    return b["prepared"]


def analyses(b: dict) -> dict:
    f = _analyses_file(b)
    if not f.exists():
        raise CloneError("Chưa phân tích nguồn — bấm 'Quét & phân tích' ở bước 1")
    return json.loads(f.read_text(encoding="utf-8"))


def _audio(st: dict, origin: str) -> list[dict]:
    """Nhạc nền = file âm thanh trong thư mục nhạc (hoặc lẫn trong thư mục nguồn); giọng = thư mục giọng."""
    au = [s for s in st["sources"] if s["kind"] == "audio" and s["status"] == "ok"]
    if origin == "voice":
        return [s for s in au if s.get("origin") == "voice"]
    return [s for s in au if s.get("origin") != "voice"]


# ------------------------------------------------------------------ lập 1 bản
def _dist(a, b) -> float:
    n = min(len(a), len(b))
    return sum(abs(a[i] - b[i]) for i in range(n)) / max(1, n)


def plan_variant(b: dict, idx: int, res: dict | None = None, target: float | None = None,
                 sentences: list | None = None) -> dict:
    """Lập bản idx (1..count): chọn + xếp cảnh, nhịp, cấu hình hoàn thiện. Hạt giống = seed lô + idx."""
    from .quickedit import modes
    from .quickedit.edl import EDL, EDLEntry
    st, o = b["state"], b["opts"]
    if not st:
        raise CloneError("Chưa phân tích nguồn")
    res = res if res is not None else analyses(b)
    lv = o["levers"]
    seed = o["seed"] * 1000 + idx
    rng = random.Random(seed)
    srcs = {s["id"]: s for s in st["sources"] if s["status"] == "ok"}
    pool = [(sid, g) for sid, r in res.items() if sid in srcs for g in r.get("segments", [])
            if g["score"] > 0.05 and "cảnh đen" not in g.get("bad", [])]
    if not pool:
        raise CloneError("Không có cảnh dùng được trong video nguồn")
    t_rand = round(rng.uniform(o["dmin"], o["dmax"]), 2)
    target = round(float(target), 2) if target else t_rand            # có giọng đọc: dài đúng bằng lời
    used_first = {tuple(v.get("first") or ()) for v in b.get("variants", []) if v.get("idx") != idx}
    # nhãn nội dung (nếu đã cho AI xem): đoạn 'khác' bị hạ điểm; mở đầu ưu tiên đoạn AI chọn làm hook
    from .nhanban_scan import HOOK_TAGS, key as tkey, tags_for_sentence
    tags = ((b.get("content") or {}).get("tags")) or {}

    def tg(c):
        return tags.get(tkey(c[0], c[1]["start"])) or {}

    def w(c):
        t = tg(c)
        return c[1]["score"] * (0.35 if t.get("tag") == "khac" else 1.0) * (1.15 if t.get("hook") else 1.0)
    chosen, total = [], 0.0
    if lv["order"]:
        cand = sorted(pool, key=lambda x: -(w(x) * rng.uniform(0.55, 1.45)))
        firsts = [c for c in cand if (c[0], c[1]["start"]) not in used_first] or cand
        if tags:
            hk = [c for c in firsts if tg(c).get("hook") or tg(c).get("tag") in HOOK_TAGS]
            firsts = hk or firsts
        first = max(firsts[:max(3, len(firsts) // 3)], key=lambda x: w(x) * rng.uniform(0.8, 1.2))
        order = [first] + [c for c in cand if c is not first]
    else:
        order = sorted(pool, key=lambda x: (list(srcs).index(x[0]), x[1]["start"]))
    sents = [(float(x["start"]), float(x["end"]), tags_for_sentence(x.get("text", ""))) for x in (sentences or [])]

    def want(t_now):                                     # câu đang đọc ở thời điểm t_now -> nhãn cảnh hợp
        for a, e, tgs in sents:
            if a - 0.2 <= t_now < e:
                return tgs
        return ()
    for allow_similar in (False, True, "reuse"):          # "reuse": hết tư liệu mà lời còn dài -> dùng lại cảnh
        guard = 0
        while total < target - 0.05 and guard < 4 * len(order) + 8:
            guard += 1
            ok = [c for c in order
                  if (allow_similar == "reuse" or not any(x[0] == c[0] and x[1] is c[1] for x in chosen))
                  and (allow_similar or not any(_dist(c[1]["sig"], x[1]["sig"]) < 0.035 for x in chosen))]
            if not ok:
                break
            wt = want(total) if tags and lv["order"] and chosen else ()
            pick = next((c for c in ok[:12] if tg(c).get("tag") in wt), ok[0]) if wt else ok[0]
            sid, g = pick
            seg_len = g["end"] - g["start"]
            L = min(seg_len, rng.uniform(SHOT_MIN, SHOT_MAX)) if lv["order"] else seg_len
            L = min(L, target - total)
            if L < 0.3:                                      # phần lẻ quá ngắn: bỏ (không chèn cảnh chớp nhoáng)
                total = target
                break
            a = g["start"] + (rng.uniform(0, max(0.0, seg_len - L)) if lv["order"] else 0.0)
            chosen.append((sid, g, round(a, 3), round(L, 3)))
            total += L
            if allow_similar == "reuse":
                order = order[1:] + order[:1]               # dùng lại: xoay vòng, không lặp mãi 1 cảnh
        if total >= target - 0.05:
            break
    if not chosen:
        raise CloneError("Không chọn được cảnh nào")
    edl, t = EDL(), 0.0
    for sid, g, a, L in chosen:
        s = srcs[sid]
        a0 = 0.0 if s["kind"] == "image" else a
        edl.entries.append(EDLEntry(edl._new_id(), sid, s["path"], s["kind"], a0, round(a0 + L, 3), round(t, 3),
                                    round(t + L, 3), "V1", quality=g["score"], reason=f"Nhân bản #{idx}"))
        t += L
    edl.relayout()
    cfg = modes.default_config()
    cfg.update(aspect=o["aspect"], duration_mode="manual", duration=max(3.0, round(t, 2)), fit=o.get("fit", "auto"))
    music = _audio(st, "music")
    look = {}
    if lv["audio"]:
        if music:
            m = rng.choice(music)
            cfg["music"] = m["id"]
            look["music"] = m["name"]
        cfg["music_volume"] = round(rng.uniform(0.25, 0.42), 2)
        cfg["caption_preset"] = rng.choice(CAP_POOL)
    elif music:
        cfg["music"] = music[0]["id"]
        look["music"] = music[0]["name"]
    if lv["look"]:
        cfg["color"] = rng.choice(COLOR_POOL)
        tr = rng.choice(TRANS_POOL)
        cfg["transition"] = tr
        if tr != "none":
            cfg["transition_duration"] = round(rng.uniform(0.25, 0.5), 2)
            cfg["transition_every"] = rng.choice([1, 2, 3])
        cfg["motion"] = rng.choice(MOTION_POOL)
    look.update(color=cfg["color"], transition=cfg["transition"], motion=cfg["motion"],
                caption_preset=cfg["caption_preset"])
    return {"idx": idx, "seed": seed, "target": target, "duration": round(t, 2), "config": modes.check_config(cfg),
            "edl": edl.to_dict(), "look": look, "first": [chosen[0][0], chosen[0][1]["start"]],
            "shots": [[c[0], c[2], round(c[2] + c[3], 3)] for c in chosen],
            "first_tag": (tg((chosen[0][0], chosen[0][1])) or {}).get("mo_ta") or ""}


# ------------------------------------------------------------------ khác biệt
def diff(a: dict, b: dict) -> int:
    """0..100: khác nhau bao nhiêu (cảnh dùng chung theo thời lượng, cảnh mở đầu, thứ tự, giao diện)."""
    def overlap(x, ys):
        sid, s, e = x
        return sum(max(0.0, min(e, ye) - max(s, ys_)) for ysid, ys_, ye in ys if ysid == sid)
    sa, sb = a.get("shots") or [], b.get("shots") or []
    tot = sum(e - s for _, s, e in sa) or 1.0
    shared = min(1.0, sum(overlap(x, sb) for x in sa) / tot)
    same_first = 1.0 if a.get("first") == b.get("first") else 0.0
    keys = ("color", "transition", "motion", "caption_preset", "music", "hook", "voice")
    la, lb = a.get("look") or {}, b.get("look") or {}
    look_diff = sum(1 for k in keys if la.get(k) != lb.get(k)) / len(keys)
    oa = [(s[0], round(s[1])) for s in sa[:4]]
    ob = [(s[0], round(s[1])) for s in sb[:4]]
    order_same = sum(1 for x, y in zip(oa, ob) if x == y) / max(1, min(len(oa), len(ob)))
    return int(round(100 * (0.5 * (1 - shared) + 0.15 * (1 - same_first) + 0.2 * look_diff + 0.15 * (1 - order_same))))


def min_diffs(b: dict) -> dict:
    vs = [v for v in b.get("variants", []) if v.get("shots")]
    out = {}
    for v in vs:
        others = [diff(v, w) for w in vs if w is not v]
        out[v["idx"]] = min(others) if others else 100
    return out


# ------------------------------------------------------------------ dựng
def variant_dir(b: dict, idx: int) -> Path:
    return batch_dir(b["project_dir"], b["id"]) / f"ban_{idx:03d}"


def voice_seed(b: dict, idx: int) -> int:
    """Seed giọng của bản idx: cố định theo lô + bản, nằm trong 0..2e9 (máy chủ giọng / ElevenLabs nhận số 31 bit)."""
    return (int(b["opts"]["seed"]) * 1000 + idx) % 2_000_000_000


def script_for(b: dict, idx: int) -> dict | None:
    sc = b.get("scripts") or []
    if not sc:
        return None
    return sc[(idx - 1) % len(sc)] if b["opts"]["levers"].get("script", True) else sc[0]


def voice_for(b: dict, idx: int) -> dict | None:
    """Giọng của bản idx: xoay vòng danh sách giọng (tắt nhóm 'Kịch bản + hook + giọng' -> luôn giọng đầu)."""
    o = b["opts"]
    k = (idx - 1) if o["levers"].get("script", True) else 0
    if o["voice_mode"] == "tts":
        vs = o.get("voices") or []
        if not vs:
            from . import tts_hub as H
            vs = [{"engine": H.default_engine(), "voice": None}]
        return {"kind": "tts", **vs[k % len(vs)]}
    if o["voice_mode"] == "folder":
        files = _audio(b["state"], "voice")
        return {"kind": "folder", "source": files[k % len(files)]} if files else None
    return None


def prepare_voice(b: dict, idx: int, st: dict, progress=None, cancel=None) -> dict | None:
    """Đặt lời thoại của bản idx vào state (mode smart) + tạo giọng / căn chữ bằng Quick Edit. Kết quả giữ trong lô
    (b['voice_cache']) -> dựng lại không tạo giọng lại nếu kịch bản + giọng không đổi."""
    from .quickedit import script as SC
    from .nhanban_script import text_of
    scr, vo = script_for(b, idx), voice_for(b, idx)
    if not scr and not (vo and vo["kind"] == "folder"):
        return None
    sc = SC.default_script()
    text = text_of(scr) if scr else ""
    info = {"hook": (scr or {}).get("hook", "")}
    paid = False
    if vo and vo["kind"] == "tts" and scr:
        sc.update(source="tts", text=text, engine=vo["engine"], engine_voice=vo.get("voice"),
                  seed=voice_seed(b, idx))
        if vo["engine"] == "elevenlabs":
            if not b["opts"].get("el_model"):
                raise CloneError("Chọn model ElevenLabs ở bước 3 (Giọng đọc)")
            sc["model_id"] = b["opts"]["el_model"]
            paid = True
        info["voice"] = f"{vo['engine']}{' · ' + str(vo['voice']) if vo.get('voice') else ''}"
    elif vo and vo["kind"] == "folder":
        sc.update(source="audio", audio=vo["source"]["id"], text=text)
        info["voice"] = vo["source"]["name"]
    else:
        sc.update(source="text", text=text)
        info["voice"] = "không giọng (chỉ phụ đề)"
    st["mode"] = "smart"
    cache = (b.get("voice_cache") or {}).get(str(idx))
    srcs = {x["id"]: x for x in st["sources"]}
    st["script"] = cache if cache and SC._key(cache, srcs) == SC._key(sc, srcs) else sc
    SC.prepare(st, batch_dir(b["project_dir"], b["id"]), progress=progress, cancel=cancel,
               confirm_paid=paid)                    # có phí: build_all đã hỏi duyệt CHUNG cho cả lô
    b.setdefault("voice_cache", {})[str(idx)] = st["script"]
    info["duration"] = SC.duration(st)
    return info


def build_variant(b: dict, idx: int, res: dict | None = None, progress=None, cancel=None) -> dict:
    """Lập + tạo dự án con cho bản idx. Dựng lại: dự án cũ đổi tên ..._cu_<giờ> (không xóa — có thể bạn đã sửa)."""
    from .quickedit import sequence
    st = json.loads(json.dumps(b["state"]))
    vinfo = prepare_voice(b, idx, st, progress=progress, cancel=cancel)
    vd = (vinfo or {}).get("duration")
    plan = plan_variant(b, idx, res, target=(vd + TAIL) if vd else None,      # chừa đuôi: không cắt chữ cuối
                        sentences=(st.get("script") or {}).get("segments") if vinfo else None)
    st["config"], st["edl"] = plan["config"], plan["edl"]
    if vinfo:
        st["config"]["captions"] = "script"
        plan["look"].update(voice=vinfo.get("voice"), hook=vinfo.get("hook"))
    dest = variant_dir(b, idx)
    if (dest / "project.json").exists():
        dest.rename(dest.with_name(f"{dest.name}_cu_{time.strftime('%H%M%S')}"))
    name = f"{b['name']} · bản {idx:02d}"
    sess = sequence.create_project(st, Path(b["project_dir"]), dest, name=name, progress=progress, cancel=cancel)
    if plan.get("first_tag"):
        plan["look"]["mo_dau"] = plan["first_tag"]
    v = {**{k: plan[k] for k in ("idx", "seed", "target", "duration", "look", "first", "shots")},
         "project_dir": str(dest), "status": "built", "built": _now(), "out": None, "revision": sess.load()["revision"]}
    vs = [x for x in b.get("variants", []) if x.get("idx") != idx] + [v]
    b["variants"] = sorted(vs, key=lambda x: x["idx"])
    save(b)
    return v


def paid_need(b: dict, todo: list[int]) -> dict | None:
    """Số câu / ký tự sẽ gửi ElevenLabs cho các bản cần tạo giọng mới (bản đã có giọng cùng kịch bản thì không tính)."""
    from .nhanban_script import text_of
    from .quickedit import script as SC
    n_var, chars, sents = 0, 0, 0
    for idx in todo:
        vo, scr = voice_for(b, idx), script_for(b, idx)
        if not (vo and vo["kind"] == "tts" and vo["engine"] == "elevenlabs" and scr):
            continue
        cache = (b.get("voice_cache") or {}).get(str(idx)) or {}
        txt = text_of(scr)
        if cache.get("text") == txt and cache.get("engine_voice") == vo.get("voice") and \
                cache.get("model_id") == b["opts"].get("el_model") and cache.get("prepared"):
            continue
        n_var += 1
        chars += len(txt)
        sents += len(SC.sentences(txt))
    return {"variants": n_var, "chars": chars, "sentences": sents} if n_var else None


def build_all(b: dict, progress=None, cancel=None, only: list[int] | None = None) -> dict:
    import contextlib
    res = analyses(b)
    say = progress or (lambda s: None)
    done, errors = [], []
    todo = only or list(range(1, b["opts"]["count"] + 1))
    need = paid_need(b, todo)
    ticket = contextlib.nullcontext()
    if need and not b["opts"].get("el_model"):
        raise CloneError("Chọn model ElevenLabs ở bước 3 (Giọng đọc) trước khi dựng")
    if need:                                          # 1 lần duyệt chi phí cho cả lô (không hỏi từng câu)
        from .ai_hub import cost
        model = b["opts"].get("el_model") or "?"
        est = None
        try:
            from . import tts_hub as H
            e = H.engine("elevenlabs").estimate("x" * need["chars"], model)
            est = f"≈ {e['charged_chars']:,} ký tự (credit) trừ vào gói" if e.get("charged_chars") is not None else None
        except Exception:  # noqa: BLE001 — chưa tải danh sách model -> không ước tính
            est = None
        ticket = cost.ensure(cost.PaidTask(
            "elevenlabs", model, f"Giọng ElevenLabs cho {need['variants']} bản nhân bản",
            f"{need['sentences']} câu kịch bản ({need['chars']} ký tự), không gửi video", f"{need['chars']} ký tự",
            estimate=est, warning=None if est else "Chưa có hệ số tính phí của model — tối đa bằng số ký tự",
            max_requests=need["sentences"] + 2))
    with ticket:
        for k, idx in enumerate(todo):
            if cancel and cancel():
                break
            say(f"Đang dựng bản {idx} ({k + 1}/{len(todo)})…")
            try:
                done.append(build_variant(b, idx, res, progress=say, cancel=cancel)["idx"])
            except Exception as e:  # noqa: BLE001 — 1 bản lỗi không dừng cả lô
                errors.append({"idx": idx, "error": str(e)[:300]})
    md = min_diffs(b)
    for v in b["variants"]:
        v["min_diff"] = md.get(v["idx"])
    save(b)
    return {"built": done, "errors": errors, "low_diff": [i for i, d in md.items() if d < WARN_DIFF]}


def export_variant(b: dict, idx: int, out: str | None = None, draft: bool = False, progress=None, cancel=None) -> dict:
    from .quickedit import sequence
    from .session import Session
    v = next((x for x in b["variants"] if x["idx"] == idx), None)
    if not v:
        raise CloneError(f"Bản {idx} chưa dựng")
    out = Path(out) if out else Path(b["project_dir"]) / "exports" / "nhan_ban" / b["id"] / f"ban_{idx:03d}.mp4"
    r = sequence.render(Session.open(v["project_dir"]), out, b["opts"]["aspect"], draft=draft, progress=progress,
                        cancel=cancel)
    v["out"], v["status"] = str(out), "exported"
    save(b)
    return r
