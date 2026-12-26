"""Open Design trong KLACUT: tạo motion graphics (MP4) / thumbnail-poster (PNG) bằng app Open Design đang chạy
trên máy, rồi đưa kết quả vào timeline; bộ nhận diện thương hiệu dùng chung (Open Design + phụ đề KLACUT).
Không nhúng mã Open Design — chỉ gọi CLI chính thức của nó. Tạo xong mới sửa dự án (od_place, Hoàn tác được)."""
from __future__ import annotations

import json
import shutil
import time
from pathlib import Path

from .commands import A, B, N, O, S, Ctx, _add_clip, command


def _client():
    from . import opendesign as OD
    return OD.Client()


@command("od_status", "Open Design: đã cài chưa, app có đang mở không, bộ nhận diện đã lưu. Không tạo gì.", {}, [],
         "query")
def od_status(ctx: Ctx):
    from . import opendesign as OD
    from .opendesign import brand as BR
    c = _client()
    out = {"installed": c.installed, "source": (c.spec or {}).get("source"), "running": False, "detail": "",
           "brands": [{"id": b["id"], "name": b["name"]} for b in BR.list_brands()],
           "install_dirs": [str(p) for p in OD.install_dirs()]}
    if not c.installed:
        out["detail"] = "Chưa cài Open Design (open-design.ai). Cài xong mở app một lần rồi bấm Kiểm tra lại."
        return out
    try:
        st = c.status()
        out["running"] = True
        out["detail"] = "Sẵn sàng"
        out["daemon"] = {k: st.get(k) for k in ("version", "url", "agent", "agents") if isinstance(st, dict) and k in st}
    except OD.ODError as e:
        out["detail"] = str(e)
    return out


@command("od_config", "Open Design: đặt lệnh CLI / địa chỉ daemon thủ công (khi tự dò không ra).",
         {"command": S("JSON list, vd [\"C:/.../Open Design.exe\", \"C:/.../cli.mjs\"]"),
          "daemon_url": S("vd http://127.0.0.1:7456"), "electron_as_node": B("đặt ELECTRON_RUN_AS_NODE=1")},
         [], "action")
def od_config(ctx: Ctx, command=None, daemon_url=None, electron_as_node=None):
    from . import opendesign as OD
    cfg = OD.load_config()
    if command:
        cmd = json.loads(command) if isinstance(command, str) else list(command)
        if not cmd or not Path(cmd[0]).is_file():
            raise FileNotFoundError(f"Không thấy file chạy: {cmd[0] if cmd else ''}")
        cfg["command"] = cmd
        cfg["source"] = "config"
    if daemon_url is not None:
        cfg["daemon_url"] = daemon_url or None
    if electron_as_node is not None:
        cfg["env"] = {"ELECTRON_RUN_AS_NODE": "1"} if electron_as_node else {}
    OD.save_config(cfg)
    return {"config": cfg}


@command("od_brand_list", "Bộ nhận diện thương hiệu đã lưu.", {}, [], "query")
def od_brand_list(ctx: Ctx):
    from .opendesign import brand as BR
    return {"brands": BR.list_brands()}


@command("od_brand_save", "Lưu bộ nhận diện (tên, logo, 5 màu #RRGGBB: primary/secondary/accent/text/background, "
         "font heading/body, giọng điệu). Dùng chung cho Open Design và phụ đề KLACUT.",
         {"brand": O("{name, logo, colors{primary,secondary,accent,text,background}, fonts{heading, body}, tone, notes}"),
          "sync": B("đồng thời đưa vào Open Design (design system) nếu app đang mở")}, ["brand"], "action")
def od_brand_save(ctx: Ctx, brand, sync=False):
    from . import opendesign as OD
    from .opendesign import brand as BR
    b = BR.save(brand)
    pkg = BR.od_package(b)
    res = {"brand": b, "package": str(pkg), "synced": False}
    if sync:
        try:
            res["design_system"] = _client().design_system_import(pkg)
            res["synced"] = True
        except OD.ODError as e:
            res["sync_error"] = str(e)
    return res


@command("od_brand_apply", "Áp màu/font của bộ nhận diện vào kiểu phụ đề của dự án (Hoàn tác được).",
         {"brand": S("mã bộ nhận diện")}, ["brand"])
def od_brand_apply(ctx: Ctx, brand):
    from .opendesign import brand as BR
    b = BR.load(brand)
    ctx.p["captions"]["style"] = BR.caption_style(b, ctx.p["captions"]["style"])
    ctx.p.setdefault("meta", {})["brand"] = b["id"]
    ctx.label = f"Áp bộ nhận diện {b['name']}"
    return {"brand": b["id"], "captions_style": ctx.p["captions"]["style"]}


@command("od_generate",
         "Open Design tạo motion graphics (kind=motion → MP4) hoặc thumbnail/poster (kind=thumbnail → PNG) theo yêu "
         "cầu, đúng khung dự án, theo bộ nhận diện (nếu chọn). Chạy trong app Open Design bằng agent đã chọn ở đó "
         "(Claude Code / Codex). Chỉ tạo file trong assets/opendesign/<việc>/ — chưa sửa timeline (dùng od_place).",
         {"kind": S("motion | thumbnail"), "brief": S("nội dung yêu cầu (tiếng Việt)"),
          "duration": N("giây (motion), mặc định 5"), "brand": S("mã bộ nhận diện (tùy chọn)"),
          "agent": S("agent của Open Design, mặc định theo app"), "skill": S("skill Open Design (tùy chọn)"),
          "timeout": N("phút chờ tối đa, mặc định 30"),
          "ref_images": A("ảnh tham chiếu (tối đa 8): lấy màu, bố cục, kiểu chữ"),
          "ref_videos": A("video tham chiếu (tối đa 3): lấy nhịp, chuyển động — gửi agent dạng khung hình chính + số đo"),
          "ref_note": S("lấy gì từ tham chiếu (vd: màu và kiểu chữ, nhịp chuyển cảnh)")}, ["kind", "brief"], "action")
def od_generate(ctx: Ctx, kind, brief, duration=5.0, brand=None, agent=None, skill=None, timeout=30, ref_images=None,
                ref_videos=None, ref_note=""):
    from . import opendesign as OD
    from .opendesign import brand as BR, jobs as J
    c = _client()
    st = ctx.p["settings"]
    W, H, fps = int(st["width"]), int(st["height"]), int(st["fps"])
    duration = max(1.0, min(60.0, float(duration or 5.0)))
    from .opendesign import refs as RF
    b = BR.load(brand) if brand else None
    RF.check(ref_images, ref_videos)                      # báo lỗi file trước khi tạo thư mục việc
    if not " ".join((brief or "").split()):
        raise ValueError("Chưa nhập nội dung yêu cầu")
    d = J.new_job_dir(ctx.sess.assets, kind)
    ds_rel = None
    if b:
        pkg = BR.od_package(b)
        ds_rel = f"brand/{pkg.name}"
        shutil.copytree(pkg, d / ds_rel)
    refs = RF.prepare(d, ref_images, ref_videos)
    msg = J.prompt(kind, brief, W, H, fps, duration, b, ds_rel, refs, ref_note)
    rec = {"kind": kind, "brief": brief, "duration": duration if kind == "motion" else None, "brand": brand,
           "refs": {"images": [x["source"] for x in refs["images"]], "videos": [x["source"] for x in refs["videos"]],
                    "note": ref_note or ""},
           "size": [W, H], "fps": fps, "prompt": msg, "status": "starting",
           "created": time.strftime("%Y-%m-%dT%H:%M:%S")}
    J.write_record(d, rec)
    before = J.snapshot(d)
    t0 = time.time()
    try:
        pid = c.project_import(d, f"KLACUT {kind} {d.name}")
        rid = c.run_start(pid, msg, skill=skill, agent=agent)
        rec.update(od_project=pid, od_run=rid, status="running")
        J.write_record(d, rec)
        info = c.wait(rid, timeout=float(timeout or 30) * 60, cancelled=lambda: (d / "cancel.flag").exists())
        rec["od_status"] = OD.pick(info, "status", "run.status")
        out = J.find_output(d, kind, before)
        if out is None and kind == "thumbnail":
            for html in J.html_candidates(d, before)[:1]:
                out = c.export_image(pid, str(html.relative_to(d)).replace("\\", "/"), d / J.KINDS[kind]["out"])
        if out is None and OD.failure_message(info):
            rec["od_error"] = info.get("error")
            rec["od_failure"] = info.get("failure")
            raise OD.ODError(OD.failure_message(info))
        if out is None:
            raise OD.ODError(f"Open Design chạy xong ({rec['od_status']}) nhưng không thấy file "
                             f"{J.KINDS[kind]['label']} trong {d}. Mở dự án trong app Open Design để xem.")
        rec.update(status="done", output=str(out.relative_to(d)).replace("\\", "/"))
    except Exception as e:
        rec.update(status="error", error=str(e)[:800])
        raise
    finally:
        rec["seconds"] = round(time.time() - t0, 1)
        J.write_record(d, rec)
    return {"job": d.name, "folder": str(d), "output": str(d / rec["output"]), "kind": kind,
            "seconds": rec["seconds"], "od_project": rec.get("od_project"), "od_run": rec.get("od_run")}


@command("od_jobs", "Các việc Open Design trong dự án (mới nhất trước).", {}, [], "query")
def od_jobs(ctx: Ctx):
    base = ctx.sess.assets / "opendesign"
    out = []
    for p in sorted(base.glob("*/klacut_job.json"), reverse=True) if base.is_dir() else []:
        try:
            r = json.loads(p.read_text(encoding="utf-8"))
        except ValueError:
            continue
        r["job"] = p.parent.name
        r["output_path"] = str(p.parent / r["output"]) if r.get("output") else None
        out.append(r)
    return {"jobs": out}


@command("od_place", "Đưa kết quả Open Design vào timeline tại 'start' (giây). Motion: lên track video mới trên cùng "
         "(phủ khung). Thumbnail: ảnh, mặc định 2 s. Hoàn tác được.",
         {"job": S("mã việc (od_jobs)"), "start": N("giây trên timeline"), "duration": N("giây cho ảnh, mặc định 2"),
          "track": S("track video (mặc định: tạo track mới trên cùng)")}, ["job"])
def od_place(ctx: Ctx, job, start=0.0, duration=2.0, track=None):
    from .commands_vlog import _import_path
    d = ctx.sess.assets / "opendesign" / job
    rp = d / "klacut_job.json"
    if not rp.is_file():
        raise KeyError(f"Không có việc Open Design '{job}'")
    rec = json.loads(rp.read_text(encoding="utf-8"))
    if rec.get("status") != "done" or not rec.get("output"):
        raise RuntimeError(f"Việc {job} chưa có kết quả ({rec.get('status')})")
    f = d / rec["output"]
    if not f.is_file():
        raise FileNotFoundError(f"Thiếu file kết quả: {f}")
    mid = _import_path(ctx, f)
    m = ctx.p["media"][mid]
    m["name"] = ("OD motion: " if rec["kind"] == "motion" else "OD thumbnail: ") + rec["brief"][:30]
    m["opendesign"] = {"job": job, "kind": rec["kind"], "brief": rec["brief"], "brand": rec.get("brand")}
    if track:
        tid = track
    else:
        i = 2
        while any(t["id"] == f"V{i}" for t in ctx.p["tracks"]):
            i += 1
        tid = f"V{i}"
        ctx.p["tracks"].append({"id": tid, "kind": "video", "name": "Open Design", "clips": []})
    src_out = float(duration or 2.0) if m["kind"] == "image" else None
    c = _add_clip(ctx, mid, track=tid, start=float(start or 0.0), src_out=src_out, fit="cover", mute=True,
                  name=m["name"])
    c["opendesign_job"] = job
    ctx.label = f"Open Design: đưa {job} vào {tid} @ {float(start or 0):.2f}s"
    return {"clip": c["id"], "track": tid, "media": mid, "start": c["start"]}
