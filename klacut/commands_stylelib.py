"""Lệnh THƯ VIỆN PHONG CÁCH (Mốc 4): học phong cách (AI LOCAL mặc định / Gemini có duyệt phí), quản lý preset,
kết hợp preset, áp vào AI AUTOEDIT SMART KLACUT (Quick Edit) có Hoàn tác / Làm lại, so sánh 2 bản dựng.
Dùng chung GUI / CLI / agent. Thư viện: ~/.klacut/styles (chung với bảng prompt cũ)."""
from __future__ import annotations

import copy
import json
import shutil
from pathlib import Path

from . import style_preset as SP
from .commands import A, B, I, N, O, S, command
from .quickedit import modes, store


def _thumb(p: dict) -> dict:
    sheet = p.pop("_sheet", None)
    if sheet and Path(sheet).is_file():
        dst = SP.styles_dir() / f"{p['id']}.jpg"
        shutil.copy2(sheet, dst)
        p["thumbnail"] = str(dst)
    return p


def _brief(p: dict) -> dict:
    return {"id": p["id"], "name": p["name"], "video_type": p["video_type"], "engine": p.get("engine"),
            "groups": {g: {"confidence": p[g]["confidence"], "exec": p[g]["exec"],
                           "evidence": p[g].get("evidence", [])[:3]} for g in SP.GROUPS},
            "unsupported": p.get("unsupported", []), "timing": p.get("timing"), "thumbnail": p.get("thumbnail")}


@command("style_learn", "Học PHONG CÁCH DỰNG từ video mẫu / link / dự án KLACUT cũ -> lưu Style Preset. engine=local (mặc "
         "định, trên máy, không phí) | gemini (cloud, phải confirm_paid=true sau khi người dùng đồng ý chi phí).",
         {"source": S("file MP4/MOV, link, hoặc thư mục dự án KLACUT"),
          "engine": S("local | gemini | claude | codex | agy (3 cái sau: CLI đã đăng nhập, xem ảnh + lời nói)"),
          "name": S("tên phong cách"), "video_type": S("loại video"), "group": S("nhóm"),
          "use_vl": B("dùng Qwen3-VL cho phụ đề / bố cục (mặc định có)"), "confirm_paid": B("đồng ý chi phí Gemini"),
          "save": B("lưu vào thư viện (mặc định có)")}, ["source"], "action")
def style_learn(ctx, source: str, engine: str = "local", name: str | None = None, video_type: str = "khác",
                group: str = "", use_vl: bool = True, confirm_paid: bool = False, save: bool = True):
    return learn(source, engine, name, video_type, group, use_vl=use_vl, confirm_paid=confirm_paid, save=save,
                 progress=getattr(ctx, "progress", None))


def learn(source: str, engine: str = "local", name: str | None = None, video_type: str = "khác", group: str = "",
          use_vl: bool = True, use_whisper: bool = True, confirm_paid: bool = False, save: bool = True,
          progress=None, cancel=None) -> dict:
    """Học 1 nguồn (dùng chung lệnh + giao diện; giao diện truyền cancel để hủy giữa chừng)."""
    from . import reference as R
    from . import style_learn as SL
    say = progress
    src = str(source).strip()
    if engine not in ("local", "gemini") + SL.CLI_ENGINES:
        raise ValueError("engine phải là local, gemini, claude, codex hoặc agy")
    if Path(src).is_dir() and (Path(src) / "project.json").is_file():
        p = SL.from_project(src, name)
    else:
        if R.is_url(src):
            chk = R.check_url(src)
            if not chk["ok"]:
                raise RuntimeError(chk["error"] + " — có thể chọn file MP4/MOV đã có thay cho link.")
            meta = R.add(src, on_progress=say)
            path, out_dir = meta["path"], R.ref_dir(meta["id"])
        else:
            if not Path(src).is_file():
                raise FileNotFoundError(f"Không thấy file: {src}")
            path, out_dir = src, R.ref_dir(R.ref_id(src))
        if engine == "gemini":
            p = SL.analyze_gemini(path, out_dir, confirm_paid=confirm_paid, progress=say)
        elif engine in SL.CLI_ENGINES:
            p = SL.analyze_cli(path, out_dir, engine, progress=say)
        else:
            p = SL.analyze_video(path, name, video_type, use_vl=use_vl, use_whisper=use_whisper, progress=say,
                                 cancel=cancel, out_dir=out_dir)
    if name:
        p["name"] = name
    p["video_type"] = video_type if video_type in SP.VIDEO_TYPES else p.get("video_type", "khác")
    p["group"] = group or p.get("group", "")
    if save:
        p = SP.save(_thumb(p))
    return _brief(p)


@command("style_url_check", "Kiểm tra link video tham khảo (định dạng, truy cập, thông tin) — không tải, không đăng nhập.",
         {"url": S("link")}, ["url"], "query")
def style_url_check(ctx, url: str):
    from . import reference as R
    return R.check_url(url)


@command("style_gemini_estimate", "Ước tính dữ liệu gửi + chi phí trước khi cho Gemini phân tích (không gọi Gemini).",
         {"source": S("file video")}, ["source"], "query")
def style_gemini_estimate(ctx, source: str):
    from . import style_learn as SL
    return SL.gemini_estimate(source)


@command("style_lib_list", "Thư viện phong cách: danh sách preset (tìm kiếm, nhóm, loại video). Đọc được bảng prompt cũ.",
         {"query": S("tìm theo tên / mô tả / thẻ (không dấu được)"), "group": S("nhóm"), "video_type": S("loại video")},
         [], "query")
def style_lib_list(ctx, query: str = "", group: str | None = None, video_type: str | None = None):
    return {"presets": SP.list_presets(query, group, video_type)}


@command("style_lib_get", "Xem đầy đủ 1 preset (7 nhóm, bằng chứng, độ tin cậy, thông số thực thi).", {"id": S("mã")},
         ["id"], "query")
def style_lib_get(ctx, id: str):
    return SP.get(id)


@command("style_lib_new", "Tạo preset trống để tự đặt thông số.", {"name": S("tên"), "video_type": S("loại")},
         ["name"], "action")
def style_lib_new(ctx, name: str, video_type: str = "khác"):
    return _brief(SP.save(SP.new_preset(name, video_type)))


@command("style_lib_update", "Sửa preset: patch = {'name':…, 'pacing': {'exec': {'target_shot': 1.6}}, …}.",
         {"id": S("mã"), "patch": O("thay đổi")}, ["id", "patch"], "action")
def style_lib_update(ctx, id: str, patch: dict):
    return _brief(SP.update(id, patch))


@command("style_lib_duplicate", "Nhân bản preset.", {"id": S("mã"), "name": S("tên bản sao")}, ["id"], "action")
def style_lib_duplicate(ctx, id: str, name: str | None = None):
    return _brief(SP.duplicate(id, name))


@command("style_lib_rename", "Đổi tên preset.", {"id": S("mã"), "name": S("tên mới")}, ["id", "name"], "action")
def style_lib_rename(ctx, id: str, name: str):
    return _brief(SP.rename(id, name))


@command("style_lib_delete", "Xóa preset (chuyển vào thùng rác của thư viện, khôi phục được). Cần confirm=true.",
         {"id": S("mã"), "confirm": B("xác nhận xóa")}, ["id"], "action")
def style_lib_delete(ctx, id: str, confirm: bool = False):
    return SP.delete(id, confirm=confirm)


@command("style_lib_export", "Xuất preset ra file .zstyle.json (không ghi đè file có sẵn).",
         {"id": S("mã"), "dest": S("file hoặc thư mục")}, ["id", "dest"], "action")
def style_lib_export(ctx, id: str, dest: str):
    return {"file": SP.export_preset(id, dest)}


@command("style_lib_import", "Nhập preset từ file (.zstyle.json hoặc bảng prompt cũ .json) — tạo preset mới.",
         {"path": S("file")}, ["path"], "action")
def style_lib_import(ctx, path: str):
    return _brief(SP.import_preset(path))


@command("style_legacy_list", "Dữ liệu phong cách cũ (video tham chiếu, bảng prompt trong dự án) — chỉ đọc.",
         {"projects": A("thư mục dự án cần quét thêm")}, [], "query")
def style_legacy_list(ctx, projects: list | None = None):
    dirs = list(projects or [])
    if getattr(ctx, "sess", None) is not None:
        dirs.append(str(ctx.sess.dir))
    return {"items": SP.legacy_sources(dirs)}


@command("style_legacy_import", "Tạo preset MỚI từ 1 nguồn cũ (nguồn giữ nguyên).",
         {"file": S("file nguồn (board.json / meta.json / project.json)"), "kind": S("reference | reference_facts | "
                                                                                  "project_board")},
         ["file", "kind"], "action")
def style_legacy_import(ctx, file: str, kind: str):
    return _brief(SP.import_legacy({"file": file, "kind": kind, "id": Path(file).parent.name}))


@command("style_combine", "Kết hợp nhiều preset theo nhóm: selection={'pacing': idA, 'transitions': idB, …}. Trả preset "
         "gộp + xung đột (priority chọn cách xử lý). save=true lưu thành preset mới (preset thành phần giữ nguyên).",
         {"selection": O("nhóm -> mã preset"), "priority": O("mã xung đột -> lựa chọn"), "save": B("lưu"),
          "name": S("tên preset gộp")}, ["selection"], "action")
def style_combine(ctx, selection: dict, priority: dict | None = None, save: bool = False, name: str | None = None):
    r = SP.combine(selection, priority, name)
    p = SP.save(r["preset"]) if save else r["preset"]
    return {"preset": _brief(p), "conflicts": r["conflicts"], "saved": bool(save)}


# ============================================================================ áp vào Quick Edit (AUTOEDIT)
def _resolve(selection: dict | None, preset: str | None, priority: dict | None) -> tuple[dict, list]:
    if preset:
        selection = {g: preset for g in SP.GROUPS}
    r = SP.combine(selection or {}, priority)
    return r["preset"], r["conflicts"]


def _snapshot(st: dict) -> dict:
    return {"config": copy.deepcopy(st["config"]), "style": copy.deepcopy(st.get("style"))}


@command("qe_style_apply", "Quick Edit: áp STYLE PRESET (1 preset hoặc kết hợp theo nhóm) vào AI AUTOEDIT: nhịp cắt, "
         "chuyển cảnh, màu, phụ đề, bố cục, nhạc theo beat, cấu trúc. Hoàn tác được (qe_style_undo). Dựng nháp lại để thấy.",
         {"preset": S("mã preset (áp mọi nhóm)"), "selection": O("nhóm -> mã preset"), "priority": O("xử lý xung đột"),
          "groups": A("chỉ áp các nhóm này")}, [], "action")
def qe_style_apply(ctx, preset: str | None = None, selection: dict | None = None, priority: dict | None = None,
                   groups: list | None = None):
    st = store.load(ctx.sess.dir)
    r = apply_to_state(st, preset=preset, selection=selection, priority=priority, groups=groups)
    store.save(ctx.sess.dir, st)
    return r


def apply_to_state(st: dict, preset: str | None = None, selection: dict | None = None, priority: dict | None = None,
                   groups: list | None = None) -> dict:
    """Áp phong cách vào trạng thái Quick Edit (dùng chung lệnh + giao diện). Sửa st tại chỗ, có hoàn tác."""
    p, conflicts = _resolve(selection, preset, priority)
    if groups:
        for g in SP.GROUPS:
            if g not in groups:
                p[g] = SP.empty_group(g)
    q = SP.to_qe(p)
    st.setdefault("style_undo", []).append(_snapshot(st))
    st["style_redo"] = []
    del st["style_undo"][:-30]
    st["config"] = modes.check_config({**st["config"], **q["config"]})
    st["style"] = {"name": p["name"], "selection": selection or {g: preset for g in SP.GROUPS},
                   "plan": q["plan"], "config_applied": q["config"], "conflicts": conflicts, "preset": p}
    store.log(st, f"Áp phong cách: {p['name']}")
    return {"name": p["name"], "config": q["config"], "plan": q["plan"], "conflicts": conflicts}


def clear_state(st: dict) -> None:
    st.setdefault("style_undo", []).append(_snapshot(st))
    st["style_redo"] = []
    keep = {k: v for k, v in st["config"].items() if k not in modes.M3_DEFAULTS}
    st["config"] = modes.check_config({**keep, **modes.M3_DEFAULTS, "music_volume": 0.35})
    st["style"] = None
    store.log(st, "Bỏ phong cách")


def swap_state(st: dict, a: str, b: str) -> bool:
    if not st.get(a):
        return False
    snap = st[a].pop()
    st.setdefault(b, []).append(_snapshot(st))
    st["config"], st["style"] = snap["config"], snap["style"]
    return True


@command("qe_style_clear", "Quick Edit: bỏ phong cách đang áp (khôi phục cấu hình mặc định của các mục phong cách).",
         {}, [], "action")
def qe_style_clear(ctx):
    st = store.load(ctx.sess.dir)
    clear_state(st)
    store.save(ctx.sess.dir, st)
    return {"ok": True}


def _swap(ctx, a: str, b: str, label: str):
    st = store.load(ctx.sess.dir)
    if not swap_state(st, a, b):
        raise RuntimeError(f"Không còn gì để {label}")
    store.log(st, f"{label.capitalize()} phong cách")
    store.save(ctx.sess.dir, st)
    return {"style": (st.get("style") or {}).get("name"), "config": st["config"]}


@command("qe_style_undo", "Quick Edit: hoàn tác lần áp / bỏ phong cách gần nhất.", {}, [], "action")
def qe_style_undo(ctx):
    return _swap(ctx, "style_undo", "style_redo", "hoàn tác")


@command("qe_style_redo", "Quick Edit: làm lại lần áp phong cách vừa hoàn tác.", {}, [], "action")
def qe_style_redo(ctx):
    return _swap(ctx, "style_redo", "style_undo", "làm lại")


@command("qe_style_save", "Quick Edit: lưu phong cách đang áp (kể cả kết hợp) thành preset MỚI trong thư viện.",
         {"name": S("tên")}, ["name"], "action")
def qe_style_save(ctx, name: str):
    st = store.load(ctx.sess.dir)
    p = copy.deepcopy((st.get("style") or {}).get("preset"))
    if not p:
        raise RuntimeError("Chưa áp phong cách nào")
    import uuid
    p["id"] = uuid.uuid4().hex[:12]
    p["name"] = name
    return _brief(SP.save(p))


# ============================================================================ so sánh 2 bản dựng
def metrics(project_dir: str) -> dict:
    """Số đo THẬT của 1 dự án đã dựng (để chứng minh phong cách làm đổi kết quả)."""
    import numpy as np
    from . import project as P
    pj = json.loads((Path(project_dir) / "project.json").read_text(encoding="utf-8"))
    v1 = sorted(pj["tracks"][0]["clips"], key=lambda c: c["start"])
    durs = [P.clip_duration(c) for c in v1]
    end = max((P.clip_end(c) for c in v1), default=0.0)
    trs = [c["trans_in"]["kind"] for c in v1 if c.get("trans_in")]
    cols = [c.get("color_adjust") for c in v1 if c.get("color_adjust")]
    st = pj["captions"].get("style") or {}
    return {"clips": len(v1), "duration": round(end, 2), "shot_median": round(float(np.median(durs)), 2) if durs else 0,
            "shot_avg": round(float(np.mean(durs)), 2) if durs else 0, "shot_min": round(min(durs), 2) if durs else 0,
            "cuts_per_min": round((len(v1) - 1) / max(end, 1e-6) * 60, 1), "transitions": len(trs),
            "transition_kinds": sorted(set(trs)), "color_adjusted": len(cols),
            "color_mean": {k: round(float(np.mean([c.get(k, d) for c in cols])), 3) for k, d in
                           (("brightness", 0.0), ("contrast", 1.0), ("saturation", 1.0))} if cols else None,
            "captions": len(pj["captions"]["items"]),
            "caption_style": {k: st.get(k) for k in ("position", "margin_v", "size", "color", "highlight", "outline",
                                                     "outline_color", "box", "box_color", "uppercase", "max_words",
                                                     "effect") if k in st},
            "motion_clips": sum(1 for c in v1 if c.get("kenburns")),
            "music_volume": [c.get("volume") for t in pj["tracks"] if t["kind"] == "audio" for c in t["clips"]
                             if c.get("role") == "music"]}


@command("style_compare", "So sánh số đo 2 dự án đã dựng (vd. bản A không phong cách, bản B có phong cách).",
         {"a": S("thư mục dự án A"), "b": S("thư mục dự án B")}, ["a", "b"], "query")
def style_compare(ctx, a: str, b: str):
    ma, mb = metrics(a), metrics(b)
    diff = {k: {"A": ma[k], "B": mb[k]} for k in ma if ma[k] != mb[k]}
    return {"A": ma, "B": mb, "changed": diff}
