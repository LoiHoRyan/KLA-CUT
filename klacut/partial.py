"""Mốc 6 – DỰNG LẠI TỪNG PHẦN trên timeline (không làm lại cả video khi chỉ một phần đổi).

Phần dựng lại được: một cảnh, một câu giọng TTS, một dòng phụ đề, một đoạn nhạc, một chuyển cảnh, một vùng thời gian.
Quy trình: dependencies() -> preview() (chạy thử trên BẢN SAO, dựng xem trước đúng vùng ảnh hưởng, KHÔNG lưu) ->
apply() (tự lưu phiên bản "trước khi dựng lại phần", 1 lệnh sửa = 1 bước Undo/Redo, QC lại đúng vùng ảnh hưởng).
Chỉ clip được chọn bị đổi — các clip khác (kể cả cảnh đã duyệt) giữ nguyên; giọng / nhạc là clip riêng nên thay nhạc
không đụng lời thoại. TTS trả phí -> cổng duyệt chi phí hỏi MỚI (không dùng lại lần duyệt cũ).
"""
from __future__ import annotations

import tempfile
from pathlib import Path

from . import project as P

PART_CMDS = ("part_replace_scene", "part_replace_audio", "part_caption", "part_transition")


class PartError(RuntimeError):
    pass


def _overl(a0, a1, b0, b1) -> bool:
    return min(a1, b1) - max(a0, b0) > 1e-3


def dependencies(p: dict, kind: str, clip: str | None = None, index: int | None = None, t0=None, t1=None) -> dict:
    """Thành phần phụ thuộc của phần sẽ dựng lại (để biết cần tạo lại gì và vùng nào cần QC lại)."""
    if kind == "caption":
        it = p["captions"]["items"][int(index)]
        a, b = float(it["start"]), float(it["end"])
        return {"target": f"cap{index}", "range": [a, b], "regenerate": ["phụ đề"], "keep": "mọi clip hình / tiếng"}
    if kind == "range":
        a, b = float(t0), float(t1)
        clips = [c["id"] for t in p["tracks"] for c in t["clips"] if _overl(a, b, float(c["start"]), P.clip_end(c))]
        return {"target": f"{a:.2f}-{b:.2f}s", "range": [a, b], "clips": clips, "regenerate": ["bản xem trước vùng này"]}
    tr, c = P.find_clip(p, clip)
    a, b = float(c["start"]), P.clip_end(c)
    caps = [i for i, it in enumerate(p["captions"]["items"]) if _overl(a, b, float(it["start"]), float(it["end"]))]
    over = [x["id"] for t in p["tracks"] for x in t["clips"] if x["id"] != c["id"] and _overl(a, b, float(x["start"]), P.clip_end(x))]
    nxt = None
    if tr["kind"] == "video":
        cs = sorted(tr["clips"], key=lambda x: float(x["start"]))
        i = next(k for k, x in enumerate(cs) if x["id"] == c["id"])
        nxt = cs[i + 1]["id"] if i + 1 < len(cs) and (cs[i + 1].get("trans_in") or {}).get("kind") else None
    regen = {"scene": ["hình cảnh này (giữ vị trí, thời lượng, hiệu ứng, màu)"],
             "tts": ["giọng câu này", "phụ đề trong khoảng của câu (nếu đổi lời)"],
             "music": ["đoạn nhạc này (giữ âm lượng, fade, né lời)"],
             "transition": ["chuyển cảnh vào clip này"]}.get(kind, [])
    return {"target": c["id"], "track": tr["id"], "range": [a, b], "captions": caps, "overlapping": over,
            "next_transition": nxt, "regenerate": regen,
            "keep": "mọi clip khác giữ nguyên (kể cả cảnh đã duyệt)"}


def slice_range(p: dict, t0: float, t1: float) -> dict:
    """Bản sao dự án chỉ còn [t0, t1), dời về 0 (để dựng xem trước một vùng). Ken Burns bắt đầu lại từ đầu đoạn."""
    q = P.deep(p)
    for tr in q["tracks"]:
        keep = []
        for c in tr["clips"]:
            s, e = float(c["start"]), P.clip_end(c)
            if not _overl(t0, t1, s, e):
                continue
            if "src_in" in c and c.get("kind") != "text":
                sp = float(c.get("speed", 1.0))
                cut_a = max(0.0, t0 - s)
                cut_b = max(0.0, e - t1)
                c["src_in"] = float(c["src_in"]) + cut_a * sp
                c["src_out"] = float(c["src_out"]) - cut_b * sp
                if cut_a > 0:
                    c.pop("trans_in", None)
                    c["fade_in"] = 0.0
            else:
                d0 = max(s, t0)
                c["duration"] = min(e, t1) - d0
                s = d0
            c["start"] = max(0.0, max(s, t0) - t0)
            keep.append(c)
        tr["clips"] = keep
    items = []
    for it in q["captions"]["items"]:
        a, b = float(it["start"]), float(it["end"])
        if not _overl(t0, t1, a, b):
            continue
        n = dict(it, start=max(a, t0) - t0, end=min(b, t1) - t0)
        if it.get("words"):
            n["words"] = [dict(w, s=max(float(w["s"]), t0) - t0, e=min(float(w["e"]), t1) - t0) for w in it["words"]
                          if _overl(t0, t1, float(w["s"]), float(w["e"]))]
        items.append(n)
    q["captions"]["items"] = items
    return q


def run_on_copy(sess, cmd: str, args: dict) -> tuple[dict, dict]:
    """Chạy lệnh sửa trên BẢN SAO (không lưu) -> (dự án mới, kết quả)."""
    from .commands import REGISTRY, Ctx
    if cmd not in REGISTRY or REGISTRY[cmd].kind != "edit":
        raise PartError(f"Không phải lệnh sửa: {cmd}")
    work = P.deep(sess.load())
    ctx = Ctx(sess, work, "preview")
    res = REGISTRY[cmd].func(ctx, **REGISTRY[cmd].clean(args))
    errs = P.check_overlaps(work)
    if errs:
        raise PartError("Thay đổi gây chồng clip: " + "; ".join(errs))
    return work, res


def preview(sess, cmd: str, args: dict, pad: float = 1.0, out: Path | None = None, render: bool = True) -> dict:
    """Xem trước TRƯỚC KHI ÁP DỤNG: dự án sau thay đổi (bản sao) + video xem trước vùng ảnh hưởng (nháp)."""
    from .qc.autofix import diff
    before = sess.load()
    after, res = run_on_copy(sess, cmd, args)
    d = diff(before, after)
    rng = res.get("range") if isinstance(res, dict) else None
    if not rng:
        rng = [0.0, P.timeline_duration(after)]
    a, b = max(0.0, float(rng[0]) - pad), min(P.timeline_duration(after), float(rng[1]) + pad)
    vid = None
    if render and b > a:
        from .render import render as _render
        out = Path(out) if out else Path(tempfile.mkdtemp(prefix="klacut_part_")) / "xem_truoc_phan.mp4"
        _render(slice_range(after, a, b), out, draft=True)
        vid = str(out)
    changed = sorted({x["what"].split(".")[0] for x in d})
    return {"diff": d, "changed": changed, "range": [round(a, 3), round(b, 3)], "preview": vid, "result": res}


def apply(sess, cmd: str, args: dict, *, actor: str = "user", recheck: bool = True, save_version: bool = True) -> dict:
    from . import versions as V
    from .qc import engine
    from .qc.autofix import diff
    before = sess.load()
    ver = V.save(sess, f"Trước khi dựng lại phần ({cmd})", kind="before_rebuild", thumb=False) if save_version else None
    res = sess.execute(cmd, args, actor=actor)
    after = sess.load()
    d = diff(before, after)
    rng = res.get("range") or [0.0, P.timeline_duration(after)]
    rep = None
    if recheck:
        rep = engine.run(after, sess.dir, scope={"t0": max(0.0, float(rng[0]) - 0.5), "t1": float(rng[1]) + 0.5},
                         target="qc_lai_phan_dung_lai")
        engine.save(sess.dir, rep, stem=f"qc_phan_{after.get('revision')}")
    return {"revision": res.get("revision"), "diff": d, "version_before": ver["id"] if ver else None, "result": res,
            "recheck": None if rep is None else {"overall": rep["overall"], "overall_label": rep["overall_label"],
                                                  "counts": rep["counts"], "scope": rep["scope"]}}


def synth_line(text: str, engine_id: str, out_dir: Path, voice=None, seed=None, model_id=None, progress=None,
               cancelled=None) -> dict:
    """Tạo lại MỘT câu giọng. Engine trả phí -> hỏi duyệt mới qua cổng chi phí (không tự đồng ý)."""
    from . import tts_hub as H
    eng = H.engine(engine_id)
    params = {"seed": seed} if seed is not None else {}
    txt = H.text_for(engine_id, text, True)
    if getattr(eng, "paid", False):
        from .ai_hub import cost
        params.update(confirm_paid=True, model_id=model_id)
        with cost.ensure(cost.PaidTask(engine_id, model_id or "?", "Tạo lại 1 câu giọng (dựng lại từng phần)",
                                       f"1 câu ({len(txt)} ký tự), không gửi video", f"{len(txt)} ký tự", max_requests=1)):
            return eng.synthesize(txt, out_dir, voice, params, progress=progress, cancelled=cancelled)
    from . import gpu_guard as G
    from .quickedit.script import _tts_need
    with G.slot("tts", need_mb=_tts_need(engine_id), progress=progress, cancel=cancelled):
        return eng.synthesize(txt, out_dir, voice, params, progress=progress, cancelled=cancelled)
