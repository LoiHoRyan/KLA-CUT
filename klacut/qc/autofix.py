"""Safe Auto-Fix: chỉ sửa lỗi XÁC ĐỊNH ĐƯỢC, AN TOÀN và HOÀN TÁC ĐƯỢC.

Được tự sửa (safe=True): lấp khoảng trống kỹ thuật ≤ 0,1 s bằng kéo dài clip trước, rút chuyển cảnh dài hơn clip,
tách dòng phụ đề tràn theo mốc từ (giữ nguyên lời), chỉnh mốc phụ đề theo timestamp đã có, xóa dòng phụ đề RỖNG,
relink khi tìm đúng 1 file khớp, chỉnh âm lượng clip trong ±6 dB, bật chuẩn hóa âm lượng -14 LUFS.
Cần duyệt (safe=False): tắt tiếng clip, cắt điểm ra, dời khung reframe, giảm nhạc nền, thu nhỏ chữ…
KHÔNG BAO GIỜ: đổi lời thoại, xóa cảnh, thay video nguồn, đổi logo/slogan, gọi Cloud, sửa dự án gốc đã duyệt.

Áp dụng = MỘT lệnh `qc_fix` (một bước Undo của dự án) + snapshot file trước khi sửa + diff trước/sau + QC lại phần sửa.
"""
from __future__ import annotations

import json
import shutil
import time
from pathlib import Path

from .. import project as P

SAFE_OPS = {"clamp_captions_end", "fill_gap", "shorten_transition", "split_caption", "retime_caption", "clamp_caption", "remove_empty_caption",
            "relink", "gain_clip", "set_loudness"}
APPROVAL_OPS = {"mute_clip", "clamp_src_out", "reframe_focus", "shrink_text"}
FORBIDDEN = ("đổi lời thoại", "xóa cảnh", "thay video nguồn", "đổi thương hiệu", "gọi Cloud")


class FixError(RuntimeError):
    pass


def proposals(rep: dict) -> list[dict]:
    """Các phương án sửa từ báo cáo (chỉ phát hiện còn mở và có autofix)."""
    out = []
    for f in rep.get("findings", []):
        af = f.get("autofix")
        if not af or f.get("status") != "open":
            continue
        op = af.get("op")
        if op not in SAFE_OPS | APPROVAL_OPS:
            continue
        safe = bool(af.get("safe")) and op in SAFE_OPS
        if f["severity"] == "BLOCKER" and op != "relink":
            safe = False                                   # lỗi nghiêm trọng: luôn hiện phương án và xin duyệt
        out.append({"finding": f["id"], "qc": f["qc"], "severity": f["severity"], "title": f["title"],
                    "t0": f["t0"], "t1": f["t1"], "op": {**af, "t0": f["t0"]}, "safe": safe,
                    "needs_approval": not safe, "fix": f.get("fix", "")})
    return out


# ------------------------------------------------------------------ thao tác trên dự án (gọi trong lệnh qc_fix)
def _caption(p, op):
    items = p["captions"]["items"]
    i = int(op["index"])
    if i >= len(items):
        raise FixError(f"Không còn dòng phụ đề {i}")
    it = items[i]
    t0 = op.get("t0")
    if t0 is not None and not (float(it["start"]) - 0.05 <= float(t0) <= float(it["end"]) + 0.05):
        raise FixError(f"Dòng phụ đề {i} đã thay đổi kể từ lúc QC — chạy QC lại")
    return items, i, it


def apply_ops(p: dict, ops: list[dict]) -> list[str]:
    """Sửa dự án tại chỗ. Trả mô tả từng thao tác. Lỗi -> FixError (cả lệnh bị hủy, dự án không đổi)."""
    done = []
    cap_ops = sorted([o for o in ops if "index" in o], key=lambda o: -int(o["index"]))
    other = [o for o in ops if "index" not in o]
    for op in other + cap_ops:
        k = op["op"]
        if k == "fill_gap":
            _, c = P.find_clip(p, op["clip"])
            ext = float(op["extend"])
            if ext <= 0 or ext > 0.1 + 1e-6:
                raise FixError("Chỉ lấp khoảng trống kỹ thuật ≤ 0,1 s")
            m = p["media"].get(c["media"]) or {}
            new_out = float(c["src_out"]) + ext * float(c.get("speed", 1))
            if m.get("kind") != "image" and new_out > float(m.get("duration") or 0) + 1e-3:
                raise FixError("Nguồn không đủ khung để kéo dài")
            c["src_out"] = round(new_out, 4)
            done.append(f"Lấp khoảng trống {ext:.3f}s: kéo dài clip {c['id']}")
        elif k == "shorten_transition":
            _, c = P.find_clip(p, op["clip"])
            tr = c.get("trans_in") or {}
            if not tr.get("kind"):
                raise FixError(f"Clip {c['id']} không còn chuyển cảnh")
            old = tr.get("duration")
            tr["duration"] = float(op["duration"])
            c["trans_in"] = tr
            done.append(f"Rút chuyển cảnh {tr['kind']} của {c['id']}: {old} → {tr['duration']:.2f}s")
        elif k == "clamp_captions_end":
            end = float(op["end"])
            items = p["captions"]["items"]
            n = 0
            for i in op.get("indices") or []:
                if i < len(items) and float(items[i]["end"]) > end:
                    it = items[i]
                    if float(it["start"]) >= end - 0.05:
                        raise FixError(f"Dòng phụ đề {i} bắt đầu sau khi hết hình — cần bạn quyết định")
                    it["end"] = end
                    if it.get("words"):
                        it["words"] = [w for w in it["words"] if float(w.get("s", 0)) < end]
                        for w in it["words"]:
                            w["e"] = min(float(w["e"]), end)
                    n += 1
            done.append(f"Kết thúc {n} dòng phụ đề tại {end:.2f}s (hết hình)")
        elif k == "relink":
            from .. import relink as RL
            m = p["media"].get(op["media"])
            if m is None:
                raise FixError(f"Không có media {op['media']}")
            ok, why = RL._matches(m, Path(op["path"]))
            if not ok:
                raise FixError(f"File không khớp: {why}")
            old = m.get("path")
            m["path"] = str(op["path"])
            done.append(f"Relink {op['media']}: {old} → {op['path']} ({why})")
        elif k == "gain_clip":
            _, c = P.find_clip(p, op["clip"])
            old = float(c.get("volume", 1.0))
            new = float(op["volume"])
            if not (0 <= new <= 2.0) or (old > 0 and not (0.49 <= new / old <= 2.01)):
                raise FixError("Âm lượng ngoài giới hạn an toàn (±6 dB, tối đa 2.0)")
            c["volume"] = round(new, 4)
            done.append(f"Âm lượng {c['id']}: {old:.2f} → {new:.2f}")
        elif k == "set_loudness":
            old = p["settings"].get("loudness")
            p["settings"]["loudness"] = float(op.get("lufs", -14.0))
            done.append(f"Chuẩn hóa âm lượng dự án: {old} → {p['settings']['loudness']} LUFS")
        elif k == "mute_clip":
            _, c = P.find_clip(p, op["clip"])
            c["mute"] = True
            done.append(f"Tắt tiếng clip {c['id']}")
        elif k == "clamp_src_out":
            _, c = P.find_clip(p, op["clip"])
            old = c["src_out"]
            c["src_out"] = float(op["src_out"])
            done.append(f"Điểm ra {c['id']}: {old} → {c['src_out']}")
        elif k == "reframe_focus":
            _, c = P.find_clip(p, op["clip"])
            old = (c.get("focus_x", 0.5), c.get("focus_y", 0.5))
            c["focus_x"], c["focus_y"] = float(op["focus_x"]), float(op["focus_y"])
            done.append(f"Khung {c['id']}: tâm {old} → ({c['focus_x']:.2f}, {c['focus_y']:.2f})")
        elif k == "shrink_text":
            _, c = P.find_clip(p, op["clip"])
            st = c.setdefault("style", {})
            old = st.get("size", 72)
            st["size"] = max(12, int(round(float(old) * float(op.get("factor", 0.85)))))
            done.append(f"Cỡ chữ {c['id']}: {old} → {st['size']}")
        elif k == "split_caption":
            items, i, it = _caption(p, op)
            words = it.get("words") or []
            if len(words) < 2:
                raise FixError("Dòng phụ đề không có mốc từng từ — không tách an toàn được")
            joined = " ".join(str(w.get("w", "")).strip() for w in words).split()
            if joined != str(it.get("text", "")).split():
                raise FixError("Lời dòng phụ đề khác chuỗi từ có mốc — không tách (tránh đổi lời)")
            kx = len(words) // 2
            a, b = words[:kx], words[kx:]
            first = {**it, "text": " ".join(w["w"] for w in a), "words": a, "end": float(a[-1]["e"])}
            second = {**it, "text": " ".join(w["w"] for w in b), "words": b, "start": float(b[0]["s"])}
            if first["end"] <= float(first["start"]) or float(second["end"]) <= second["start"]:
                raise FixError("Mốc từ không hợp lệ — không tách")
            items[i:i + 1] = [first, second]
            done.append(f"Tách dòng phụ đề {i} thành 2 dòng (giữ nguyên {len(words)} từ)")
        elif k in ("retime_caption", "clamp_caption"):
            items, i, it = _caption(p, op)
            old = it["end"]
            it["end"] = float(op["end"])
            if it["end"] <= float(it["start"]):
                raise FixError("Mốc kết thúc không hợp lệ")
            if it.get("words"):
                it["words"] = [w for w in it["words"] if float(w.get("s", 0)) < it["end"]]
                for w in it["words"]:
                    w["e"] = min(float(w["e"]), it["end"])
            done.append(f"Mốc kết thúc phụ đề {i}: {old} → {it['end']:.2f}s")
        elif k == "remove_empty_caption":
            items, i, it = _caption(p, op)
            if str(it.get("text", "")).strip():
                raise FixError("Dòng phụ đề có chữ — không xóa")
            items.pop(i)
            done.append(f"Xóa dòng phụ đề rỗng {i}")
        else:
            raise FixError(f"Thao tác sửa không được phép: {k}")
    return done


def diff(before: dict, after: dict) -> list[dict]:
    """Diff trước/sau theo clip / phụ đề / cài đặt / media (dễ đọc)."""
    out = []

    def clips(p):
        return {c["id"]: (t["id"], c) for t in p["tracks"] for c in t["clips"]}

    cb, ca = clips(before), clips(after)
    for cid in sorted(set(cb) | set(ca)):
        if cid not in ca:
            out.append({"what": f"clip {cid}", "change": "đã xóa"})
        elif cid not in cb:
            out.append({"what": f"clip {cid}", "change": "thêm mới"})
        else:
            a, b = cb[cid][1], ca[cid][1]
            for k in sorted(set(a) | set(b)):
                if a.get(k) != b.get(k):
                    out.append({"what": f"clip {cid}.{k}", "before": a.get(k), "after": b.get(k)})
    for k in sorted(set(before["settings"]) | set(after["settings"])):
        if before["settings"].get(k) != after["settings"].get(k):
            out.append({"what": f"settings.{k}", "before": before["settings"].get(k), "after": after["settings"].get(k)})
    for mid in sorted(set(before["media"]) | set(after["media"])):
        a, b = before["media"].get(mid) or {}, after["media"].get(mid) or {}
        if a.get("path") != b.get("path"):
            out.append({"what": f"media {mid}.path", "before": a.get("path"), "after": b.get("path")})
    ib, ia = before["captions"]["items"], after["captions"]["items"]
    if ib != ia:
        out.append({"what": "phụ đề", "before": f"{len(ib)} dòng", "after": f"{len(ia)} dòng",
                    "lines": [{"start": i.get("start"), "end": i.get("end"), "text": i.get("text")} for i in ia
                              if i not in ib][:20]})
    return out


def scope_of(props: list[dict], pad: float = 1.0) -> dict:
    ts = [(x["t0"], x["t1"] if x["t1"] is not None else x["t0"]) for x in props if x.get("t0") is not None]
    clips = sorted({a for x in props for a in (x["op"].get("affects") or [])})
    if not ts:
        return {"clips": clips}
    return {"t0": max(0.0, min(a for a, _ in ts) - pad), "t1": max(b for _, b in ts) + pad, "clips": clips}


def apply(sess, rep: dict, *, finding_ids: list | None = None, approved: list | None = None, actor: str = "qc",
          requalify=None) -> dict:
    """Áp dụng sửa. finding_ids=None -> mọi phương án AN TOÀN. Phương án cần duyệt chỉ chạy khi id có trong approved.
    Trả {applied, skipped, snapshot, diff, revision, recheck}."""
    from . import engine
    props = proposals(rep)
    approved = set(approved or [])
    chosen, skipped = [], []
    for x in props:
        if finding_ids is not None and x["finding"] not in finding_ids:
            continue
        if x["needs_approval"] and x["finding"] not in approved:
            skipped.append({**x, "reason": "cần bạn duyệt"})
            continue
        chosen.append(x)
    if not chosen:
        return {"applied": [], "skipped": skipped, "diff": [], "snapshot": None, "revision": None, "recheck": None}
    before = sess.load()
    if before.get("revision") != rep.get("revision") and rep.get("revision") is not None:
        raise FixError(f"Dự án đã thay đổi sau lần QC (bản {rep.get('revision')} → {before.get('revision')}) — chạy QC lại")
    snap_dir = engine.qc_dir(sess.dir) / "snapshots"
    snap_dir.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d_%H%M%S")
    snap = snap_dir / f"{stamp}_truoc_sua_qc_rev{before.get('revision')}.json"
    shutil.copy2(sess.path, snap)
    res = sess.execute("qc_fix", {"ops": [x["op"] for x in chosen],
                                  "label": f"Auto QC sửa {len(chosen)} lỗi"}, actor=actor)
    after = sess.load()
    d = diff(before, after)
    sc = scope_of(chosen)
    recheck = engine.run(after, sess.dir, scope=sc, target="qc_lai_phan_sua",
                             render_draft=bool(requalify) and any(x["op"]["op"] in ("gain_clip", "set_loudness",
                                                                                   "reframe_focus") for x in chosen))
    log = {"time": stamp, "snapshot": str(snap), "revision_before": before.get("revision"),
           "revision_after": after.get("revision"), "applied": [{"finding": x["finding"], "op": x["op"]} for x in chosen],
           "steps": res.get("steps"), "diff": d,
           "recheck": {"overall": recheck["overall"], "counts": recheck["counts"],
                                                     "scope": sc}}
    with (engine.qc_dir(sess.dir) / "autofix_log.jsonl").open("a", encoding="utf-8") as f:
        f.write(json.dumps(log, ensure_ascii=False) + "\n")
    st = engine.load_state(sess.dir)
    for x in chosen:
        still = any(f["id"] == x["finding"] for f in recheck["findings"])
        if not still:
            st.setdefault("marks", {})[x["finding"]] = {"status": "fixed", "note": f"Auto QC rev {after.get('revision')}",
                                                         "time": stamp}
    engine._atomic(engine.qc_dir(sess.dir) / "state.json", json.dumps(st, ensure_ascii=False, indent=2))
    return {"applied": chosen, "skipped": skipped, "snapshot": str(snap), "diff": d, "revision": after.get("revision"),
            "steps": res.get("steps"), "recheck": recheck}
