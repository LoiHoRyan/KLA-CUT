"""Lệnh KLACUT Quick Edit. Dữ liệu ghi vào <dự án>/quickedit/qe.json, KHÔNG sửa project.json / timeline của dự án đang mở.

Dùng chung cho GUI, CLI, MCP và agent. Các lệnh qe_* (trừ qe_apply_edl) là 'action': không tạo mục Undo của timeline vì
không đụng timeline; Quick Edit có Hoàn tác / Làm lại riêng cho EDL (qe_undo / qe_redo) và bản sao lưu qe.json.bak.
qe_apply_edl là lệnh 'edit' chỉ chạy trên dự án MỚI / dự án xem trước do Quick Edit tạo (một bước Undo ở dự án đó)."""
from __future__ import annotations

from pathlib import Path

from . import media as M
from . import project as P
from .commands import A, B, I, N, O, S, _add_clip, command
from .quickedit import edl as E
from .quickedit import ingest, modes, store


def _src_map(st: dict) -> dict:
    return {s["id"]: s for s in st["sources"]}


def _summary(st: dict) -> dict:
    edl = E.EDL.from_dict(st["edl"])
    srcs = st["sources"]
    return {"revision": st["revision"], "step": st["step"], "mode": st["mode"], "template": st["template"],
            "config": st["config"],
            "sources": {"total": len(srcs), "ok": sum(s["status"] == "ok" for s in srcs),
                        "broken": sum(s["status"] == "broken" for s in srcs),
                        "missing": sum(s["status"] == "missing" for s in srcs),
                        "video": sum(s["kind"] == "video" for s in srcs),
                        "image": sum(s["kind"] == "image" for s in srcs),
                        "audio": sum(s["kind"] == "audio" for s in srcs)},
            "storyboard": [{"id": e.id, "asset": e.asset_id, "kind": e.kind, "src_in": e.src_in, "src_out": e.src_out,
                            "tl_in": e.tl_in, "tl_out": e.tl_out, "approval": e.approval} for e in edl.storyboard()],
            "duration": round(edl.total_duration(), 3),
            "edl_errors": edl.validate(_src_map(st))}


def _save(ctx, st: dict, msg: str) -> dict:
    store.log(st, msg)
    return store.save(ctx.sess.dir, st)


@command("qe_show", "Quick Edit: xem trạng thái (bước, chế độ, cấu hình, số nguồn, storyboard, lỗi EDL).",
         {"sources": B("liệt kê chi tiết từng nguồn")}, kind="query")
def qe_show(ctx, sources: bool = False):
    st = store.load(ctx.sess.dir)
    out = _summary(st)
    if sources:
        out["source_list"] = [{k: s.get(k) for k in ("id", "name", "kind", "duration", "width", "height", "fps",
                                                      "status", "error", "path")} for s in st["sources"]]
    if st.get("_recovered"):
        out["recovered"] = st["_recovered"]
    return out


@command("qe_import", "Quick Edit: nhập nguồn (file / thư mục; video, ảnh, âm thanh). Đọc thời lượng, độ phân giải, "
         "FPS; phát hiện file trùng và file lỗi. Chỉ liên kết đường dẫn, không chép file.",
         {"paths": A("đường dẫn file hoặc thư mục"), "recursive": B("quét cả thư mục con (mặc định có)"),
          "from_project": S("'library' = media của dự án, 'timeline' = media đang trên timeline")}, kind="action")
def qe_import(ctx, paths: list | None = None, recursive: bool = True, from_project: str | None = None):
    st = store.load(ctx.sess.dir)
    rev = st["revision"]
    ps, origin = list(paths or []), "file"
    if from_project:
        if from_project not in ("library", "timeline"):
            raise ValueError("from_project phải là 'library' hoặc 'timeline'")
        ps += ingest.project_media_paths(ctx.sess.load(), used_only=from_project == "timeline")
        origin = from_project
    if not ps:
        raise ValueError("Chưa có đường dẫn nào để nhập")
    rep = ingest.add_sources(st, ps, origin=origin, recursive=recursive)
    store.log(st, f"Nhập {len(rep['added'])} nguồn ({len(rep['broken'])} lỗi, {len(rep['duplicates'])} trùng bỏ qua)")
    store.save(ctx.sess.dir, st, expect_revision=rev)
    return {**rep, "summary": _summary(st)["sources"]}


@command("qe_remove", "Quick Edit: loại nguồn khỏi danh sách (và cảnh dùng nguồn đó). KHÔNG xóa file gốc.",
         {"ids": A("id nguồn, ví dụ s0001")}, ["ids"], kind="action")
def qe_remove(ctx, ids: list):
    st = store.load(ctx.sess.dir)
    r = ingest.remove_sources(st, ids)
    _save(ctx, st, f"Loại {len(r['removed'])} nguồn khỏi danh sách (file gốc giữ nguyên)")
    return r


@command("qe_mode", "Quick Edit: chọn chế độ dựng (auto | script | template | smart) và mẫu (khi chọn template).",
         {"mode": S("auto | script | template | smart"),
          "template": S("product_ad | vlog | review | story | social_short | preset")}, ["mode"], kind="action")
def qe_mode(ctx, mode: str, template: str | None = None):
    modes.check_mode(mode, template)
    st = store.load(ctx.sess.dir)
    st["mode"] = mode
    st["template"] = template if mode == "template" else None
    _save(ctx, st, f"Chọn chế độ: {modes.MODES[mode][0]}")
    return {"mode": mode, "template": st["template"]}


@command("qe_config", "Quick Edit: cấu hình tỷ lệ (9:16 | 16:9 | 1:1) và thời lượng (auto = AI đề xuất, manual + giây).",
         {"aspect": S("9:16 | 16:9 | 1:1"), "duration_mode": S("auto | manual"), "duration": N("giây (manual)"),
          "notes": S("ghi chú yêu cầu"), "fit": S("auto | cover | blur | contain"),
          "music": S("id nguồn âm thanh làm nhạc nền (rỗng = không)"), "music_volume": N("0–2, mặc định 0.35"),
          "captions": S("auto | none | script | speech"), "caption_preset": S("kiểu phụ đề (tiktok_pop, karaoke…)"),
          "transition": S("none | kiểu chuyển cảnh (x_fade, blur, whip…)"), "transition_duration": N("giây"),
          "motion": S("none | images | all"), "color": S("none | auto | vivid | soft | warm | mono | tên LUT"),
          "logo": S("id nguồn ảnh hoặc đường dẫn ảnh logo (rỗng = không)"), "logo_pos": S("tr | tl | br | bl"),
          "logo_size": N("0.05–0.5 bề ngang"), "source_audio": S("auto | keep | low | mute"),
          "voice_volume": N("0–3, mặc định 1")},
         kind="action")
def qe_config(ctx, **kw):
    st = store.load(ctx.sess.dir)
    for k in ("music", "logo"):
        if kw.get(k) == "":
            kw[k] = None
    st["config"] = modes.check_config({**st["config"], **kw})
    _save(ctx, st, "Cập nhật cấu hình")
    return st["config"]


@command("qe_step", "Quick Edit: đặt bước đang làm (sources | mode | config | draft | review).",
         {"step": S("sources | mode | config | draft | review")}, ["step"], kind="action")
def qe_step(ctx, step: str):
    if step not in store.STEPS:
        raise ValueError(f"Bước không hợp lệ: {step}")
    st = store.load(ctx.sess.dir)
    st["step"] = step
    store.save(ctx.sess.dir, st)
    return {"step": step}


@command("qe_storyboard", "Quick Edit: sửa storyboard (track V1 của EDL). action = add | move | remove | set | reorder.",
         {"action": S("add | move | remove | set | reorder"), "source": S("id nguồn (add)"),
          "scene": S("id cảnh (move/remove/set)"), "index": I("vị trí (add/move)"),
          "duration": N("thời lượng giây"), "src_in": N("điểm vào nguồn"), "src_out": N("điểm ra nguồn"),
          "order": A("thứ tự id cảnh (reorder)"), "approval": S("pending | approved | rejected"),
          "reason": S("lý do chọn cảnh")}, ["action"], kind="action")
def qe_storyboard(ctx, action: str, source: str | None = None, scene: str | None = None, index: int | None = None,
                  duration: float | None = None, src_in: float | None = None, src_out: float | None = None,
                  order: list | None = None, approval: str | None = None, reason: str | None = None):
    st = store.load(ctx.sess.dir)
    edl = E.EDL.from_dict(st["edl"])
    srcs = _src_map(st)
    out = {}
    if action == "add":
        if source not in srcs:
            raise KeyError(f"Không có nguồn '{source}'")
        e = edl.add(srcs[source], index=index, duration=duration, src_in=src_in, reason=reason or "")
        out["scene"] = e.id
    elif action == "move":
        edl.move(scene, index if index is not None else 0)
    elif action == "remove":
        edl.remove(scene)
    elif action == "reorder":
        edl.reorder(list(order or []))
    elif action == "set":
        e = edl.get(scene)
        if duration is not None or src_in is not None or src_out is not None:
            edl.set_range(scene, srcs.get(e.asset_id, {}), src_in=src_in, src_out=src_out, duration=duration)
        kw = {k: v for k, v in (("approval", approval), ("reason", reason)) if v is not None}
        if kw:
            edl.set_fields(scene, **kw)
    else:
        raise ValueError("action phải là add | move | remove | set | reorder")
    errs = edl.validate(srcs)
    if errs:
        raise E.EDLError("EDL không hợp lệ, không lưu: " + "; ".join(errs))
    store.push_undo(st, f"Storyboard: {action}")
    st["edl"] = edl.to_dict()
    _save(ctx, st, f"Storyboard: {action}")
    return {**out, "storyboard": _summary(st)["storyboard"], "duration": round(edl.total_duration(), 3)}


# ============================================================================ Mốc 2
def _load_analyses(st: dict, progress=None, cancelled=None):
    from .quickedit import analyze as AN
    res, errs = AN.analyze_all(st["sources"], progress=progress, cancelled=cancelled)
    st["analysis"] = {sid: AN.summary(r) for sid, r in res.items()}
    for e in errs:
        st["analysis"][e["id"]] = {"error": e["error"]}
    return res, errs


@command("qe_analyze", "Quick Edit: phân tích thật các video / ảnh (độ nét, sáng, chuyển động, rung, cắt cảnh, âm lượng).",
         {}, kind="action")
def qe_analyze(ctx):
    st = store.load(ctx.sess.dir)
    res, errs = _load_analyses(st)
    _save(ctx, st, f"Phân tích {len(res)} nguồn ({len(errs)} lỗi)")
    return {"analysis": st["analysis"], "errors": errs}


@command("qe_draft", "Quick Edit: AI dựng nháp — phân tích thật, chọn khoảnh khắc, lập EDL mới (EDL cũ hoàn tác được).",
         {}, kind="action")
def qe_draft(ctx):
    from .quickedit import planner as PL
    from .quickedit import deep as DP
    from .quickedit import script as SC
    st = store.load(ctx.sess.dir)
    if SC.wants(st):
        SC.prepare(st, ctx.sess.dir)                                # tạo giọng / chép lời (có lưu đệm)
        store.save(ctx.sess.dir, st)
    res, errs = _load_analyses(st)
    st["content"], st["take_groups"], errs2 = DP.scan_all(st)      # quét chuyên sâu nhanh (có lưu đệm)
    errs += errs2
    edl, rep = PL.plan(st, res)
    store.push_undo(st, "AI dựng nháp")
    st["edl"] = edl.to_dict()
    st["step"] = "draft"
    _save(ctx, st, f"AI dựng nháp: {rep['scenes']} cảnh từ {rep['sources_used']}/{rep['sources']} nguồn, "
                   f"{rep['duration']:.1f}s")
    return {**rep, "errors": errs, "storyboard": _summary(st)["storyboard"]}


@command("qe_replace", "Quick Edit: thay một cảnh bằng đoạn khác (giữ vị trí và thời lượng nếu nguồn đủ dài).",
         {"scene": S("id cảnh"), "source": S("id nguồn"), "src_in": N("điểm vào"), "duration": N("giây")},
         ["scene", "source"], kind="action")
def qe_replace(ctx, scene: str, source: str, src_in: float = 0.0, duration: float | None = None):
    st = store.load(ctx.sess.dir)
    srcs = _src_map(st)
    if source not in srcs:
        raise KeyError(f"Không có nguồn '{source}'")
    from .quickedit import analyze as AN
    edl = E.EDL.from_dict(st["edl"])
    store.push_undo(st, f"Thay cảnh {scene}")
    q, why = None, ""
    cached = AN.load_cached(srcs[source]) if srcs[source]["kind"] != "audio" else None
    if cached is not None:                              # điểm thật của đoạn thay thế (nếu đã phân tích)
        others = {k: v for k, v in ((s["id"], AN.load_cached(s)) for s in st["sources"]
                                    if s["status"] == "ok" and s["kind"] != "audio") if v is not None}
        seg = next((g for g in AN.finalize(others).get(source, {}).get("segments", [])
                    if abs(g["start"] - float(src_in or 0.0)) < 0.05), None)
        if seg:
            q = seg["score"]
            why = f"Thay bằng {srcs[source]['name']} {seg['start']:.1f}s (điểm {q:.2f}: {', '.join(seg['good'])})"
    edl.replace(scene, srcs[source], src_in=src_in or 0.0, duration=duration, quality=q, reason=why)
    errs = edl.validate(srcs)
    if errs:
        raise E.EDLError("EDL không hợp lệ, không lưu: " + "; ".join(errs))
    st["edl"] = edl.to_dict()
    _save(ctx, st, f"Thay cảnh {scene} bằng {srcs[source]['name']}")
    return {"storyboard": _summary(st)["storyboard"]}


@command("qe_undo", "Quick Edit: hoàn tác thay đổi storyboard / EDL gần nhất.", {}, kind="action")
def qe_undo(ctx):
    st = store.load(ctx.sess.dir)
    lab = store.undo(st)
    _save(ctx, st, f"Hoàn tác: {lab}")
    return {"undone": lab, "storyboard": _summary(st)["storyboard"]}


@command("qe_redo", "Quick Edit: làm lại thay đổi vừa hoàn tác.", {}, kind="action")
def qe_redo(ctx):
    st = store.load(ctx.sess.dir)
    lab = store.redo(st)
    _save(ctx, st, f"Làm lại: {lab}")
    return {"redone": lab, "storyboard": _summary(st)["storyboard"]}


@command("qe_preview", "Quick Edit: dựng bản xem trước (nháp, phát được) từ EDL hiện tại bằng bộ dựng mặc định.",
         {"out": S("file mp4 (mặc định quickedit/drafts/)"), "force": B("dựng lại kể cả khi đã có bản cùng EDL")},
         kind="action")
def qe_preview(ctx, out: str | None = None, force: bool = False):
    from .quickedit import sequence as SQ
    st = store.load(ctx.sess.dir)
    h = SQ.edl_hash(st)
    f = Path(out) if out else SQ.draft_path(ctx.sess.dir, h)
    if f.is_file() and f.stat().st_size > 0 and not force and not out:
        r = {"out": str(f), "cached": True}
    else:
        ps = SQ.preview_session(st, ctx.sess.dir)
        r = SQ.render(ps, f, st["config"]["aspect"], draft=True)
    st = store.load(ctx.sess.dir)
    st["draft"] = {"file": str(f), "hash": h, "time": store._now(), "duration": r.get("duration")}
    _save(ctx, st, f"Dựng xem trước: {f.name}")
    return {"file": str(f), "hash": h, "render": r}


@command("qe_create_project", "Quick Edit: tạo DỰ ÁN KLACUT MỚI từ EDL (mỗi cảnh = 1 clip chỉnh được; không ghi đè dự án "
         "đang mở; liên kết file gốc, không chép video).",
         {"dest": S("thư mục dự án mới (mặc định: cạnh dự án hiện tại, tên _QE_<thời gian>)"), "name": S("tên")},
         kind="action")
def qe_create_project(ctx, dest: str | None = None, name: str | None = None):
    from .quickedit import sequence as SQ
    st = store.load(ctx.sess.dir)
    d = Path(dest) if dest else SQ.default_dest(ctx.sess.dir)
    s = SQ.create_project(st, ctx.sess.dir, d, name)
    st = store.load(ctx.sess.dir)
    st.setdefault("sequences", []).append({"id": f"q{len(st['sequences']) + 1:03d}", "kind": "project",
                                            "path": str(s.dir), "edl_hash": SQ.edl_hash(st),
                                            "created": store._now(), "scenes": len(st["edl"]["entries"])})
    _save(ctx, st, f"Tạo dự án mới: {s.dir}")
    p = s.load()
    # không đếm clip tiếng gốc tự tách (đi kèm clip hình) -> số clip đã đặt như trước
    return {"project": str(s.dir), "clips": sum(1 for t in p["tracks"] for c in t["clips"] if not c.get("linked")),
            "media": len(p["media"]), "revision": p["revision"]}


@command("qe_apply_edl", "Quick Edit (nội bộ): đặt các cảnh EDL thành clip trên timeline của dự án NÀY (dự án do Quick "
         "Edit tạo). Một lệnh = một bước Undo. Mốc 3: giọng đọc (track GIỌNG ĐỌC), nhạc nền (track NHẠC NỀN, tự giảm khi có lời), "
         "tiếng gốc, phụ đề, chuyển cảnh, chuyển động, màu, logo (V2) — tất cả là clip / thuộc tính sửa được.",
         {"edl": O("EDL"), "sources": O("{id nguồn: đường dẫn}"), "fit": S("auto | cover | blur | contain"),
          "music": S("đường dẫn nhạc nền"), "music_volume": N("0–2"),
          "replace": B("xóa clip cũ trước (chỉ cho dự án xem trước của Quick Edit)"),
          "meta": O("thông tin Quick Edit ghi vào meta.quick_edit"),
          "voice": A("clip giọng đọc [{path,start,src_in,src_out,name}]", {"type": "object"}),
          "voice_volume": N("âm lượng giọng 0–3"), "source_volume": N("âm lượng tiếng gốc video 0–2"),
          "captions": A("phụ đề [{start,end,text,words}]", {"type": "object"}), "caption_preset": S("kiểu phụ đề"),
          "transition": O("{kind, duration, every}"), "motion": S("images | all"),
          "color": O("{preset} | {values:{brightness,contrast,saturation}} | {scenes:{id:{...}}}"),
          "caption_style": O("thông số kiểu phụ đề (captions_style) từ Style Preset"),
          "logo": O("{path, pos, size}")}, ["edl", "sources"])
def qe_apply_edl(ctx, edl: dict, sources: dict, fit: str = "auto", music: str | None = None,
                 music_volume: float = 0.35, replace: bool = False, meta: dict | None = None,
                 voice: list | None = None, voice_volume: float = 1.0, source_volume: float = 1.0,
                 captions: list | None = None, caption_preset: str | None = None, transition: dict | None = None,
                 motion: str | None = None, color: dict | None = None, logo: dict | None = None,
                 caption_style: dict | None = None):
    from .commands import captions_set, track_add
    p = ctx.p
    role = (p.get("meta") or {}).get("quick_edit", {}).get("role")
    if replace:
        if role != "preview" and any(t["clips"] for t in p["tracks"]):
            raise RuntimeError("Chỉ được làm mới dự án xem trước của Quick Edit (không xóa clip dự án khác)")
        for t in p["tracks"]:                          # dự án xem trước: dựng lại toàn bộ từ EDL
            t["clips"] = []
        p["captions"]["items"] = []
    elif any(t["clips"] for t in p["tracks"]) or p["captions"]["items"]:
        raise RuntimeError("Timeline đã có clip — Quick Edit chỉ dựng vào dự án mới (không ghi đè)")
    if fit not in modes.FITS:
        raise ValueError(f"fit không hợp lệ: {fit}")
    if not 0.0 <= float(source_volume) <= 2.0 or not 0.0 <= float(voice_volume) <= 3.0:
        raise ValueError("Âm lượng ngoài khoảng cho phép")
    by_path = {v["path"]: k for k, v in p["media"].items()}

    raw = {}

    def media_id(path: str) -> str:
        if path in raw:
            return raw[path]
        info = M.probe(path)
        if info["path"] in by_path:
            raw[path] = by_path[info["path"]]
            return raw[path]
        mid = P.next_id(p, "m")
        p["media"][mid] = info
        by_path[info["path"]] = raw[path] = mid
        return mid

    def ensure_track(kind: str, tid: str, name: str) -> str:
        if not any(t["id"] == tid for t in p["tracks"]):
            track_add(ctx, kind, id=tid, name=name)
        return tid

    W, H = p["settings"]["width"], p["settings"]["height"]
    entries = sorted(E.EDL.from_dict(edl).entries, key=lambda e: (e.track, e.tl_in))
    scenes = []
    for e in entries:
        if e.track != "V1":
            continue
        path = sources.get(e.asset_id) or e.source_path
        mid = media_id(path)
        m = p["media"][mid]
        f = fit
        if f == "auto":
            same = (m["width"] >= m["height"]) == (W >= H)
            f = "cover" if same else "blur"
        c = _add_clip(ctx, mid, track="V1", start=e.tl_in, src_in=e.src_in, src_out=e.src_out, fit=f,
                      volume=float(source_volume))
        scenes.append({"scene": e.id, "clip": c["id"], "asset": e.asset_id, "kind": m["kind"]})
    total = max((e.tl_out for e in entries if e.track == "V1"), default=0.0)
    voice_clips = []
    vtrack = P.audio_track(p, "voice")["id"] if voice else None      # 24/11: giọng -> GIỌNG ĐỌC, nhạc -> NHẠC NỀN
    for v in voice or []:
        mid = media_id(v["path"])
        if p["media"][mid]["kind"] != "audio":
            raise ValueError("Giọng đọc phải là file âm thanh")
        c = _add_clip(ctx, mid, track=vtrack, start=float(v.get("start", 0.0)), src_in=float(v.get("src_in", 0.0)),
                      src_out=min(float(v["src_out"]), float(p["media"][mid]["duration"])), volume=float(voice_volume),
                      role="voice", name=v.get("name") or "")
        voice_clips.append(c["id"])
    vend = max((P.clip_end(c) for t in p["tracks"] if t["id"] == vtrack for c in t["clips"]), default=0.0)
    total = max(total, vend) if voice_clips else total
    music_clip = None
    if music and total > 0:
        mid = media_id(music)
        m = p["media"][mid]
        if m["kind"] != "audio":
            raise ValueError("Nhạc nền phải là file âm thanh")
        mt = P.audio_track(p, "music")["id"]
        c = _add_clip(ctx, mid, track=mt, start=0.0, src_in=0.0, src_out=min(float(m["duration"]), total),
                      volume=music_volume, role="music", fade_out=min(1.5, total / 4))
        music_clip = c["id"]
        if voice_clips:
            p["settings"]["duck"] = True               # nhạc tự giảm khi có lời (sidechain khi xuất)
    n_cap = 0
    if captions:
        captions_set(ctx, captions)
        n_cap = len(p["captions"]["items"])
        if caption_preset:
            from .commands_vlog import captions_preset
            captions_preset(ctx, caption_preset)
        if caption_style:
            from .commands import REGISTRY, captions_style
            ok = set(REGISTRY["captions_style"].params)
            captions_style(ctx, **{k: v for k, v in caption_style.items() if k in ok})
    n_tr = 0
    if transition and transition.get("kind") not in (None, "none") and len(scenes) > 1:
        from .commands_pro import transition_add
        n_tr = transition_add(ctx, transition["kind"], duration=transition.get("duration"), all=True,
                              every=int(transition.get("every") or 1), min_gap=0.8)["applied"]
    n_mo = 0
    if motion in ("images", "all"):
        from .commands_pro import clip_motion
        cyc = ("in", "panR", "out", "panL")
        for i, sc in enumerate(scenes):
            if sc["kind"] == "image" or motion == "all":
                clip_motion(ctx, sc["clip"], cyc[i % 4], strength=0.12 if sc["kind"] == "image" else 0.07)
                n_mo += 1
    n_col = 0
    if color:
        from .commands_editor import clip_color
        if color.get("preset"):
            clip_color(ctx, all=True, preset=color["preset"])
            n_col = len(scenes)
        if color.get("values"):
            clip_color(ctx, all=True, **{k: v for k, v in color["values"].items()
                                         if k in ("brightness", "contrast", "saturation")})
            n_col = len(scenes)
        for sc in scenes:
            adj = (color.get("scenes") or {}).get(sc["scene"])
            if adj:
                clip_color(ctx, clip=sc["clip"], **{k: adj[k] for k in ("brightness", "contrast", "saturation") if k in adj})
                n_col += 1
    logo_clip = None
    if logo and total > 0:
        from .quickedit.finish import logo_pip
        mid = media_id(logo["path"])
        m = p["media"][mid]
        if m["kind"] != "image":
            raise ValueError("Logo phải là file ảnh (PNG nền trong suốt là đẹp nhất)")
        tid = ensure_track("video", "V2", "Logo")
        c = _add_clip(ctx, mid, track=tid, start=0.0, src_in=0.0, src_out=total, fit="contain", role="sfx", mute=True,
                      name="Logo", pip=logo_pip(logo.get("pos", "tr"), float(logo.get("size", 0.16)), m["width"],
                                                m["height"], W, H))
        logo_clip = c["id"]
    p.setdefault("meta", {})["quick_edit"] = {**(meta or {}), "scenes": scenes, "music_clip": music_clip,
                                              "voice_clips": voice_clips, "captions": n_cap, "transitions": n_tr,
                                              "motion": n_mo, "color": n_col, "logo_clip": logo_clip}
    ctx.label = f"Quick Edit: dựng {len(scenes)} cảnh lên timeline"
    return {"clips": len(scenes), "music_clip": music_clip, "duration": round(total, 3), "voice_clips": len(voice_clips),
            "captions": n_cap, "transitions": n_tr, "motion": n_mo, "color": n_col, "logo_clip": logo_clip}


# ============================================================================ Mốc 2B – đọc hiểu nguồn
@command("qe_deep_scan", "Quick Edit: quét chuyên sâu nhanh — máy quay / fps (slow-mo), nghiêng, khuôn mặt (YuNet), lời nói "
         "(Silero VAD), A-roll / B-roll, điểm 0–100, nhóm take, nhận xét. Chạy trên máy, không phí.", {}, kind="action")
def qe_deep_scan(ctx):
    from .quickedit import deep as DP
    st = store.load(ctx.sess.dir)
    _load_analyses(st)
    st["content"], st["take_groups"], errs = DP.scan_all(st)
    ins = DP.insights(st["sources"], st["content"], st["take_groups"])
    _save(ctx, st, f"Quét chuyên sâu {len(st['content'])} nguồn, {len(st['take_groups'])} nhóm take")
    return {"content": st["content"], "take_groups": st["take_groups"], "insights": ins, "errors": errs}


@command("qe_understand", "Quick Edit: đọc hiểu nội dung bằng Qwen3-VL (Ollama trên máy) + chép lời (Whisper) cho clip có "
         "tiếng nói. Có lưu đệm; chạy tiếp được.", {"limit": I("tối đa bao nhiêu nguồn (mặc định tất cả)"),
                                                  "transcribe": B("chép lời clip có thoại (mặc định có)")},
         kind="action")
def qe_understand(ctx, limit: int | None = None, transcribe: bool = True):
    from .quickedit import deep as DP
    chk = DP.ollama_check()
    if not chk["ok"]:
        raise RuntimeError(chk["error"] or f"Ollama chưa có model {chk.get('model')}")
    st = store.load(ctx.sess.dir)
    if not st.get("content"):
        _load_analyses(st)
        st["content"], st["take_groups"], _ = DP.scan_all(st)
    todo = [s for s in st["sources"] if s["status"] == "ok" and s["kind"] in ("video", "image")
            and (not (st["content"].get(s["id"]) or {}).get("mo_ta")
                 or (transcribe and (st["content"].get(s["id"]) or {}).get("talking")
                     and not (st["content"].get(s["id"]) or {}).get("transcript")))]
    done, errs = [], []
    todo = todo[: limit or None]
    # lượt 1: Qwen3-VL cho mọi clip; giải phóng model; lượt 2: Whisper (tránh tràn VRAM card 8 GB)
    for vl_pass in (True, False):
        if not vl_pass and not transcribe:
            break
        for s in todo:
            if any(e["id"] == s["id"] for e in errs):
                continue
            try:
                st["content"][s["id"]] = DP.understand_one(s, st["content"], do_transcript=not vl_pass,
                                                           do_vl=vl_pass, frames=st["config"].get("vl_frames"))
                if s["id"] not in done:
                    done.append(s["id"])
            except Exception as e:                                      # 1 clip lỗi không dừng cả lô
                errs.append({"id": s["id"], "name": s["name"], "error": str(e)[:300]})
            store.save(ctx.sess.dir, st)                                 # lưu từng clip: dừng giữa chừng không mất
        if vl_pass and transcribe and any((st["content"].get(x["id"]) or {}).get("talking") for x in todo):
            DP.ollama_unload()
    _save(ctx, st, f"Đọc hiểu {len(done)} nguồn ({len(errs)} lỗi)")
    return {"done": done, "errors": errs, "remaining": max(0, len(todo) - len(done) - len(errs))}


@command("qe_search", "Quick Edit: tìm nguồn theo câu chữ (mô tả AI, tag, chữ trên hình, lời thoại, ghi chú; không dấu).",
         {"query": S("câu tìm, ví dụ 'người chơi cầu lông áo đỏ'")}, ["query"], kind="query")
def qe_search(ctx, query: str):
    from .quickedit import deep as DP
    st = store.load(ctx.sess.dir)
    return {"results": DP.search(st.get("content") or {}, st["sources"], query)}


@command("qe_content_set", "Quick Edit: sửa tay mô tả / ghi chú nội dung một nguồn (AI không ghi đè nữa).",
         {"source": S("id nguồn"), "mo_ta": S("mô tả"), "note": S("ghi chú"), "tags": A("tag")}, ["source"],
         kind="action")
def qe_content_set(ctx, source: str, mo_ta: str | None = None, note: str | None = None, tags: list | None = None):
    st = store.load(ctx.sess.dir)
    if source not in _src_map(st):
        raise KeyError(f"Không có nguồn '{source}'")
    c = st.setdefault("content", {}).setdefault(source, {})
    for k, v in (("mo_ta", mo_ta), ("note", note), ("tags", tags)):
        if v is not None:
            c[k] = v
    c["edited"] = True
    _save(ctx, st, f"Sửa nội dung {source}")
    return c


# ============================================================================ Mốc 3 – lời thoại
@command("qe_script_set", "Quick Edit: đặt lời thoại cho 'Dựng theo lời thoại' / AI AUTOEDIT SMART KLACUT. source = tts (đọc "
         "kịch bản bằng KLACUT Voice V2/V3/V4, LoRA 120, ElevenLabs) | audio (file MP3/WAV đã nhập) | text (chỉ chữ).",
         {"source": S("tts | audio | text"), "text": S("kịch bản (mỗi câu một dòng hoặc ngắt bằng dấu chấm)"),
          "audio": S("id nguồn âm thanh làm giọng (source=audio)"),
          "engine": S("voice_v2 (mặc định) | voice_v3 | voice_v4 | lora120 | elevenlabs"),
          "engine_voice": S("giọng / kiểu giọng của engine"), "seed": I("seed cố định (tùy chọn)"),
          "model_id": S("model ElevenLabs")}, kind="action")
def qe_script_set(ctx, **kw):
    from . import tts_hub as H
    from .quickedit import script as SC
    st = store.load(ctx.sess.dir)
    sc = st.setdefault("script", SC.default_script())
    if "source" in kw and kw["source"] not in SC.SOURCES:
        raise ValueError(f"source phải là: {', '.join(SC.SOURCES)}")
    if kw.get("engine") and kw["engine"] not in H.ENGINES:
        raise ValueError(f"engine phải là: {', '.join(H.ENGINES)}")
    if kw.get("audio"):
        a = _src_map(st).get(kw["audio"])
        if not a or a["kind"] != "audio":
            raise ValueError("audio phải là id nguồn âm thanh đã nhập (MP3/WAV)")
    for k in ("source", "text", "audio", "engine", "engine_voice", "seed", "model_id"):
        if k in kw:
            sc[k] = kw[k] if kw[k] != "" else None
    if sc.get("text") is None:
        sc["text"] = ""
    _save(ctx, st, f"Lời thoại: {SC.SOURCES[sc['source']]}")
    return {k: sc.get(k) for k in ("source", "audio", "engine", "engine_voice", "seed")} | {
        "sentences": len(SC.sentences(sc.get("text") or "")), "prepared": SC.is_prepared(st)}


@command("qe_script_prepare", "Quick Edit: tạo giọng đọc (TTS) hoặc chép lời file giọng (Whisper) và tính mốc từng câu / từng "
         "chữ. ElevenLabs tính phí: cần confirm_paid=true sau khi người dùng đồng ý chi phí.",
         {"confirm_paid": B("đồng ý chi phí ElevenLabs")}, kind="action")
def qe_script_prepare(ctx, confirm_paid: bool = False):
    from .quickedit import script as SC
    st = store.load(ctx.sess.dir)
    rep = SC.prepare(st, ctx.sess.dir, confirm_paid=confirm_paid)
    _save(ctx, st, f"Chuẩn bị lời thoại: {rep.get('segments')} câu, {rep.get('duration', 0):.1f}s ({rep.get('method')})")
    return {**rep, "segments": [{k: g.get(k) for k in ("id", "text", "caption", "query", "start", "end")}
                                for g in st["script"]["segments"]]}


@command("qe_script_segment", "Quick Edit: sửa một câu lời thoại — caption (chữ phụ đề), query (từ khóa tìm cảnh), text (lời "
         "đọc; cần tạo giọng lại câu đó).", {"segment": S("id câu, ví dụ l003"), "caption": S("chữ phụ đề"),
                                            "query": S("từ khóa tìm cảnh"), "text": S("lời đọc mới")},
         ["segment"], kind="action")
def qe_script_segment(ctx, segment: str, caption: str | None = None, query: str | None = None, text: str | None = None):
    from .quickedit import script as SC
    st = store.load(ctx.sess.dir)
    g = SC.set_segment(st, segment, caption=caption, query=query, text=text)
    _save(ctx, st, f"Sửa câu {segment}")
    return {**{k: g.get(k) for k in ("id", "text", "caption", "query", "start", "end")}, "prepared": SC.is_prepared(st)}


@command("qe_gpu_status", "Quick Edit: VRAM GPU và tác vụ AI đang giữ chỗ (hàng đợi GPU của KLACUT).", {}, kind="query")
def qe_gpu_status(ctx):
    from . import gpu_guard as G
    return G.status()
