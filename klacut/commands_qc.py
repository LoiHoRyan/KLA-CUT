"""Lệnh Mốc 6 – AUTO QC + SAFE AUTO-FIX (dùng chung GUI / CLI / agent).

qc_check    : chạy QC (static | draft = dựng nháp để đo | video = đo file có sẵn); lưu <dự án>/qc/
qc_report   : báo cáo gần nhất (kèm trạng thái đã xử lý)
qc_mark     : đánh dấu một phát hiện (open | handled | ignored)
qc_fix_plan : liệt kê phương án sửa (an toàn / cần duyệt)
qc_autofix  : áp dụng sửa (snapshot + 1 bước Undo + diff + QC lại phần sửa)
qc_fix      : (nội bộ) thao tác sửa trên dự án — một mục History
qc_brand    : cấu hình thương hiệu để kiểm (logo / slogan / CTA) — chỉ kiểm khi đã cấu hình
qc_preflight: QC trước khi xuất (BLOCKER -> không xuất)
"""
from __future__ import annotations

from pathlib import Path

from .commands import A, B, Ctx, O, S, command


def _qe_analysis(ctx):
    meta = (ctx.p.get("meta") or {}).get("quick_edit") or {}
    src = meta.get("source_project")
    for d in (ctx.sess.dir, Path(src) if src else None):
        if d and (Path(d) / "quickedit" / "qe.json").exists():
            try:
                from .quickedit import store
                return store.load(d).get("analysis") or None
            except Exception as e:                       # qe.json hỏng: QC rung bỏ qua (ghi rõ trong báo cáo)
                print(f"[QC] không đọc được phân tích Quick Edit: {e}")
                return None
    return None


@command("qc_check", "AUTO QC: kiểm dữ liệu dự án (media, timeline, chuyển cảnh, phụ đề, thương hiệu) và — nếu "
         "mode=draft (dựng nháp) hoặc có video — ĐO THẬT hình / tiếng (khung đen, đứng hình, sáng, nét, mức âm, mất "
         "tiếng, che lời, phụ đề khớp lời). Lưu JSON + .md + .html trong <dự án>/qc/.",
         {"mode": S("static | draft | video (mặc định static)"), "video": S("file video đã xuất để đo (mode=video)"),
          "final": B("video là bản xuất cuối (lỗi giải mã = BLOCKER)"), "t0": {"type": "number", "description": "giây"},
          "t1": {"type": "number", "description": "giây"}, "relink_dirs": A("thư mục tìm file nguồn bị di chuyển")},
         kind="action")
def qc_check(ctx: Ctx, mode="static", video=None, final=False, t0=None, t1=None, relink_dirs=None, progress=None):
    from .qc import engine
    scope = {"t0": t0, "t1": t1} if t0 is not None else None
    v = None
    if mode == "video" or video:
        if not video:
            raise ValueError("Thiếu đường dẫn video để đo")
        v = Path(video) if Path(video).is_absolute() else ctx.sess.dir / video
        if not v.exists():
            raise FileNotFoundError(f"Không thấy video: {v}")
    rep = engine.run(ctx.p, ctx.sess.dir, video=v, final=bool(final), scope=scope, render_draft=(mode == "draft"),
                     qe_analysis=_qe_analysis(ctx), relink_dirs=relink_dirs, target=mode,
                     progress=(lambda t: progress(t)) if callable(progress) else None)
    paths = engine.save(ctx.sess.dir, rep)
    return {"overall": rep["overall"], "overall_label": rep["overall_label"], "counts": rep["counts"],
            "checks": len(rep["checks"]), "errors_in_qc": [c for c in rep["checks"] if c["status"] == "error"],
            "files": paths, "findings": [{k: f[k] for k in ("id", "qc", "code", "severity", "kind", "title", "t0",
                                                            "t1", "clip", "status")} for f in rep["findings"]][:200]}


@command("qc_report", "AUTO QC: báo cáo QC gần nhất của dự án (đã gắn trạng thái đã xử lý).", {}, kind="query")
def qc_report(ctx: Ctx):
    from .qc import engine
    rep = engine.latest(ctx.sess.dir)
    if rep is None:
        return {"overall": None, "message": "Chưa chạy QC cho dự án này"}
    return rep


@command("qc_mark", "AUTO QC: đánh dấu phát hiện — status = handled (đã xử lý) | ignored (bỏ qua) | open.",
         {"id": S("id phát hiện"), "status": S("handled | ignored | open"), "note": S("ghi chú")}, ["id", "status"],
         kind="action")
def qc_mark(ctx: Ctx, id, status, note=""):
    from .qc import engine
    return engine.mark(ctx.sess.dir, id, status, note)


@command("qc_fix_plan", "AUTO QC: các phương án sửa của báo cáo gần nhất — safe (tự sửa được) / needs_approval.",
         {}, kind="query")
def qc_fix_plan(ctx: Ctx):
    from .qc import autofix, engine
    rep = engine.latest(ctx.sess.dir)
    if rep is None:
        raise RuntimeError("Chưa chạy QC — dùng qc_check trước")
    return {"revision_qc": rep.get("revision"), "revision_now": ctx.p.get("revision"),
            "proposals": autofix.proposals(rep)}


@command("qc_autofix", "AUTO QC: áp dụng sửa AN TOÀN (mặc định tất cả phương án safe). Phương án cần duyệt chỉ chạy "
         "khi id nằm trong approved. Lưu snapshot, 1 bước Undo, diff trước/sau, QC lại đúng phần đã sửa.",
         {"ids": A("id phát hiện muốn sửa (bỏ trống = mọi phương án an toàn)"),
          "approved": A("id phát hiện cần duyệt mà bạn ĐỒNG Ý sửa"), "recheck_draft": B("QC lại bằng bản nháp dựng thật")},
         kind="action")
def qc_autofix(ctx: Ctx, ids=None, approved=None, recheck_draft=False):
    from .qc import autofix, engine
    rep = engine.latest(ctx.sess.dir)
    if rep is None:
        raise RuntimeError("Chưa chạy QC — dùng qc_check trước")
    r = autofix.apply(ctx.sess, rep, finding_ids=ids, approved=approved, actor=ctx.actor,
                      requalify=bool(recheck_draft))
    if r.get("recheck"):
        engine.save(ctx.sess.dir, r["recheck"], stem=f"qc_lai_{r['revision']}")
        r["recheck"] = {k: r["recheck"][k] for k in ("overall", "overall_label", "counts", "scope")}
    return r


@command("qc_fix", "(nội bộ AUTO QC) áp dụng danh sách thao tác sửa an toàn — một mục History (Undo được).",
         {"ops": A("thao tác", {"type": "object"}), "label": S("nhãn")}, ["ops"])
def qc_fix(ctx: Ctx, ops, label=None):
    from .qc import autofix
    steps = autofix.apply_ops(ctx.p, ops)
    ctx.label = label or f"Auto QC sửa {len(steps)} lỗi"
    return {"steps": steps}


@command("qc_brand", "AUTO QC: cấu hình thương hiệu để kiểm — logo (đường dẫn ảnh, hoặc true = clip tên Logo), "
         "slogan, cta, cta_last_s (CTA phải có trong N giây cuối), require [logo, slogan, cta, captions, music]. "
         "Để trống tất cả = không kiểm thương hiệu.",
         {"logo": S("đường dẫn logo"), "slogan": S("slogan"), "cta": S("câu kêu gọi"),
          "cta_last_s": {"type": "number", "description": "giây"}, "require": A("thành phần bắt buộc"),
          "clear": B("xóa cấu hình thương hiệu")})
def qc_brand(ctx: Ctx, logo=None, slogan=None, cta=None, cta_last_s=None, require=None, clear=False):
    meta = ctx.p.setdefault("meta", {})
    if clear:
        meta.pop("brand", None)
        ctx.label = "Xóa cấu hình thương hiệu (QC)"
        return {"brand": None}
    br = dict(meta.get("brand") or {})
    for k, v in (("logo", logo), ("slogan", slogan), ("cta", cta), ("cta_last_s", cta_last_s), ("require", require)):
        if v is not None:
            br[k] = v
    meta["brand"] = br
    ctx.label = "Cấu hình thương hiệu (QC)"
    return {"brand": br}


@command("qc_preflight", "AUTO QC trước khi xuất (nhanh, không dựng): BLOCKER -> can_export=false. Dự án cũ chưa có "
         "metadata QC vẫn chạy được.", {"save": B("lưu báo cáo (mặc định true)")}, kind="action")
def qc_preflight(ctx: Ctx, save=True):
    from .qc import engine
    rep = engine.preflight(ctx.p, ctx.sess.dir)
    if save:
        rep["files"] = engine.save(ctx.sess.dir, rep, stem=f"preflight_{__import__('time').strftime('%Y%m%d_%H%M%S')}")
    return rep
