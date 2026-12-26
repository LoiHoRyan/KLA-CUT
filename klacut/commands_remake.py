"""Lệnh AI REMAKE (Phase 1: nền móng). Mọi lệnh kiểm tra feature flag; khi tắt -> từ chối, không đụng gì.

Dữ liệu remake nằm riêng ở <dự án>/remake/<id>/, KHÔNG sửa project.json — trừ lệnh đưa kết quả đã duyệt vào
timeline (remake_apply), đi qua Session.execute nên Undo/Redo được như mọi thao tác khác.
"""
from __future__ import annotations

from pathlib import Path

from . import project as P
from .commands import A, B, N, O, S, Ctx, _add_clip, command
from .remake import require_enabled
from .remake import assets as RA
from .remake import consent as RC
from .remake import providers as PV
from .remake.jobs import STATE_LABELS, JobManager
from .remake.store import CHAR_SLOTS, MODES, PRODUCT_VIEWS, RemakeProject


def _rp(ctx: Ctx, rid: str) -> RemakeProject:
    require_enabled()
    return RemakeProject.open(ctx.sess.dir, rid)


def _summary(rp: RemakeProject) -> dict:
    d = rp.load()
    comp = RA.completeness(d)
    cons = [{"id": c["id"], "kind": c["kind"], "subject": c["subject"], "status": RC.status(c),
             "evidence": len(c.get("evidence", []))} for c in RC.load(rp)]
    return {"id": d["id"], "name": d["name"], "modes": d["modes"], "subject": d.get("subject"),
            "source": (d.get("source") or {}).get("check", {}).get("info"),
            "characters": [{"id": c["id"], "slot": c["slot"], "ok": c["check"]["ok"]} for c in d["characters"]],
            "products": [{"id": c["id"], "slot": c["slot"], "ok": c["check"]["ok"]} for c in d["products"]],
            "dialogue": d["dialogue"], "scenes": len(d.get("scenes", [])),
            "versions": [{"id": v["id"], "status": v["status"], "is_mock": v["is_mock"], "provider": v["provider"]}
                         for v in d.get("versions", [])],
            "completeness": comp, "consent": cons, "history": rp.history()}


@command("remake_new", "AI Remake: tạo remake mới trong dự án đang mở.", {"name": S("tên")}, [], "action")
def remake_new(ctx: Ctx, name="Remake"):
    require_enabled()
    rp = RemakeProject.create(ctx.sess.dir, name)
    return {"id": rp.load()["id"], "dir": str(rp.dir)}


@command("remake_list", "AI Remake: liệt kê các remake của dự án.", {}, [], "query")
def remake_list(ctx: Ctx):
    require_enabled()
    return {"remakes": RemakeProject.list(ctx.sess.dir)}


@command("remake_show", "AI Remake: xem tình trạng 1 remake (tài nguyên, thiếu gì, đồng ý, phiên bản).",
         {"rid": S("mã remake")}, ["rid"], "query")
def remake_show(ctx: Ctx, rid):
    return _summary(_rp(ctx, rid))


@command("remake_source", "AI Remake: đặt VIDEO NGUỒN (đường dẫn file hoặc mã media trong dự án). Tạo bản sao, file gốc giữ nguyên.",
         {"rid": S("mã remake"), "path": S("đường dẫn video"), "media": S("hoặc mã media (m1…)")}, ["rid"], "action")
def remake_source(ctx: Ctx, rid, path=None, media=None):
    rp = _rp(ctx, rid)
    if media:
        path = ctx.p["media"][media]["path"]
    if not path:
        raise KeyError("Cần 'path' hoặc 'media'")
    chk = RA.check_video(path)
    if not chk["ok"]:
        return {"ok": False, "check": chk}
    dst, digest = rp.import_file(path, "source")
    src = {"path": str(dst), "orig_path": str(Path(path).resolve()), "sha256": digest, "check": chk}
    rp.edit(lambda d: d.update(source=src, scenes=[]), "Đặt video nguồn")
    return {"ok": True, "check": chk}


@command("remake_add_image", "AI Remake: thêm ảnh NHÂN VẬT (slot front/side45/side90/full/extra) hoặc SẢN PHẨM "
         "(front/back/left/right/detail). Ảnh được kiểm tra chất lượng và sao chép vào remake.",
         {"rid": S("mã remake"), "group": {"type": "string", "enum": ["character", "product"]},
          "slot": S("vị trí ảnh"), "path": S("đường dẫn ảnh")}, ["rid", "group", "slot", "path"], "action")
def remake_add_image(ctx: Ctx, rid, group, slot, path):
    rp = _rp(ctx, rid)
    slots = CHAR_SLOTS if group == "character" else PRODUCT_VIEWS
    if slot not in slots:
        raise KeyError(f"Slot không hợp lệ: {slot}. Có: {list(slots)}")
    chk = RA.check_image(path, group, slot)
    if not chk["ok"]:
        return {"ok": False, "check": chk}
    key = "characters" if group == "character" else "products"
    dst, digest = rp.import_file(path, key)
    dup = [c["label"] for c in rp.load()[key] if c.get("sha256") == digest and c["slot"] != slot]
    if dup:
        chk["issues"].append({"level": "warn", "msg": f"Ảnh này trùng với ảnh ở: {', '.join(dup)} — mỗi góc nên là ảnh riêng"})
    item = {"id": f"{slot}_{digest[:8]}", "sha256": digest, "slot": slot, "label": slots[slot], "path": str(dst), "orig_name": Path(path).name,
            "check": chk}

    def fn(d):
        lst = [c for c in d[key] if not (c["slot"] == slot and slot != "extra") and c["id"] != item["id"]]
        lst.append(item)
        d[key] = lst
    rp.edit(fn, f"Ảnh {'nhân vật' if group == 'character' else 'sản phẩm'}: {slots[slot]}")
    return {"ok": True, "id": item["id"], "check": chk}


@command("remake_remove_image", "AI Remake: bỏ 1 ảnh khỏi remake.", {"rid": S("mã"), "image": S("id ảnh")},
         ["rid", "image"], "action")
def remake_remove_image(ctx: Ctx, rid, image):
    rp = _rp(ctx, rid)

    def fn(d):
        n = len(d["characters"]) + len(d["products"])
        d["characters"] = [c for c in d["characters"] if c["id"] != image]
        d["products"] = [c for c in d["products"] if c["id"] != image]
        if len(d["characters"]) + len(d["products"]) == n:
            raise KeyError(f"Không có ảnh {image}")
    rp.edit(fn, "Bỏ ảnh")
    return {"ok": True}


@command("remake_set", "AI Remake: đặt chế độ (character keep/face/full, product keep/replace, dialogue keep/voiceover/dub), "
         "tên người trong ảnh (subject), kịch bản / giọng / tốc độ / lip-sync, nhãn AI.",
         {"rid": S("mã"), "name": S("tên remake"), "character": S("keep|face|full"), "product": S("keep|replace"),
          "dialogue": S("keep|voiceover|dub"), "subject": S("tên người trong ảnh nhân vật"),
          "script": S("kịch bản mới"), "voice": S("giọng"), "speed": N("tốc độ 0.7-1.3"), "lipsync": B("bật lip-sync"),
          "keep_background": B("giữ âm thanh nền"), "ai_label": B("gắn nhãn nội dung AI khi xuất")}, ["rid"], "action")
def remake_set(ctx: Ctx, rid, name=None, character=None, product=None, dialogue=None, subject=None, script=None,
               voice=None, speed=None, lipsync=None, keep_background=None, ai_label=None):
    rp = _rp(ctx, rid)

    def fn(d):
        for k, v in (("character", character), ("product", product), ("dialogue", dialogue)):
            if v is not None:
                if v not in MODES[k]:
                    raise ValueError(f"{k} phải là một trong {MODES[k]}")
                d["modes"][k] = v
        if name is not None:
            d["name"] = name
        if subject is not None:
            d["subject"] = subject.strip()
        if ai_label is not None:
            d["ai_label"] = bool(ai_label)
        dl = d["dialogue"]
        for k, v in (("script", script), ("voice", voice), ("lipsync", lipsync), ("keep_background", keep_background)):
            if v is not None:
                dl[k] = v
        if speed is not None:
            dl["speed"] = max(0.7, min(1.3, float(speed)))
    rp.edit(fn, "Sửa cấu hình remake")
    return _summary(rp)


@command("remake_consent_add", "AI Remake: GHI NHẬN đồng ý (face / voice / source_video / cloud_upload). Bắt buộc attest=true, "
         "tên người xác nhận, phạm vi. Tải ảnh lên KHÔNG được coi là đồng ý.",
         {"rid": S("mã"), "kind": {"type": "string", "enum": list(RC.KINDS)}, "subject": S("người được dùng mặt/giọng"),
          "scope": S("phạm vi sử dụng"), "granted_by": S("người xác nhận"), "attest": B("xác nhận đúng sự thật"),
          "evidence": A("file bằng chứng (ảnh giấy đồng ý, hợp đồng…)"), "expires": S("hết hạn YYYY-MM-DD"),
          "commercial": B("được dùng thương mại")}, ["rid", "kind", "scope", "granted_by", "attest"], "action")
def remake_consent_add(ctx: Ctx, rid, kind, scope, granted_by, attest, subject="", evidence=None, expires=None,
                       commercial=True):
    rp = _rp(ctx, rid)
    rec = RC.add(rp, kind, subject, scope, granted_by, bool(attest), evidence, expires, commercial)
    jm = JobManager(rp)
    for j in jm.list():
        if j["state"] == "awaiting_consent":
            jm.validate(j["id"])
    return {"id": rec["id"], "status": RC.status(rec), "evidence": len(rec["evidence"])}


@command("remake_consent_revoke", "AI Remake: THU HỒI 1 bản ghi đồng ý (chặn job mới dùng quyền đó).",
         {"rid": S("mã"), "consent": S("id đồng ý"), "reason": S("lý do")}, ["rid", "consent"], "action")
def remake_consent_revoke(ctx: Ctx, rid, consent, reason=""):
    rec = RC.revoke(_rp(ctx, rid), consent, reason)
    return {"id": rec["id"], "status": RC.status(rec)}


@command("remake_consent_list", "AI Remake: các bản ghi đồng ý và trạng thái.", {"rid": S("mã")}, ["rid"], "query")
def remake_consent_list(ctx: Ctx, rid):
    return {"consent": [{**r, "status": RC.status(r)} for r in RC.load(_rp(ctx, rid))]}


@command("remake_purge_sensitive", "AI Remake: XÓA ảnh nhân vật + file bằng chứng đã sao chép vào remake (file gốc không bị đụng).",
         {"rid": S("mã"), "confirm": B("phải là true")}, ["rid", "confirm"], "action")
def remake_purge_sensitive(ctx: Ctx, rid, confirm):
    if not confirm:
        raise RuntimeError("Cần confirm=true")
    return RC.purge_sensitive(_rp(ctx, rid))


@command("remake_providers", "AI Remake: danh sách provider (local/cloud, MOCK hay AI thật, cần GPU/VRAM, có phí, dùng được không).",
         {}, [], "query")
def remake_providers(ctx: Ctx):
    require_enabled()
    return {"providers": PV.listing()}


@command("remake_job_submit", "AI Remake: tạo job (analyze_basic / analyze_full [AI trên máy, Phase 2; params.scene_id để "
         "phân tích lại 1 cảnh] / preview_copy / mock_remake; các loại thay người/sản phẩm mở ở Phase sau). "
         "Job được kiểm tra tài nguyên, đồng ý, ổ đĩa, GPU trước khi chạy. run=true để chạy ngay (nền).",
         {"rid": S("mã"), "kind": S("loại job"), "provider": S("id provider"), "params": O("tham số"),
          "run": B("chạy ngay"), "cloud_approved": B("duyệt gửi cloud cho riêng job này")},
         ["rid", "kind", "provider"], "action")
def remake_job_submit(ctx: Ctx, rid, kind, provider, params=None, run=False, cloud_approved=False):
    rp = _rp(ctx, rid)
    jm = JobManager(rp)
    j = jm.submit(kind, provider, params or {}, cloud_approved=bool(cloud_approved))
    if run and j["state"] == "ready":
        j = jm.start(j["id"], background=True)
    return _job(j)


def _job(j: dict) -> dict:
    return {"id": j["id"], "kind": j["kind"], "provider": j["provider"], "mock": j["provider_is_mock"],
            "state": j["state"], "state_label": STATE_LABELS[j["state"]], "progress": j["progress"],
            "message": j.get("message"), "error": j.get("error"), "version": j.get("version")}


@command("remake_job_list", "AI Remake: danh sách job + tiến độ.", {"rid": S("mã")}, ["rid"], "query")
def remake_job_list(ctx: Ctx, rid):
    return {"jobs": [_job(j) for j in JobManager(_rp(ctx, rid)).list()]}


@command("remake_job_control", "AI Remake: điều khiển job: start | cancel | retry | approve_cloud | recover.",
         {"rid": S("mã"), "job": S("id job (recover: bỏ trống)"),
          "action": {"type": "string", "enum": ["start", "cancel", "retry", "approve_cloud", "recover"]}},
         ["rid", "action"], "action")
def remake_job_control(ctx: Ctx, rid, action, job=None):
    jm = JobManager(_rp(ctx, rid))
    if action == "recover":
        return {"recovered": jm.recover()}
    if not job:
        raise KeyError("Cần 'job'")
    fn = {"start": lambda: jm.start(job, background=True), "cancel": lambda: jm.cancel(job),
          "retry": lambda: jm.retry(job), "approve_cloud": lambda: jm.approve_cloud(job)}[action]
    return _job(fn())


@command("remake_version_review", "AI Remake: duyệt (approve) hoặc từ chối (reject) 1 phiên bản xem trước.",
         {"rid": S("mã"), "version": S("id phiên bản"), "decision": {"type": "string", "enum": ["approve", "reject"]}},
         ["rid", "version", "decision"], "action")
def remake_version_review(ctx: Ctx, rid, version, decision):
    rp = _rp(ctx, rid)
    jm = JobManager(rp)
    d = rp.load()
    v = next((x for x in d["versions"] if x["id"] == version), None)
    if not v:
        raise KeyError(f"Không có phiên bản {version}")
    if decision == "approve" and v["is_mock"]:
        raise RuntimeError("Không duyệt được kết quả MOCK (giả lập, không phải AI).")
    new = "approved" if decision == "approve" else "rejected"

    def fn(dd):
        for x in dd["versions"]:
            if x["id"] == version:
                x["status"] = new
    rp.edit(fn, f"{'Duyệt' if new == 'approved' else 'Từ chối'} phiên bản {version}")
    j = next((x for x in jm.list() if x.get("version") == version), None)
    if j:
        if new == "approved" and j["state"] == "preview_ready":
            jm.transition(j["id"], "approved", "Người dùng duyệt")
        elif new == "rejected" and j["state"] in ("preview_ready", "approved"):
            if j["state"] == "approved":
                jm.transition(j["id"], "preview_ready", "Bỏ duyệt")
            jm.transition(j["id"], "cancelled", "Người dùng từ chối kết quả")
    return {"version": version, "status": new}


@command("remake_undo", "AI Remake: hoàn tác thay đổi cấu hình remake gần nhất.", {"rid": S("mã")}, ["rid"], "action")
def remake_undo(ctx: Ctx, rid):
    return {"undone": _rp(ctx, rid).undo()}


@command("remake_redo", "AI Remake: làm lại thay đổi vừa hoàn tác.", {"rid": S("mã")}, ["rid"], "action")
def remake_redo(ctx: Ctx, rid):
    return {"redone": _rp(ctx, rid).redo()}


@command("remake_apply_timeline", "(nội bộ) Đưa video phiên bản remake đã duyệt lên track video mới của timeline.",
         {"path": S("video"), "label": S("tên")}, ["path"])
def remake_apply_timeline(ctx: Ctx, path, label="AI Remake"):
    require_enabled()
    from .commands_vlog import _import_path
    mid = _import_path(ctx, path)
    ctx.p["media"][mid]["name"] = label
    n = sum(1 for t in ctx.p["tracks"] if t["kind"] == "video") + 1
    tid = f"V{n}"
    while any(t["id"] == tid for t in ctx.p["tracks"]):
        n += 1
        tid = f"V{n}"
    vids = [i for i, t in enumerate(ctx.p["tracks"]) if t["kind"] == "video"]
    ctx.p["tracks"].insert(vids[-1] + 1, {"id": tid, "kind": "video", "name": label, "clips": []})
    c = _add_clip(ctx, mid, track=tid, start=0.0, name=label)
    ctx.label = f"Đưa {label} vào timeline ({tid})"
    return {"media": mid, "track": tid, "clip": c["id"]}


@command("remake_apply", "AI Remake: ĐƯA phiên bản ĐÃ DUYỆT vào timeline (track video mới phía trên, video gốc giữ nguyên). "
         "Undo được bằng Hoàn tác của dự án. Không áp dụng kết quả MOCK.",
         {"rid": S("mã"), "version": S("id phiên bản")}, ["rid", "version"], "action")
def remake_apply(ctx: Ctx, rid, version):
    rp = _rp(ctx, rid)
    d = rp.load()
    v = next((x for x in d["versions"] if x["id"] == version), None)
    if not v:
        raise KeyError(f"Không có phiên bản {version}")
    if v["is_mock"]:
        raise RuntimeError("Không đưa kết quả MOCK (giả lập) vào timeline.")
    if v["status"] != "approved":
        raise RuntimeError("Chỉ đưa vào timeline phiên bản đã DUYỆT.")
    if v.get("kind") == "dub_mix":
        raise RuntimeError("Bản lồng tiếng chưa đưa vào timeline được (cần tắt tiếng track gốc — thuộc Phase 7). "
                           f"Xem/xuất file: {v.get('path')}")
    if v.get("kind") in ("analyze_basic", "analyze_full", "dub_tts") or not v.get("path"):
        raise RuntimeError("Phiên bản này là kết quả PHÂN TÍCH (không có video) — không đưa vào timeline được.")
    if not Path(v["path"]).exists():
        raise FileNotFoundError("File video của phiên bản không còn")
    r = ctx.sess.execute("remake_apply_timeline", {"path": v["path"], "label": f"Remake {d['name']} · {version[-4:]}"},
                         actor=ctx.actor)

    def fn(dd):
        for x in dd["versions"]:
            if x["id"] == version:
                x["status"] = "applied"
        dd.setdefault("applied", []).append({"version": version, "media": r["media"], "track": r["track"],
                                             "clip": r["clip"], "revision": r.get("revision")})
    rp.edit(fn, f"Đưa phiên bản {version} vào timeline")
    jm = JobManager(rp)
    j = next((x for x in jm.list() if x.get("version") == version), None)
    if j and j["state"] == "approved":
        jm.transition(j["id"], "applied", "Đã đưa vào timeline")
    return r


# ================================================================ Phase 2: phân tích AI trên máy
@command("remake_product_roi", "AI Remake: KHOANH VÙNG sản phẩm thủ công trên khung hình (vì AI chỉ biết vật thể chung, "
         "không nhận SKU). action=add (t giây, box=[x1,y1,x2,y2] tỉ lệ 0..1 theo khung hiển thị, label) | remove (id) | list. "
         "Sau khi thêm/bỏ, chạy lại analyze_full để bám vị trí.",
         {"rid": S("mã"), "action": {"type": "string", "enum": ["add", "remove", "list"]}, "t": N("thời điểm (giây)"),
          "box": A("[x1,y1,x2,y2] tỉ lệ 0..1", {"type": "number"}), "label": S("tên sản phẩm"), "id": S("id vùng (remove)")},
         ["rid", "action"], "action")
def remake_product_roi(ctx: Ctx, rid, action, t=None, box=None, label="", id=None):
    import time as _t
    rp = _rp(ctx, rid)
    if action == "list":
        return {"rois": rp.load().get("product_rois", [])}
    if action == "remove":
        if not id:
            raise KeyError("Cần 'id'")
        def rm(d):
            before = len(d.get("product_rois", []))
            d["product_rois"] = [r for r in d.get("product_rois", []) if r["id"] != id]
            if len(d["product_rois"]) == before:
                raise KeyError(f"Không có vùng {id}")
        rp.edit(rm, f"Bỏ vùng sản phẩm {id}")
        return {"removed": id, "rois": rp.load().get("product_rois", [])}
    if t is None or not box or len(box) != 4:
        raise ValueError("Cần t (giây) và box=[x1,y1,x2,y2] (0..1)")
    b = [min(1.0, max(0.0, float(v))) for v in box]
    if b[2] - b[0] < 0.01 or b[3] - b[1] < 0.01:
        raise ValueError("Vùng chọn quá nhỏ hoặc sai thứ tự (x1<x2, y1<y2)")
    d0 = rp.load()
    dur = float(((d0.get("source") or {}).get("check") or {}).get("info", {}).get("duration") or 0)
    if not d0.get("source"):
        raise RuntimeError("Chưa có video nguồn")
    if dur and not 0 <= float(t) <= dur:
        raise ValueError(f"t phải trong 0..{dur:.2f}s")
    rid_new = "roi" + _t.strftime("%H%M%S") + format(len(d0.get("product_rois", [])) + 1, "02d")
    roi = {"id": rid_new, "t": round(float(t), 3), "box_norm": [round(v, 4) for v in b],
           "label": (label or "sản phẩm (khoanh tay)").strip()[:80], "created": _t.strftime("%Y-%m-%dT%H:%M:%S")}
    rp.edit(lambda d: d.setdefault("product_rois", []).append(roi), f"Khoanh vùng sản phẩm {roi['label']}")
    return {"added": roi, "rois": rp.load().get("product_rois", [])}


@command("remake_analysis", "AI Remake: đọc kết quả phân tích AI gần nhất (tóm tắt cảnh; scene=id để lấy kế hoạch chi tiết "
         "1 cảnh: thời gian, ảnh khóa, lời nói, vị trí người/sản phẩm, chuyển động, cảnh báo che khuất, độ khó, phương pháp).",
         {"rid": S("mã"), "scene": S("id cảnh, ví dụ s01")}, ["rid"], "query")
def remake_analysis(ctx: Ctx, rid, scene=None):
    import json as _json
    d = _rp(ctx, rid).load()
    a = d.get("analysis")
    if not a:
        return {"analysis": None, "message": "Chưa phân tích. Chạy remake_job_submit kind=analyze_full provider=local_vision."}
    out = {"analysis": a, "scenes": d.get("scenes", [])}
    if scene:
        plan = _json.loads((Path(a["dir"]) / "remake_plan.json").read_text(encoding="utf-8"))
        sc = next((x for x in plan["scenes"] if x["id"] == scene), None)
        if sc is None:
            raise KeyError(f"Không có cảnh {scene}")
        out["scene"] = {**sc, "keyframes": [{**k, "path": str(Path(a["dir"]) / k["path"])} for k in sc["keyframes"]]}
        out["frame_size"] = plan["frame_size"]
    return out


@command("remake_model", "AI Remake: tình trạng / tải mô hình nhỏ đã duyệt cho Phase 2 (YOLOX-s ~35 MB, kiểm SHA-256). "
         "action=status | fetch. KHÔNG tải mô hình nhiều GB.",
         {"action": {"type": "string", "enum": ["status", "fetch"]}}, ["action"], "action")
def remake_model(ctx: Ctx, action):
    require_enabled()
    from .remake.analysis import models as M
    st = M.fetch() if action == "fetch" else M.verify()
    return {**st, "model": {k: M.YOLOX_S[k] for k in ("id", "file", "size", "sha256", "license", "classes")}}


# ================================================================ Phase 3a: lồng tiếng trên máy
def _dub_voice_ok(voice, dub: dict) -> None:
    from .remake.dubbing import tts_env
    if not voice:
        return
    from .remake.dubbing import my_voice as MV
    if MV.is_mine(voice):                        # giọng của tôi: chỉ chọn được khi đã duyệt (công tắc bật)
        MV.check_voice(voice)
        return
    if voice.startswith("clone:"):
        rid = voice.split(":", 1)[1]
        if not any(r["id"] == rid for r in dub.get("voice_refs", [])):
            raise KeyError(f"Không có mẫu giọng {rid}")
        return
    names = {v["id"] for v in tts_env.voices()}
    if voice not in names:
        raise ValueError(f"Giọng '{voice}' không có. Có: {', '.join(sorted(names))}")


def _dub_rows(d: dict) -> dict:
    from .remake.dubbing import glossary as G
    from .remake.dubbing import script as S
    from .remake.dubbing import tts_env
    dub = d.get("dub") or {}
    entries = G.load()
    rows = []
    for ln in dub.get("lines", []):
        voice, speed = S.effective(ln, dub)
        st = S.stale(ln, dub, entries, tts_env.ENGINE["id"]) if ln.get("mode", "dub") == "dub" and ln["text"].strip() else False
        f = None if st else S.fit(ln, dub)
        tk = ln.get("take") or {}
        hist = [{"path": h.get("path"), "duration": h.get("duration"), "created": h.get("created"),
                 "voice": h.get("voice"), "text": h.get("text"), "usable": h.get("key") == tk.get("key") and bool(tk)}
                for h in ln.get("take_history", [])]
        rows.append({**{k: ln.get(k) for k in ("id", "scene", "start", "end", "slot_end", "orig", "text", "mode",
                                                 "voice", "speed", "corrections", "long_ok")},
                     "voice_effective": voice, "speed_effective": speed, "has_take": bool(ln.get("take")),
                     "stale": st, "take_duration": tk.get("duration"), "take_path": tk.get("path"),
                     "take_created": tk.get("created"), "take_history": hist, "fit": f,
                     "confirmed": S.is_confirmed(ln, st) if ln.get("mode", "dub") == "dub" else True,
                     "long_fix_speed": S.long_fix_speed(ln, dub) if f and f["status"] == "long" else None})
    ready = [r for r in rows if r["mode"] == "dub" and (r["text"] or "").strip()]
    return {"settings": {k: dub.get(k, S.DEFAULTS.get(k)) for k in ("voice", "speed", "background", "duck_db",
                                                                     "precision", "voice_gain_db")},
            "analysis": dub.get("analysis"), "lines": rows, "voice_refs": dub.get("voice_refs", []),
            "summary": {"lines": len(rows), "to_dub": len(ready), "need_tts": sum(r["stale"] for r in ready),
                        "too_long": sum(1 for r in ready if r["fit"] and r["fit"]["status"] == "long"),
                        "long_unresolved": [r["id"] for r in ready if r["fit"] and r["fit"]["status"] == "long"
                                            and not r.get("long_ok")],
                        "confirmed": sum(1 for r in ready if r["confirmed"]),
                        "unconfirmed": [r["id"] for r in ready if not r["confirmed"]]},
            "exports": dub.get("exports", [])}


@command("remake_dub_init", "AI Remake (Phase 3a): tạo KỊCH BẢN LỒNG TIẾNG từ lời Whisper của lần phân tích AI gần nhất "
         "(chia theo cảnh, tự sửa theo từ điển thương hiệu). force=true để tạo lại (hoàn tác được).",
         {"rid": S("mã"), "force": B("tạo lại dù đã có")}, ["rid"], "action")
def remake_dub_init(ctx: Ctx, rid, force=False):
    from .remake.dubbing import glossary as G
    from .remake.dubbing import script as SC
    rp = _rp(ctx, rid)
    d = rp.load()
    a = d.get("analysis")
    if not a:
        raise RuntimeError("Chưa có phân tích AI. Chạy 'Phân tích video bằng AI local' trước.")
    if (d.get("dub") or {}).get("lines") and not force:
        raise RuntimeError("Đã có kịch bản lồng tiếng. Dùng force=true để tạo lại (có thể hoàn tác).")
    lines = SC.build_lines(a["dir"], G.load())
    from .remake.dubbing import tts_env
    vs = tts_env.voices()
    default_voice = tts_env.status().get("default_voice") or (vs[0]["id"] if vs else None)

    def fn(dd):
        old = dd.get("dub") or {}
        dd["dub"] = {**SC.DEFAULTS, "voice": default_voice, **{k: old[k] for k in SC.DEFAULTS if old.get(k) is not None},
                     "voice_refs": old.get("voice_refs", []), "analysis": a.get("version"), "lines": lines}
    rp.edit(fn, f"Tạo kịch bản lồng tiếng ({len(lines)} câu)")
    return _dub_rows(rp.load())


@command("remake_dub_show", "AI Remake (Phase 3a): xem kịch bản lồng tiếng, giọng, tốc độ, trạng thái tạo giọng và căn thời lượng.",
         {"rid": S("mã")}, ["rid"], "query")
def remake_dub_show(ctx: Ctx, rid):
    return _dub_rows(_rp(ctx, rid).load())


@command("remake_dub_line", "AI Remake (Phase 3a): sửa 1 câu lồng tiếng: text (lời mới — giữ ĐÚNG như người dùng gõ, không "
         "tự thay từ), voice (giọng; rỗng = mặc định), speed (0.8–1.25; 0 = mặc định), mode (dub = lồng tiếng | keep = giữ "
         "lời gốc), take (đường dẫn 1 bản giọng trong lịch sử của câu để dùng lại), confirm (true = CHỐT bản giọng đang "
         "dùng, false = bỏ chốt), long_ok (true = câu dài hơn cảnh được phép tràn, giữ đủ lời), "
         "fix_long=speed (đặt tốc độ riêng vừa đủ để câu dài vừa cảnh).",
         {"rid": S("mã"), "id": S("id câu"), "text": S("lời mới"), "voice": S("giọng"), "speed": N("tốc độ"),
          "mode": {"type": "string", "enum": ["dub", "keep"]}, "take": S("bản giọng trong lịch sử"),
          "confirm": B("chốt / bỏ chốt"), "long_ok": B("cho phép tràn"),
          "fix_long": {"type": "string", "enum": ["speed"]}}, ["rid", "id"], "action")
def remake_dub_line(ctx: Ctx, rid, id, text=None, voice=None, speed=None, mode=None, take=None, confirm=None,
                    long_ok=None, fix_long=None):
    from .remake.dubbing import glossary as G
    from .remake.dubbing import script as SC
    from .remake.dubbing import tts_env
    rp = _rp(ctx, rid)
    d = rp.load()
    dub = d.get("dub") or {}
    if voice:
        _dub_voice_ok(voice, dub)
    if speed not in (None, 0, 0.0) and not SC.SPEED_MIN <= float(speed) <= SC.SPEED_MAX:
        raise ValueError(f"Tốc độ phải trong {SC.SPEED_MIN}–{SC.SPEED_MAX}")

    def fn(dd):
        ln = next((x for x in (dd.get("dub") or {}).get("lines", []) if x["id"] == id), None)
        if ln is None:
            raise KeyError(f"Không có câu {id}")
        if text is not None:
            ln["text"] = str(text).strip()
        if voice is not None:
            ln["voice"] = voice or None
        if speed is not None:
            ln["speed"] = float(speed) or None
        if mode is not None:
            ln["mode"] = mode
        if text is not None or speed is not None or voice is not None:
            ln["long_ok"] = None                     # đã sửa -> phải chọn lại cách xử lý nếu vẫn dài
        if take:
            SC.select_take(ln, take)
        if fix_long == "speed":
            sp = SC.long_fix_speed(ln, dd["dub"])
            if sp is None:
                raise ValueError(f"Câu {id}: tăng tốc tối đa {SC.SPEED_MAX} vẫn không vừa (hoặc câu không dài) — "
                                 "sửa lời ngắn lại, cho phép tràn, hoặc giữ lời gốc")
            ln["speed"] = sp
            ln["long_ok"] = None
        if long_ok is not None:
            ln["long_ok"] = bool(long_ok) or None
        if confirm is not None:
            if confirm:
                st = SC.stale(ln, dd["dub"], G.load(), tts_env.ENGINE["id"])
                tk = ln.get("take") or {}
                if st or not tk.get("path") or not Path(tk["path"]).exists():
                    raise RuntimeError(f"Câu {id} chưa có bản giọng khớp lời hiện tại — tạo giọng rồi nghe thử trước khi chốt")
                ln["confirmed"] = tk["path"]
            else:
                ln["confirmed"] = None
    what = ("Chốt" if confirm else "Bỏ chốt") + f" câu {id}" if confirm is not None and text is None else \
        (f"Chọn lại bản giọng câu {id}" if take else f"Sửa câu lồng tiếng {id}")
    rp.edit(fn, what)
    return next(r for r in _dub_rows(rp.load())["lines"] if r["id"] == id)


@command("remake_dub_confirm", "AI Remake: CHỐT (hoặc bỏ chốt) nhiều câu một lần — chỉ câu đã có bản giọng khớp lời hiện tại. "
         "ids rỗng = mọi câu lồng tiếng đã có giọng.",
         {"rid": S("mã"), "ids": A("id câu"), "confirm": B("chốt / bỏ chốt")}, ["rid"], "action")
def remake_dub_confirm(ctx: Ctx, rid, ids=None, confirm=True):
    from .remake.dubbing import glossary as G
    from .remake.dubbing import script as SC
    from .remake.dubbing import tts_env
    rp = _rp(ctx, rid)
    entries, eng, done, skipped = G.load(), tts_env.ENGINE["id"], [], []

    def fn(dd):
        dub = dd.get("dub") or {}
        for ln in dub.get("lines", []):
            if ln.get("mode", "dub") != "dub" or not (ln.get("text") or "").strip() or (ids and ln["id"] not in ids):
                continue
            if not confirm:
                ln["confirmed"] = None
                done.append(ln["id"])
                continue
            tk = ln.get("take") or {}
            if SC.stale(ln, dub, entries, eng) or not tk.get("path") or not Path(tk["path"]).exists():
                skipped.append(ln["id"])
                continue
            ln["confirmed"] = tk["path"]
            done.append(ln["id"])
    rp.edit(fn, ("Chốt" if confirm else "Bỏ chốt") + " các câu lồng tiếng")
    return {"done": done, "skipped": skipped, "summary": _dub_rows(rp.load())["summary"]}


def _dub_export_check(rp: RemakeProject, version: str | None = None) -> tuple[dict, dict]:
    """-> (phiên bản dựng, báo cáo dựng) nếu được phép xuất; không thì RuntimeError nói rõ lý do."""
    import json as _json
    from .remake.dubbing import script as SC
    d = rp.load()
    rows = _dub_rows(d)
    sm = rows["summary"]
    if sm["need_tts"]:
        raise RuntimeError(f"{sm['need_tts']} câu chưa có giọng khớp lời hiện tại — tạo giọng, nghe, chốt rồi dựng lại")
    if sm["unconfirmed"]:
        raise RuntimeError(f"Còn {len(sm['unconfirmed'])} câu CHƯA CHỐT ({', '.join(sm['unconfirmed'][:8])}) — nghe thử "
                           "từng câu rồi bấm 'Chốt câu này' (xuất video chỉ dùng các bản giọng bạn đã chốt)")
    mixes = [v for v in d.get("versions", []) if v.get("kind") == "dub_mix" and v.get("path")
             and v.get("status") != "rejected" and (version in (None, v["id"]))]
    if not mixes:
        raise RuntimeError("Chưa có bản dựng lồng tiếng — bấm 'Dựng bản xem trước' sau khi chốt đủ câu")
    v = mixes[-1]
    rep_path = next((o["path"] for o in v.get("outputs", []) if o.get("kind") == "analysis"), None)
    rep = _json.loads(Path(rep_path).read_text(encoding="utf-8")) if rep_path and Path(rep_path).exists() else {}
    dub = d["dub"]
    lines = [ln for ln in dub["lines"] if ln.get("mode", "dub") == "dub" and (ln.get("text") or "").strip()]
    placed = [{"id": ln["id"], "path": ln["take"]["path"], **SC.fit(ln, dub)} for ln in lines]
    if rep.get("signature") != SC.mix_signature(placed, dub):
        raise RuntimeError("Bản dựng gần nhất KHÔNG khớp kịch bản hiện tại (đã sửa / tạo lại / chọn bản giọng khác / đổi "
                           "tốc độ hoặc tiếng gốc sau khi dựng) — bấm 'Dựng bản xem trước' lại rồi xuất")
    if not Path(v["path"]).exists():
        raise FileNotFoundError(f"File bản dựng không còn: {v['path']}")
    return v, rep


@command("remake_dub_export", "AI Remake: XUẤT video MP4 lồng tiếng — chỉ khi MỌI câu đã CHỐT và bản dựng gần nhất dùng ĐÚNG "
         "các bản giọng đã chốt (kiểm bằng dấu vân tay). Chép file bản dựng ra 'out' (không ghi đè video gốc). "
         "check=true chỉ kiểm tra, không chép.",
         {"rid": S("mã"), "out": S("đường dẫn .mp4 xuất ra"), "version": S("id bản dựng (mặc định: mới nhất)"),
          "check": B("chỉ kiểm tra"), "overwrite": B("ghi đè file xuất đã có (không bao giờ ghi đè video gốc)")},
         ["rid"], "action")
def remake_dub_export(ctx: Ctx, rid, out=None, version=None, check=False, overwrite=False):
    import shutil as _sh
    import time as _t
    rp = _rp(ctx, rid)
    v, rep = _dub_export_check(rp, version)
    if check:
        return {"ok": True, "version": v["id"], "path": v["path"]}
    if not out:
        raise ValueError("Thiếu đường dẫn xuất (out)")
    dst = Path(out).expanduser().resolve()
    if dst.suffix.lower() != Path(v["path"]).suffix.lower():
        dst = dst.with_suffix(Path(v["path"]).suffix)
    srcd = rp.load().get("source") or {}
    protected = [Path(x).resolve() for x in (srcd.get("path"), srcd.get("orig_path")) if x]
    protected += [Path(m["path"]).resolve() for m in (ctx.p.get("media") or {}).values() if m.get("path")]
    if dst in protected:
        raise RuntimeError("Không được xuất đè lên video gốc / file đang dùng trong dự án — chọn tên file khác")
    if dst == Path(v["path"]).resolve():
        raise RuntimeError("Chọn chỗ lưu khác thư mục bản dựng")
    if dst.exists() and not overwrite:
        raise FileExistsError(f"Đã có file {dst.name} — chọn tên khác (hoặc xác nhận ghi đè)")
    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp = dst.with_name(dst.name + ".part")
    _sh.copyfile(v["path"], tmp)
    import os as _os
    _os.replace(tmp, dst)
    rec = {"path": str(dst), "version": v["id"], "signature": rep.get("signature"), "time": _t.strftime("%Y-%m-%dT%H:%M:%S"),
           "takes": rep.get("takes"), "bytes": dst.stat().st_size}

    def fn(dd):
        dd["dub"].setdefault("exports", []).append(rec)
    rp.edit(fn, f"Xuất video lồng tiếng {dst.name}")
    return rec


# ================================================================ Phase 7: lồng tiếng vào TIMELINE
def _source_mids(ctx: Ctx, src: dict) -> list[str]:
    want = set()
    for x in (src.get("path"), src.get("orig_path")):
        if x:
            try:
                want.add(str(Path(x).resolve()).lower())
            except OSError:
                pass
    return [mid for mid, m in ctx.p["media"].items() if m.get("kind") == "video"
            and str(Path(m["path"]).resolve()).lower() in want]


def _new_audio_track(ctx: Ctx, name: str, flag: str, rid: str) -> dict:
    t = next((x for x in ctx.p["tracks"] if x.get(flag) == rid), None)
    if t:
        return t
    n = 1
    while any(x["id"] == f"A{n}" for x in ctx.p["tracks"]):
        n += 1
    t = P.add_audio_track(ctx.p, "music" if flag == "dub_bed_rid" else "voice", name)   # đúng nhóm AUDIO
    t[flag] = rid
    return t


@command("remake_dub_timeline_apply", "(nội bộ) Đặt các câu lồng tiếng đã chốt lên timeline theo kế hoạch đã chuẩn bị "
         "(gắn neo vào cảnh quay). Dùng remake_dub_timeline.", {"plan": O("kế hoạch")}, ["plan"])
def remake_dub_timeline_apply(ctx: Ctx, plan):
    from .commands_vlog import _import_path
    from .remake.dubbing import timeline as TL
    rid, src = plan["rid"], plan["source"]
    mids = _source_mids(ctx, src)
    added_source = None
    if not mids:
        base = next(t for t in ctx.p["tracks"] if t["kind"] == "video")
        if base["clips"]:
            raise RuntimeError("Video gốc của remake chưa có trên timeline — kéo video đó vào timeline (đúng file "
                               f"{Path(src.get('orig_path') or src['path']).name}) rồi đưa lồng tiếng vào lại")
        path = src.get("orig_path") if src.get("orig_path") and Path(src["orig_path"]).exists() else src["path"]
        mid = _import_path(ctx, path)
        added_source = _add_clip(ctx, mid, track=base["id"], start=0.0)["id"]
        mids = [mid]
    anchor_media = mids[0]
    tr = _new_audio_track(ctx, f"{TL.DUB_TRACK_NAME} · {plan.get('name') or rid}", "dub_rid", rid)
    existing: dict[str, list[tuple[dict, dict]]] = {}
    for t, c in TL.dub_clips(ctx.p, rid):
        existing.setdefault(c["dub"]["line"], []).append((t, c))
    keep_ids = {r["id"] for r in plan["lines"]}
    removed = 0
    for lid, lst in list(existing.items()):              # câu không còn lồng tiếng (vd. đổi sang giữ lời gốc) -> gỡ
        if lid not in keep_ids:
            for t, c in lst:
                t["clips"].remove(c)
                removed += 1
    placed, updated, same = [], [], []
    for r in plan["lines"]:
        if r.get("skip"):
            continue
        mid = _import_path(ctx, r["file"])
        meta = {"rid": rid, "line": r["id"], "src_time": r["src_time"], "anchor_media": anchor_media,
                "take": r["take"], "tempo": r["tempo"], "text": r["text"], "voice": r["voice"]}
        lst = existing.get(r["id"])
        if lst:
            t0, c = lst[0]
            for t, extra in lst[1:]:                      # các mảnh do người dùng cắt -> gộp lại khi thay bản giọng
                t["clips"].remove(extra)
            if c["media"] == mid and abs(float(c["dub"]["src_time"]) - r["src_time"]) < 1e-4 and len(lst) == 1:
                same.append(r["id"])
                continue
            c.update(media=mid, src_in=0.0, src_out=float(ctx.p["media"][mid]["duration"]))
            meta["offset"] = float(c["dub"].get("offset", 0.0))
            c["dub"] = meta
            updated.append(r["id"])
        else:
            c = _add_clip(ctx, mid, track=tr["id"], start=0.0, role="voice", name=f"{r['id']} · {r['text'][:40]}")
            meta["offset"] = 0.0
            c["dub"] = meta
            placed.append(r["id"])
    # tiếng gốc theo lựa chọn ở khu 8
    anchors = [c for t in ctx.p["tracks"] if t["kind"] == "video" for c in t["clips"] if c.get("media") in mids]
    if plan.get("bed"):
        for a in anchors:
            snd = _src_sound(ctx.p, a)                   # 24/11: tiếng gốc đã tách -> tắt clip TIẾNG liên kết
            if snd is not a:
                if not snd.get("mute") or snd.get("dub_src_muted") == rid:
                    snd["mute"], snd["dub_src_muted"] = True, rid
                    a["dub_src_muted"] = rid             # mốc neo cho lớp "tiếng gốc đã xử lý" (clip hình vẫn tắt)
            elif not a.get("mute"):
                a["mute"], a["dub_src_muted"] = True, rid
        btr = _new_audio_track(ctx, TL.BED_TRACK_NAME, "dub_bed_rid", rid)
        bmid = _import_path(ctx, plan["bed"])
        mine = [c for c in btr["clips"] if (c.get("dub_bed") or {}).get("rid") == rid]
        if mine:
            for c in mine:
                c["media"] = bmid
                c["dub_bed"]["anchor_media"] = anchor_media
        else:
            c = _add_clip(ctx, bmid, track=btr["id"], start=0.0, role="main", name="Tiếng gốc đã xử lý")
            c["dub_bed"] = {"rid": rid, "anchor_media": anchor_media, "anchor": None, "background": plan["background"]}
    else:                                                  # giữ nguyên tiếng gốc: trả lại tiếng clip gốc, bỏ lớp đã xử lý
        _restore_src_sound(ctx.p, rid)
        for t in ctx.p["tracks"]:
            t["clips"] = [c for c in t["clips"] if (c.get("dub_bed") or {}).get("rid") != rid]
    st = TL.sync(ctx.p)
    ctx.label = f"Đưa lồng tiếng vào timeline ({len(placed)} mới, {len(updated)} cập nhật)"
    return {"track": tr["id"], "placed": placed, "updated": updated, "unchanged": same, "removed": removed,
            "added_source_clip": added_source, "sync": st}

def _src_sound(p: dict, video: dict) -> dict:
    """Clip đang PHÁT tiếng gốc của clip video: clip tiếng liên kết (bố cục 24/11) hoặc chính clip video (chưa tách)."""
    aid = video.get("audio_detached")
    if aid:
        for t in p["tracks"]:
            for c in t["clips"]:
                if c["id"] == aid:
                    return c
    return video


def _restore_src_sound(p: dict, rid: str) -> None:
    """Trả lại tiếng gốc đã bị lồng tiếng `rid` tắt. Clip hình đã tách tiếng giữ nguyên TẮT (tiếng nằm ở clip
    tiếng liên kết) -> không bao giờ phát trùng 2 lớp."""
    for t in p["tracks"]:
        for c in t["clips"]:
            if c.get("dub_src_muted") != rid:
                continue
            c.pop("dub_src_muted", None)
            if not (t["kind"] == "video" and c.get("audio_detached")):
                c["mute"] = False


@command("remake_dub_timeline_remove", "(nội bộ) Gỡ lồng tiếng của 1 remake khỏi timeline, trả lại tiếng gốc.",
         {"rid": S("mã")}, ["rid"])
def remake_dub_timeline_remove(ctx: Ctx, rid):
    n = 0
    for t in ctx.p["tracks"]:
        before = len(t["clips"])
        t["clips"] = [c for c in t["clips"] if (c.get("dub") or {}).get("rid") != rid
                      and (c.get("dub_bed") or {}).get("rid") != rid]
        n += before - len(t["clips"])
    _restore_src_sound(ctx.p, rid)
    ctx.p["tracks"] = [t for t in ctx.p["tracks"] if not ((t.get("dub_rid") == rid or t.get("dub_bed_rid") == rid)
                                                          and not t["clips"])]
    ctx.label = "Gỡ lồng tiếng khỏi timeline"
    return {"removed": n}


@command("remake_dub_timeline", "AI Remake (Phase 7): đưa LỒNG TIẾNG vào TIMELINE. action=apply: các câu ĐÃ CHỐT ở khu 8 "
         "thành clip âm thanh trên track 'Lồng tiếng AI', gắn neo vào cảnh quay (sửa timeline vẫn bám cảnh), tiếng gốc "
         "theo lựa chọn khu 8; chạy lại = chỉ cập nhật câu đã đổi (ids để giới hạn). status: so timeline với khu 8. "
         "remove: gỡ khỏi timeline. Hoàn tác được bằng Hoàn tác của dự án.",
         {"rid": S("mã"), "action": {"type": "string", "enum": ["apply", "status", "remove"]}, "ids": A("id câu")},
         ["rid"], "action")
def remake_dub_timeline(ctx: Ctx, rid, action="apply", ids=None):
    from .remake.dubbing import timeline as TL
    rp = _rp(ctx, rid)
    if action == "status":
        return TL.status(ctx.sess.load(), rp)
    if action == "remove":
        r = ctx.sess.execute("remake_dub_timeline_remove", {"rid": rid}, actor=ctx.actor)
        return {**r, "status": TL.status(ctx.sess.load(), rp)}
    plan = TL.plan(rp, ids)
    r = ctx.sess.execute("remake_dub_timeline_apply", {"plan": plan}, actor=ctx.actor)
    return {**r, "status": TL.status(ctx.sess.load(), rp)}


@command("remake_dub_set", "AI Remake (Phase 3a): cài đặt chung: voice (giọng mặc định), speed, background "
         "(duck = giảm cả tiếng gốc ở đoạn có lời | mute = tắt cả tiếng gốc ở đoạn có lời | keep = giữ; CHƯA tách giọng khỏi nhạc), duck_db (-40..-6), voice_gain_db (-12..12), precision (fp32|int8).",
         {"rid": S("mã"), "voice": S("giọng"), "speed": N("tốc độ"), "background": {"type": "string", "enum": ["duck", "mute", "keep"]},
          "duck_db": N("dB"), "voice_gain_db": N("dB"), "precision": {"type": "string", "enum": ["fp32", "int8"]}},
         ["rid"], "action")
def remake_dub_set(ctx: Ctx, rid, voice=None, speed=None, background=None, duck_db=None, voice_gain_db=None,
                   precision=None):
    from .remake.dubbing import script as SC
    rp = _rp(ctx, rid)
    d = rp.load()
    if not d.get("dub"):
        raise RuntimeError("Chưa có kịch bản lồng tiếng (remake_dub_init)")
    if voice:
        _dub_voice_ok(voice, d["dub"])
    if speed is not None and not SC.SPEED_MIN <= float(speed) <= SC.SPEED_MAX:
        raise ValueError(f"Tốc độ phải trong {SC.SPEED_MIN}–{SC.SPEED_MAX}")
    if duck_db is not None and not -40 <= float(duck_db) <= -6:
        raise ValueError("duck_db phải trong -40..-6")
    if voice_gain_db is not None and not -12 <= float(voice_gain_db) <= 12:
        raise ValueError("voice_gain_db phải trong -12..12")

    def fn(dd):
        x = dd["dub"]
        for k, v in (("voice", voice), ("speed", speed), ("background", background), ("duck_db", duck_db),
                     ("voice_gain_db", voice_gain_db), ("precision", precision)):
            if v is not None:
                x[k] = float(v) if k in ("speed", "duck_db", "voice_gain_db") else v
    rp.edit(fn, "Cài đặt lồng tiếng")
    return _dub_rows(rp.load())["settings"]


@command("remake_glossary", "AI Remake (Phase 3a): TỪ ĐIỂN thương hiệu / tên sản phẩm / mã hàng (dùng chung mọi dự án). "
         "action=list | add (term, variants = các cách Whisper nghe sai, pronounce = cách đọc cho TTS, kind brand|product|sku|other) "
         "| remove (id) | apply (rid: sửa lại lời lồng tiếng theo từ điển, hoàn tác được).",
         {"action": {"type": "string", "enum": ["list", "add", "remove", "apply"]}, "term": S("cách viết đúng"),
          "variants": A("biến thể sai"), "pronounce": S("cách đọc"), "kind": S("loại"), "note": S("ghi chú"),
          "id": S("id mục"), "rid": S("mã remake (apply)")}, ["action"], "action")
def remake_glossary(ctx: Ctx, action, term="", variants=None, pronounce="", kind="brand", note="", id=None, rid=None):
    require_enabled()
    from .remake.dubbing import glossary as G
    if action == "list":
        return {"entries": G.load(), "path": str(G.path())}
    if action == "add":
        return {"added": G.add(term, variants, pronounce, kind, note, id), "entries": G.load()}
    if action == "remove":
        G.remove(id or "")
        return {"entries": G.load()}
    if not rid:
        raise KeyError("apply cần 'rid'")
    rp = _rp(ctx, rid)
    entries = G.load()
    total = {"n": 0}

    def fn(dd):
        for ln in (dd.get("dub") or {}).get("lines", []):
            new, ch = G.correct(ln["text"], entries)
            if ch:
                ln["text"] = new
                ln["corrections"] = (ln.get("corrections") or []) + ch
                total["n"] += sum(c["count"] for c in ch)
    rp.edit(fn, "Sửa lời theo từ điển")
    return {"replaced": total["n"], "dub": _dub_rows(rp.load())}


@command("remake_voice_ref", "AI Remake (Phase 3a): MẪU GIỌNG để clone (3–8 giây). action=add (path file âm thanh, hoặc t0,t1 cắt "
         "từ video nguồn; subject = tên chủ giọng — BẮT BUỘC) | remove (id) | list. Dùng mẫu giọng cần bản ghi đồng ý "
         "'Giọng nói' hợp lệ đúng tên chủ giọng; tải mẫu lên KHÔNG phải là đồng ý.",
         {"rid": S("mã"), "action": {"type": "string", "enum": ["add", "remove", "list"]}, "path": S("file âm thanh"),
          "t0": N("giây bắt đầu"), "t1": N("giây kết thúc"), "subject": S("tên chủ giọng"), "id": S("id mẫu")},
         ["rid", "action"], "action")
def remake_voice_ref(ctx: Ctx, rid, action, path=None, t0=None, t1=None, subject="", id=None):
    import subprocess
    import tempfile
    import uuid
    from .util import find_binary
    rp = _rp(ctx, rid)
    d = rp.load()
    if not d.get("dub"):
        raise RuntimeError("Chưa có kịch bản lồng tiếng (remake_dub_init)")
    if action == "list":
        return {"voice_refs": d["dub"].get("voice_refs", [])}
    if action == "remove":
        def rm(dd):
            dd["dub"]["voice_refs"] = [r for r in dd["dub"].get("voice_refs", []) if r["id"] != id]
            for ln in dd["dub"].get("lines", []):
                if ln.get("voice") == f"clone:{id}":
                    ln["voice"] = None
            if dd["dub"].get("voice") == f"clone:{id}":
                dd["dub"]["voice"] = None
        rp.edit(rm, f"Bỏ mẫu giọng {id}")
        return {"voice_refs": rp.load()["dub"].get("voice_refs", [])}
    if not (subject or "").strip():
        raise ValueError("Cần 'subject' = tên chủ giọng (để kiểm tra đồng ý giọng nói)")
    (rp.dir / "assets" / "voices").mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        if path:
            srcf, how = path, "file"
        else:
            if t0 is None or t1 is None or not 3.0 <= float(t1) - float(t0) <= 12.0:
                raise ValueError("Cắt từ video nguồn cần t0, t1 và dài 3–12 giây")
            srcf = str(Path(tmp) / "ref.wav")
            r = subprocess.run([find_binary("ffmpeg"), "-v", "error", "-y", "-ss", f"{float(t0):.3f}", "-t",
                                f"{float(t1) - float(t0):.3f}", "-i", d["source"]["path"], "-vn", "-ac", "1", "-ar",
                                "48000", srcf], capture_output=True, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            if r.returncode != 0:
                raise RuntimeError("Không cắt được âm thanh: " + r.stderr.decode("utf-8", "replace")[-300:])
            how = f"video nguồn {float(t0):.2f}–{float(t1):.2f}s"
        dst, digest = rp.import_file(srcf, "voices")
    ref = {"id": "vr_" + uuid.uuid4().hex[:6], "path": str(dst), "sha256": digest, "subject": subject.strip(),
           "source": how}
    rp.edit(lambda dd: dd["dub"].setdefault("voice_refs", []).append(ref), f"Thêm mẫu giọng {subject}")
    return {"added": ref, "note": "Cần bản ghi đồng ý 'Giọng nói' cho đúng người này trước khi tạo giọng clone."}


@command("remake_tts_status", "AI Remake (Phase 3a): tình trạng giọng đọc VieNeu-TTS trên máy (đã cài chưa, giọng có sẵn, "
         "tốc độ chạy thử). Cài bằng tools\\cai_giong_vieneu.bat.", {}, [], "query")
def remake_tts_status(ctx: Ctx):
    require_enabled()
    from .remake.dubbing import tts_env
    st = tts_env.status()
    from .remake.dubbing import my_voice as MV
    return {**{k: st.get(k) for k in ("ready", "reason", "engine", "env", "hf_home", "smoke", "plan", "packages",
                                       "default_voice", "test_double")}, "voices": tts_env.voices(),
            "my_voice": MV.status()}


@command("remake_my_voice", "AI Remake (Phase 3A): GIỌNG CỦA TÔI trong lồng tiếng. action=status (xem LoRA đã nghiệm thu, "
         "công tắc) | set (bật/tắt: lora_video, myclone_video, lexicon_all_voices — BẬT cần confirm='TOI DUYET' do chủ "
         "giọng gõ) | rollback (tắt hết = quay lại giọng cũ). Không đổi giọng mặc định của dự án nào.",
         {"action": {"type": "string", "enum": ["status", "set", "rollback"]}, "lora_video": B("giọng LoRA"),
          "myclone_video": B("giọng clone tức thì của tôi"), "lexicon_all_voices": B("từ điển cho mọi giọng"),
          "lora_speed": N("tốc độ mặc định giọng LoRA 0.8–1.25 (thử nghiệm 0.9)"),
          "confirm": S("câu xác nhận khi bật"), "reason": S("lý do")}, ["action"], "action")
def remake_my_voice(ctx: Ctx, action, lora_video=None, myclone_video=None, lexicon_all_voices=None, lora_speed=None,
                    confirm="", reason=""):
    require_enabled()
    from .remake.dubbing import my_voice as MV
    if action == "rollback":
        MV.rollback(reason or "quay lại giọng cũ")
    elif action == "set":
        ch = {k: v for k, v in (("lora_video", lora_video), ("myclone_video", myclone_video),
                                ("lexicon_all_voices", lexicon_all_voices)) if v is not None}
        if ch:
            MV.set_flags(ch, reason or "đổi công tắc giọng của tôi", confirm)
        if lora_speed is not None:
            MV.set_lora_speed(float(lora_speed), reason)
    return MV.status()


# Phase 3a.1-A: Voice Dataset Studio (hồ sơ giọng cá nhân) — module riêng, lỗi không làm hỏng AI Remake
try:
    from . import commands_voice  # noqa: E402,F401
except Exception as _e:  # pragma: no cover
    import sys as _sys
    print(f"[KLACUT] Không nạp được Voice Studio: {_e}", file=_sys.stderr)
