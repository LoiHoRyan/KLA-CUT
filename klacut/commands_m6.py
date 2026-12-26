"""Lệnh Mốc 6: xuất đa tỷ lệ / hàng loạt / kiểm tra file, Smart Reframe, phiên bản, khôi phục, relink, dữ liệu,
dựng lại từng phần. Dùng chung cho GUI / CLI / agent."""
from __future__ import annotations

import time
from pathlib import Path

from . import project as P
from .commands import A, B, I, N, O, S, Ctx, _r, command


# =================================================================== XUẤT
@command("export_formats", "XUẤT: các tỷ lệ, độ phân giải (điểm ảnh), FPS, chất lượng, preset nền tảng (kèm nguồn "
         "thông số) và preset người dùng.", {}, kind="query")
def export_formats(ctx: Ctx):
    from . import export_pro as X
    from .reframe import MODE_LABEL
    return {"aspects": list(X.ASPECTS), "resolutions": {k: {a: X.dims(a, k) for a in X.ASPECTS} for k in X.RESOLUTIONS},
            "fps": list(X.FPS_CHOICES), "quality": X.QUALITY_LABEL, "reframe": MODE_LABEL, "platforms": X.PLATFORMS,
            "platform_specs_checked": X.VERIFIED_ON, "user_presets": X.load_presets(),
            "project": {"size": f"{ctx.p['settings']['width']}x{ctx.p['settings']['height']}",
                        "aspect": X.project_aspect(ctx.p), "fps": ctx.p["settings"].get("fps")}}


@command("export_check", "XUẤT: kiểm tra trước một cấu hình — kích thước, bộ mã hóa có chạy được tổ hợp này không "
         "(mã hóa thử thật), ước tính dung lượng, preflight QC (BLOCKER = không xuất).",
         {"config": O("{platform, aspect, res, fps, quality, encoder, reframe}"), "qc": B("chạy preflight QC (mặc định có)")},
         kind="action")
def export_check(ctx: Ctx, config=None, qc=True):
    from . import export_pro as X
    c = X.normalize(config or {}, ctx.p)
    cap = X.capability(c["w"], c["h"], c["fps"], c["encoder"])
    out = {"config": c, "capability": cap, "estimate_mb": X.estimate_mb(c, P.timeline_duration(ctx.p)),
           "estimate_note": "ƯỚC TÍNH — dung lượng thật phụ thuộc nội dung"}
    if qc:
        from .qc import engine
        rep = engine.preflight(ctx.p, ctx.sess.dir)
        out["preflight"] = {"overall": rep["overall"], "overall_label": rep["overall_label"], "counts": rep["counts"],
                            "can_export": rep["can_export"], "blocking": [f for f in rep["findings"] if f["id"] in rep["blocking"]]}
    return out


@command("export_batch", "XUẤT HÀNG LOẠT: mỗi cấu hình một file MP4 (tuần tự, không chạy mã hóa chồng). Mỗi file được "
         "KIỂM TRA sau xuất (luồng hình/tiếng, độ phân giải, FPS, thời lượng, giải mã đầu/giữa/cuối, phụ đề, khung đen, "
         "mất tiếng). Không ghi đè file có sẵn trừ khi overwrite=true. BLOCKER của preflight QC chặn xuất.",
         {"configs": A("danh sách cấu hình {platform, aspect, res, fps, quality, encoder, reframe, out, overwrite}",
                       {"type": "object"}),
          "ignore_warnings": B("vẫn xuất khi QC chỉ có cảnh báo (mặc định true; BLOCKER luôn chặn)")}, ["configs"],
         kind="action")
def export_batch(ctx: Ctx, configs, ignore_warnings=True):
    from . import export_pro as X
    from .qc import engine
    pre = engine.preflight(ctx.p, ctx.sess.dir)
    if not pre["can_export"]:
        return {"blocked": True, "reason": "QC có lỗi CHẶN XUẤT — xử lý trước khi xuất",
                "blocking": [{"title": f["title"], "evidence": f["evidence"]} for f in pre["findings"] if f["id"] in pre["blocking"]]}
    if not ignore_warnings and pre["overall"] in ("LOI", "CANH_BAO"):
        return {"blocked": True, "reason": "QC có lỗi / cảnh báo và ignore_warnings=false", "counts": pre["counts"]}
    q = X.ExportQueue(ctx.sess)
    added, errors = [], []
    for cfg in configs:
        cfg = dict(cfg)
        out = cfg.pop("out", None)
        try:
            added.append(q.add(cfg, out, proj=ctx.p)["id"])
        except X.ExportError as e:
            errors.append({"config": cfg, "error": str(e)})
    q.start()
    q.wait()
    return {"preflight": {"overall": pre["overall"], "counts": pre["counts"]}, "errors": errors,
            "jobs": [{k: j.get(k) for k in ("id", "status", "out", "seconds", "encoder", "error", "notes")} |
                     {"size": f"{j['cfg']['w']}x{j['cfg']['h']}@{j['cfg']['fps']}", "aspect": j["cfg"]["aspect"],
                      "verify_ok": (j.get("verify") or {}).get("ok"),
                      "verify_failed": [c["name"] for c in (j.get("verify") or {}).get("checks", []) if not c["ok"]]}
                     for j in q.items]}


@command("export_verify", "XUẤT: kiểm tra độc lập một file MP4 đã xuất so với dự án (theo cấu hình đã dùng).",
         {"video": S("file mp4"), "config": O("cấu hình đã dùng để xuất (mặc định = khung dự án)")}, ["video"],
         kind="action")
def export_verify(ctx: Ctx, video, config=None):
    from . import export_pro as X
    v = Path(video) if Path(video).is_absolute() else ctx.sess.dir / video
    if config:
        c = X.normalize(config, ctx.p)
        q, _ = X.derive(ctx.p, c)
    else:
        W, H = int(ctx.p["settings"]["width"]), int(ctx.p["settings"]["height"])
        c = {"w": W, "h": H, "fps": int(ctx.p["settings"]["fps"]), "aspect": X.project_aspect(ctx.p)}
        q = ctx.p
    r = X.verify(v, q, c)
    return {"ok": r["ok"], "checks": r["checks"], "probe": r.get("probe"), "captions": r.get("captions"),
            "qc": None if not r.get("qc") else {"overall": r["qc"]["overall"], "counts": r["qc"]["counts"]}}


@command("export_jobs", "XUẤT: nhật ký job xuất của dự án (trạng thái, tiến độ, file, lỗi) + job bị gián đoạn.",
         {}, kind="query")
def export_jobs(ctx: Ctx):
    from . import export_pro as X
    js = X.jobs(ctx.sess.dir)
    return {"jobs": [{k: j.get(k) for k in ("id", "status", "out", "progress", "created", "started", "ended", "seconds",
                                           "encoder", "error")} for j in js[-50:]],
            "interrupted": [j["id"] for j in X.interrupted(ctx.sess.dir)]}


@command("export_preset", "XUẤT: preset người dùng — action = save | duplicate | delete | list.",
         {"action": S("save | duplicate | delete | list"), "name": S("tên preset"), "new_name": S("tên mới (duplicate)"),
          "config": O("cấu hình (save)")}, ["action"], kind="action")
def export_preset(ctx: Ctx, action, name=None, new_name=None, config=None):
    from . import export_pro as X
    if action == "list":
        return {"presets": X.load_presets(), "platforms": list(X.PLATFORMS)}
    if action == "save":
        return {"saved": X.save_preset(name, config or {})}
    if action == "duplicate":
        return {"saved": X.duplicate_preset(name, new_name)}
    if action == "delete":
        X.delete_preset(name)
        return {"deleted": name}
    raise ValueError("action = save | duplicate | delete | list")


# =================================================================== SMART REFRAME
@command("reframe_compute", "SMART REFRAME: tính khung cho tỷ lệ mới (khuôn mặt YuNet; chủ thể rộng -> nền mờ; không "
         "thấy -> căn giữa, có thông báo) và LƯU vào dự án (meta.reframe). Chỉnh tay (manual) được giữ nguyên.",
         {"aspect": S("9:16 | 16:9 | 1:1 | 4:5"), "res": S("720p|1080p|2k|4k"), "mode": S("smart | center | blur | keep")},
         ["aspect"])
def reframe_compute(ctx: Ctx, aspect, res="1080p", mode="smart"):
    from . import export_pro as X
    from . import reframe as RF
    W, H = X.dims(aspect, res)
    r = RF.compute(ctx.p, aspect, W, H, mode)
    ctx.p.setdefault("meta", {}).setdefault("reframe", {})[aspect] = r
    ctx.label = f"Smart Reframe {aspect} ({RF.MODE_LABEL[mode]})"
    return {"aspect": aspect, "clips": r["clips"]}


@command("reframe_set", "SMART REFRAME: chỉnh tay khung một clip ở một tỷ lệ (focus_x/focus_y 0–1, fit cover|blur|contain).",
         {"aspect": S("tỷ lệ"), "clip": S("clip"), "focus_x": N("0–1"), "focus_y": N("0–1"), "fit": S("cover|blur|contain")},
         ["aspect", "clip"])
def reframe_set(ctx: Ctx, aspect, clip, focus_x=None, focus_y=None, fit=None):
    from . import export_pro as X
    P.find_clip(ctx.p, clip)
    if aspect not in X.ASPECTS:
        raise ValueError(f"Tỷ lệ lạ: {aspect}")
    rf = ctx.p.setdefault("meta", {}).setdefault("reframe", {}).setdefault(
        aspect, {"aspect": aspect, "mode": "smart", "clips": {}})
    cur = dict(rf["clips"].get(clip) or {"fit": "cover", "focus_x": 0.5, "focus_y": 0.5})
    for k, v in (("focus_x", focus_x), ("focus_y", focus_y)):
        if v is not None:
            if not 0 <= float(v) <= 1:
                raise ValueError(f"{k} phải trong 0–1")
            cur[k] = float(v)
    if fit is not None:
        if fit not in ("cover", "blur", "contain"):
            raise ValueError("fit = cover | blur | contain")
        cur["fit"] = fit
    cur.update(method="chỉnh tay", note="người dùng chỉnh", manual=True)
    rf["clips"][clip] = cur
    ctx.label = f"Chỉnh khung {clip} ({aspect})"
    return {"aspect": aspect, "clip": clip, "params": cur}


@command("reframe_preview", "SMART REFRAME: ảnh xem trước khung tại thời điểm t cho một tỷ lệ (PNG).",
         {"aspect": S("tỷ lệ"), "t": N("giây"), "out": S("file png"), "mode": S("smart|center|blur|keep")}, ["aspect"],
         kind="action")
def reframe_preview(ctx: Ctx, aspect, t=None, out=None, mode="smart"):
    from . import export_pro as X
    from .preview import render_still
    c = X.normalize({"aspect": aspect, "res": "720p", "reframe": mode}, ctx.p)
    q, notes = X.derive(ctx.p, c)
    tt = float(t) if t is not None else P.timeline_duration(q) * 0.3
    f = Path(out) if out else ctx.sess.dir / "exports" / "reframe_preview" / f"{aspect.replace(':', 'x')}_{tt:.1f}s.png"
    r = render_still(q, tt, f, scale=1.0)
    return {"png": r["path"], "t": tt, "size": [c["w"], c["h"]], "notes": notes}


# =================================================================== PHIÊN BẢN
@command("version_save", "PHIÊN BẢN: lưu bản dựng hiện tại thành phiên bản mới (Bản dựng V1, V2… — khác track V1). "
         "Kèm ảnh xem trước, cấu hình + EDL Quick Edit, danh sách asset, trạng thái QC.",
         {"note": S("ghi chú thay đổi"), "kind": S("manual | auto | build"), "thumb": B("tạo ảnh xem trước (mặc định có)")},
         kind="action")
def version_save(ctx: Ctx, note="", kind="manual", thumb=True):
    from . import versions as V
    v = V.save(ctx.sess, note, kind, thumb=bool(thumb))
    return {k: v[k] for k in ("id", "time", "note", "kind_label", "thumb", "qc", "summary", "secrets_redacted")}


@command("version_list", "PHIÊN BẢN: lịch sử phiên bản bản dựng.", {}, kind="query")
def version_list(ctx: Ctx):
    from . import versions as V
    vs = V.index(ctx.sess.dir)["versions"]
    return {"versions": [{k: v.get(k) for k in ("id", "time", "note", "kind_label", "thumb", "qc", "summary", "qe")}
                         | {"missing_assets": sum(1 for a in v.get("assets", []) if not a["exists"])} for v in vs]}


@command("version_compare", "PHIÊN BẢN: so sánh hai phiên bản (hoặc một phiên bản với hiện tại).",
         {"a": S("phiên bản (V1…)"), "b": S("phiên bản khác; bỏ trống = hiện tại")}, ["a"], kind="query")
def version_compare(ctx: Ctx, a, b=None):
    from . import versions as V
    return V.compare(ctx.sess.dir, a, b, current=ctx.p)


@command("version_restore", "PHIÊN BẢN: khôi phục phiên bản — tự lưu phiên bản 'trước khi khôi phục' rồi áp thành MỘT "
         "bước Undo (không xóa lịch sử). restore_qe=true: khôi phục cả Quick Edit (storyboard / EDL / lời thoại).",
         {"version": S("V1…"), "restore_qe": B("khôi phục cả dữ liệu Quick Edit")}, ["version"], kind="action")
def version_restore(ctx: Ctx, version, restore_qe=False):
    from . import versions as V
    return V.restore(ctx.sess, version, restore_qe=bool(restore_qe), actor=ctx.actor)


@command("version_apply", "(nội bộ PHIÊN BẢN) áp nội dung một phiên bản lên dự án — một mục History.",
         {"version": S("V1…")}, ["version"])
def version_apply(ctx: Ctx, version):
    from . import versions as V
    target = V.load_project(ctx.sess.dir, version)
    rev = ctx.p.get("revision")
    ctx.p.clear()
    ctx.p.update(P.deep(target))
    ctx.p["revision"] = rev
    ctx.label = f"Khôi phục phiên bản {version}"
    return {"version": version}


# =================================================================== KHÔI PHỤC / DỮ LIỆU
@command("recovery_scan", "KHÔI PHỤC: phát hiện việc chưa xong (job xuất, tác vụ Quick Edit, yêu cầu trả phí dở), việc "
         "đã xong, file tạm còn lại. Chỉ đọc.", {}, kind="query")
def recovery_scan(ctx: Ctx):
    from . import recovery as R
    return R.scan(ctx.sess.dir)


@command("recovery_resolve", "KHÔI PHỤC: continue (xếp lại job xuất bị gián đoạn — làm trên máy, miễn phí; KHÔNG tự gọi "
         "lại API trả phí) | open_saved (dùng bản đã lưu, không chạy lại) | cancel.",
         {"choice": S("continue | open_saved | cancel"), "wait": B("chờ job xuất lại xong (CLI)")}, ["choice"],
         kind="action")
def recovery_resolve(ctx: Ctx, choice, wait=False):
    from . import recovery as R
    r = R.resolve(ctx.sess, choice)
    q = r.pop("_queue", None)
    if q is not None and wait:
        q.wait()
        r["jobs"] = [{k: j.get(k) for k in ("id", "status", "out", "error")} for j in q.items]
    return r


@command("media_relink_search", "RELINK: tìm file nguồn bị di chuyển (cùng tên + thời lượng khớp) trong thư mục chỉ ra, "
         "thư mục dự án và thư mục chứa media khác.", {"media": S("mã media (bỏ trống = mọi media thiếu)"),
                                                     "dirs": A("thư mục tìm")}, kind="query")
def media_relink_search(ctx: Ctx, media=None, dirs=None):
    from . import relink as RL
    ds = RL.search_dirs(ctx.p, ctx.sess.dir, dirs)
    out = {}
    for mid, m in ctx.p["media"].items():
        if (media and mid != media) or (not media and not RL.media_missing(m)):
            continue
        out[mid] = {"old": m.get("path"), "candidates": RL.find_candidates(m, ds)}
    return {"media": out, "searched": [str(d) for d, _ in ds]}


@command("media_relink", "RELINK: trỏ media sang file mới (kiểm cùng loại + thời lượng khớp ±0,1s; force=true bỏ kiểm "
         "thời lượng). Không sao chép, không xóa file.",
         {"media": S("mã media"), "path": S("đường dẫn mới"), "force": B("bỏ kiểm khớp thời lượng")}, ["media", "path"])
def media_relink(ctx: Ctx, media, path, force=False):
    from . import relink as RL
    m = ctx.media(media)
    f = Path(path)
    if not f.exists():
        raise FileNotFoundError(f"Không thấy file: {f}")
    ok, why = RL._matches(m, f)
    if not ok and not force:
        raise RuntimeError(f"File không khớp media {media}: {why} (dùng force=true nếu chắc chắn)")
    old = m.get("path")
    m["path"] = str(f)
    ctx.label = f"Relink {media}"
    return {"media": media, "old": old, "new": str(f), "check": why}


@command("data_inventory", "DỮ LIỆU: dung lượng theo loại (phiên bản, history, QC, bản xuất, giọng, bản nháp, bộ đệm "
         "xem trước) + nguồn liên kết (còn / thiếu).", {}, kind="query")
def data_inventory(ctx: Ctx):
    from . import datamgr as DM
    return DM.inventory(ctx.sess.dir, ctx.p)


@command("cache_clean", "DỮ LIỆU: dọn bộ đệm CÓ XEM TRƯỚC — preview=true (mặc định) chỉ liệt kê; xóa đúng các đường "
         "dẫn trong 'paths' (chỉ trong bản nháp cũ / bộ đệm xem trước; KHÔNG xóa file gốc, _acceptance, model, "
         "phiên bản, history, bản xuất).", {"preview": B("chỉ xem trước"), "paths": A("file sẽ xóa (từ danh sách xem trước)")},
         kind="action")
def cache_clean(ctx: Ctx, preview=True, paths=None):
    from . import datamgr as DM
    qe = None
    if (ctx.sess.dir / "quickedit" / "qe.json").exists():
        from .quickedit import store
        qe = store.load(ctx.sess.dir)
    cands = DM.cache_candidates(ctx.sess.dir, qe)
    if preview or not paths:
        return {"preview": True, "candidates": cands, "total_bytes": sum(c["bytes"] for c in cands)}
    return DM.clean_cache(ctx.sess.dir, paths)


# =================================================================== DỰNG LẠI TỪNG PHẦN
def _media_for(ctx, path=None, media=None) -> str:
    from . import media as M
    if media:
        ctx.media(media)
        return media
    if not path:
        raise ValueError("Cần media hoặc path")
    info = M.probe(path)
    ex = next((k for k, v in ctx.p["media"].items() if v["path"] == info["path"]), None)
    if ex:
        return ex
    mid = P.next_id(ctx.p, "m")
    ctx.p["media"][mid] = info
    return mid


@command("part_replace_scene", "DỰNG LẠI 1 CẢNH: thay hình của một clip bằng đoạn khác (giữ vị trí, thời lượng, "
         "chuyển cảnh, chuyển động, màu, âm lượng). Các clip khác giữ nguyên.",
         {"clip": S("clip"), "path": S("file mới"), "media": S("hoặc mã media có sẵn"), "src_in": N("điểm vào (giây)")},
         ["clip"])
def part_replace_scene(ctx: Ctx, clip, path=None, media=None, src_in=0.0):
    tr, c = P.find_clip(ctx.p, clip)
    if tr["kind"] != "video":
        raise RuntimeError("Chỉ thay cảnh trên track hình")
    mid = _media_for(ctx, path, media)
    m = ctx.p["media"][mid]
    if m["kind"] not in ("video", "image"):
        raise RuntimeError("Cảnh phải là video hoặc ảnh")
    dur = P.clip_duration(c)
    a = float(src_in or 0.0)
    b = a + dur * float(c.get("speed", 1.0))
    if m["kind"] == "video" and b > float(m["duration"]) + 0.05:
        raise RuntimeError(f"Đoạn nguồn không đủ dài: cần {dur:.2f}s từ {a:.2f}s, file dài {float(m['duration']):.2f}s")
    old = c["media"]
    c.update(media=mid, src_in=round(a, 4), src_out=round(b, 4), name=m["name"])
    ctx.label = f"Dựng lại cảnh {clip}"
    return {"clip": clip, "old_media": old, "new_media": mid, "range": [_r(c["start"]), _r(P.clip_end(c))]}


@command("part_replace_audio", "DỰNG LẠI 1 ĐOẠN TIẾNG (câu giọng TTS / đoạn nhạc): thay file của một clip tiếng, giữ vị trí "
         "bắt đầu, vai trò, âm lượng, fade. Không đụng clip khác (thay nhạc không làm mất lời).",
         {"clip": S("clip tiếng"), "path": S("file mới"), "media": S("hoặc mã media"), "src_in": N("điểm vào"),
          "keep_duration": B("giữ đúng thời lượng cũ (nhạc); mặc định: nhạc giữ, giọng theo độ dài file mới"),
          "caption_text": S("lời mới của câu (cập nhật phụ đề trong khoảng câu, mốc từ ước lượng)")}, ["clip"])
def part_replace_audio(ctx: Ctx, clip, path=None, media=None, src_in=0.0, keep_duration=None, caption_text=None):
    tr, c = P.find_clip(ctx.p, clip)
    if tr["kind"] != "audio":
        raise RuntimeError("Clip phải nằm trên track tiếng")
    old_a, old_b = float(c["start"]), P.clip_end(c)
    mid = _media_for(ctx, path, media)
    m = ctx.p["media"][mid]
    if m["kind"] != "audio" and not m.get("has_audio"):
        raise RuntimeError("File mới không có tiếng")
    role = c.get("role") or "music"
    keep = (role == "music") if keep_duration is None else bool(keep_duration)
    a = float(src_in or 0.0)
    if keep:
        b = a + P.clip_duration(c) * float(c.get("speed", 1.0))
        b = min(b, float(m["duration"]))
    else:
        b = float(m["duration"])
    c.update(media=mid, src_in=round(a, 4), src_out=round(b, 4), name=c.get("name") or m["name"])
    new_b = P.clip_end(c)
    warn = []
    nxt = [x for x in tr["clips"] if x["id"] != c["id"] and float(x["start"]) >= old_a and float(x["start"]) < new_b - 1e-3
           and (x.get("role") == role)]
    if nxt:
        warn.append(f"Clip mới dài hơn, chồng lên {', '.join(x['id'] for x in nxt)} — xem trước trước khi áp dụng")
    if caption_text is not None and role in ("voice", "main", "speech"):
        from .quickedit.script import estimate_words
        items = ctx.p["captions"]["items"]
        inside = [i for i, it in enumerate(items) if float(it["start"]) >= old_a - 0.05 and float(it["end"]) <= old_b + 0.3]
        for i in reversed(inside):
            items.pop(i)
        it = {"start": round(old_a, 3), "end": round(new_b, 3), "text": caption_text.strip()}
        it["words"] = estimate_words(it["text"], it["start"], it["end"])
        items.append(it)
        items.sort(key=lambda x: float(x["start"]))
        warn.append(f"Phụ đề của câu cập nhật ({len(inside)} dòng cũ → 1 dòng, mốc từ ước lượng)")
    ctx.label = f"Dựng lại đoạn tiếng {clip}"
    return {"clip": clip, "new_media": mid, "range": [_r(old_a), _r(max(old_b, new_b))], "warnings": warn}


@command("part_caption", "DỰNG LẠI 1 DÒNG PHỤ ĐỀ: sửa lời / mốc thời gian một dòng (mốc từ ước lượng lại nếu đổi lời).",
         {"index": I("số thứ tự dòng (0…)"), "text": S("lời mới"), "start": N("giây"), "end": N("giây")}, ["index"])
def part_caption(ctx: Ctx, index, text=None, start=None, end=None):
    items = ctx.p["captions"]["items"]
    if not 0 <= int(index) < len(items):
        raise IndexError(f"Không có dòng phụ đề {index}")
    it = items[int(index)]
    a0, b0 = float(it["start"]), float(it["end"])
    if start is not None:
        it["start"] = float(start)
    if end is not None:
        it["end"] = float(end)
    if float(it["end"]) <= float(it["start"]):
        raise ValueError("Kết thúc phải sau bắt đầu")
    if text is not None or start is not None or end is not None:
        if text is not None:
            it["text"] = text.strip()
        from .quickedit.script import estimate_words
        it["words"] = estimate_words(it["text"], float(it["start"]), float(it["end"]))
    items.sort(key=lambda x: float(x["start"]))
    ctx.label = f"Sửa phụ đề dòng {index}"
    return {"index": index, "range": [_r(min(a0, it["start"])), _r(max(b0, it["end"]))]}


@command("part_transition", "DỰNG LẠI 1 CHUYỂN CẢNH: đổi kiểu / độ dài chuyển cảnh vào một clip (kind rỗng = bỏ).",
         {"clip": S("clip"), "kind": S("kiểu chuyển cảnh (vd. x_fade)"), "duration": N("giây")}, ["clip"])
def part_transition(ctx: Ctx, clip, kind=None, duration=None):
    tr, c = P.find_clip(ctx.p, clip)
    if not kind:
        c.pop("trans_in", None)
    else:
        from .transitions import DEFAULT_XFADE
        d = float(duration if duration is not None else (c.get("trans_in") or {}).get("duration", DEFAULT_XFADE))
        if d <= 0 or d >= P.clip_duration(c):
            raise ValueError(f"Độ dài chuyển cảnh phải trong (0, {P.clip_duration(c):.2f}) giây")
        c["trans_in"] = {"kind": kind, "duration": d}
    ctx.label = f"Chuyển cảnh {clip}"
    return {"clip": clip, "range": [_r(max(0.0, float(c["start"]) - 1)), _r(float(c["start"]) + 1)]}


@command("part_dependencies", "DỰNG LẠI TỪNG PHẦN: thành phần phụ thuộc của phần sẽ dựng lại.",
         {"kind": S("scene | tts | caption | music | transition | range"), "clip": S("clip"), "index": I("dòng phụ đề"),
          "t0": N("giây"), "t1": N("giây")}, ["kind"], kind="query")
def part_dependencies(ctx: Ctx, kind, clip=None, index=None, t0=None, t1=None):
    from . import partial as PT
    return PT.dependencies(ctx.p, kind, clip, index, t0, t1)


@command("part_preview", "DỰNG LẠI TỪNG PHẦN: XEM TRƯỚC khi áp dụng — chạy thử trên bản sao + dựng nháp đúng vùng ảnh "
         "hưởng (không lưu gì).", {"cmd": S("part_replace_scene | part_replace_audio | part_caption | part_transition"),
                                    "args": O("tham số lệnh"), "render": B("dựng video xem trước (mặc định có)"),
                                    "out": S("file mp4 xem trước")}, ["cmd", "args"], kind="action")
def part_preview(ctx: Ctx, cmd, args, render=True, out=None):
    from . import partial as PT
    if cmd not in PT.PART_CMDS:
        raise ValueError(f"Lệnh: {', '.join(PT.PART_CMDS)}")
    return PT.preview(ctx.sess, cmd, args, out=Path(out) if out else None, render=bool(render))


@command("part_apply", "DỰNG LẠI TỪNG PHẦN: áp dụng (tự lưu phiên bản trước, 1 bước Undo, QC lại vùng ảnh hưởng).",
         {"cmd": S("lệnh part_*"), "args": O("tham số")}, ["cmd", "args"], kind="action")
def part_apply(ctx: Ctx, cmd, args):
    from . import partial as PT
    if cmd not in PT.PART_CMDS:
        raise ValueError(f"Lệnh: {', '.join(PT.PART_CMDS)}")
    return PT.apply(ctx.sess, cmd, args, actor=ctx.actor)


@command("part_tts_regen", "DỰNG LẠI 1 CÂU GIỌNG: tạo lại giọng MỘT câu (engine trên máy dùng hàng đợi GPU; engine trả phí "
         "phải được bạn duyệt MỚI) rồi xem trước (apply=false) hoặc áp dụng thay clip đó. Các câu khác giữ nguyên.",
         {"clip": S("clip giọng"), "text": S("lời câu"), "engine": S("engine TTS (vd. voice_v2)"), "voice": S("giọng"),
          "seed": I("seed"), "apply": B("áp dụng luôn (mặc định: chỉ xem trước)")}, ["clip", "text", "engine"],
         kind="action")
def part_tts_regen(ctx: Ctx, clip, text, engine, voice=None, seed=None, apply=False):
    from . import partial as PT
    tr, c = P.find_clip(ctx.p, clip)
    out_dir = ctx.sess.dir / "assets" / "tts" / "dung_lai"
    out_dir.mkdir(parents=True, exist_ok=True)
    t0 = time.time()
    r = PT.synth_line(text, engine, out_dir, voice=voice, seed=seed)
    args = {"clip": clip, "path": str(r["path"]), "keep_duration": False, "caption_text": text}
    res = {"file": str(r["path"]), "seconds": r.get("seconds"), "synth_s": round(time.time() - t0, 1)}
    if apply:
        res["applied"] = PT.apply(ctx.sess, "part_replace_audio", args, actor=ctx.actor)
    else:
        res["preview"] = PT.preview(ctx.sess, "part_replace_audio", args)
        res["apply_args"] = args
    return res
