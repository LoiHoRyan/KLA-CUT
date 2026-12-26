"""Chọn khoảnh khắc và lập EDL từ kết quả phân tích thật (SceneSelectionEngine, Mốc 2).

Quy tắc:
- Chỉ dùng đoạn ứng viên do analyze.py đo được (điểm chất lượng thật), không dùng dữ liệu mẫu.
- Lấy luân phiên giữa các nguồn để bản nháp có nhiều cảnh từ nhiều video; bỏ đoạn quá giống đoạn đã chọn.
- Cảnh điểm thấp (< 0.35) chỉ dùng khi thiếu tư liệu; cảnh đứng hình không bị loại thẳng (chỉ hạ điểm).
- Thứ tự: theo thứ tự nguồn rồi thời gian (kể chuyện tuần tự). Chế độ "Dựng theo mẫu": cảnh mạnh nhất lên đầu (hook).
- Thời lượng: tự đặt -> khớp đúng; AI đề xuất -> theo lượng tư liệu tốt (15–60 s).
Mốc 3: "Dựng theo lời thoại" (và AI AUTOEDIT SMART KLACUT khi có lời thoại) -> plan_script: hình phủ đúng độ dài lời
đọc, mỗi câu chọn cảnh khớp nội dung (tìm theo mô tả AI / tag / lời thoại) + chất lượng đo được; câu dài chia nhiều cảnh.
"""
from __future__ import annotations

import numpy as np

from .edl import EDL, EDLEntry

LOW = 0.35
SIMILAR = 0.035          # khoảng cách ảnh nhỏ (0..1) dưới mức này = quá giống


class PlanError(ValueError):
    pass


def auto_duration(n_sources: int, n_good: int) -> float:
    """~2 cảnh 3.5 s mỗi nguồn, không vượt số đoạn tốt; 15–60 s."""
    return float(np.clip(min(n_sources * 7.0, max(n_good, 1) * 3.5), 15.0, 60.0))


def _dist(a, b) -> float:
    if not a or not b or len(a) != len(b):
        return 1.0
    return float(np.mean(np.abs(np.asarray(a) - np.asarray(b))))


def _reason(src_name: str, seg: dict, idx: int, total: int, info: dict | None = None) -> str:
    parts = ", ".join(seg["good"]) if seg["good"] else "dùng để đủ thời lượng"
    if seg["bad"]:
        parts += " — lưu ý: " + ", ".join(seg["bad"])
    out = f"Điểm {seg['score']:.2f}: {parts} · đoạn {idx + 1}/{total} của {src_name}"
    info = info or {}
    extra = []
    if info.get("mo_ta"):
        extra.append(info["mo_ta"])
    if info.get("role"):
        extra.append(info["role"] + (" có thoại" if info.get("talking") else ""))
    if info.get("take_group"):
        extra.append(f"take tốt nhất nhóm {info['take_group']}" if info.get("best_take")
                     else f"take phụ nhóm {info['take_group']}")
    if "rung" in seg["bad"] and info.get("slowmo"):
        extra.append(f"hơi rung — nên làm chậm ≤{int(info.get('slowmo_max', 0.5) * 100)}%")
    if info.get("tilt") is not None:
        extra.append(f"nghiêng — gợi ý xoay {info['tilt']:+.1f}°")
    return out + ("\n" + " · ".join(extra) if extra else "")


def _adjust(seg: dict, info: dict | None) -> dict:
    """Điểm chọn = chất lượng đo được, chỉnh theo hiểu biết nội dung (quét chuyên sâu)."""
    if not info:
        return seg
    g = dict(seg)
    k = 1.0
    if info.get("take_group") and not info.get("best_take"):
        k *= 0.6                                    # nhóm take quay liền nhau: ưu tiên take tốt nhất
    if info.get("tilt") is not None:
        k *= 0.95
    if info.get("mo_ta") or info.get("tags"):
        k *= 1.05                                   # đã hiểu nội dung -> tin cậy hơn
    g["score"] = round(min(1.0, seg["score"] * k), 3)
    return g


def plan(state: dict, analyses: dict) -> tuple[EDL, dict]:
    """Lập EDL mới (không sửa state). Trả về (EDL, báo cáo). Dùng state["content"] (quét chuyên sâu) nếu có."""
    content = state.get("content") or {}
    mode = state.get("mode")
    if mode is None:
        raise PlanError("Chưa chọn kiểu dựng (bước 2)")
    from . import script as SC
    if mode == "script" or (SC.wants(state) and SC.is_prepared(state)):
        return plan_script(state, analyses)
    if style_plan(state).get("pacing"):
        return plan_styled(state, analyses)
    cfg = state["config"]
    srcs = [s for s in state["sources"] if s["id"] in analyses and s["status"] == "ok"
            and s["kind"] in ("video", "image")]
    if not srcs:
        raise PlanError("Chưa có video / ảnh dùng được đã phân tích")
    per = {}
    for s in srcs:
        segs = sorted((_adjust(g, content.get(s["id"])) for g in analyses[s["id"]].get("segments", [])
                       if g["score"] > 0.05 and "cảnh đen" not in g["bad"]),         # cảnh đen: không bao giờ dùng
                      key=lambda g: -g["score"])
        per[s["id"]] = segs
    n_good = sum(1 for v in per.values() for g in v if g["score"] >= LOW)
    target = float(cfg["duration"]) if cfg.get("duration_mode") == "manual" else auto_duration(len(srcs), n_good)

    chosen, total = [], 0.0
    order = [s["id"] for s in srcs]
    ptr = {k: 0 for k in order}
    for allow_low in (False, True):
        progress = True
        while total < target - 0.05 and progress:
            progress = False
            for sid in order:
                if total >= target - 0.05:
                    break
                segs = per[sid]
                while ptr[sid] < len(segs):
                    g = segs[ptr[sid]]
                    ptr[sid] += 1
                    if g["score"] < LOW and not allow_low:
                        ptr[sid] -= 1          # để vòng sau (cho phép điểm thấp) xét lại
                        break
                    if any(_dist(g["sig"], c[1]["sig"]) < SIMILAR for c in chosen):
                        continue
                    chosen.append((sid, g))
                    total += g["end"] - g["start"]
                    progress = True
                    break
        if total >= target - 0.05:
            break                      # đủ thời lượng: không cần dùng đoạn điểm thấp
    if not chosen:
        raise PlanError("Không chọn được cảnh nào (tư liệu lỗi / quá ngắn)")
    # thứ tự kể chuyện
    pos = {sid: i for i, sid in enumerate(order)}
    chosen.sort(key=lambda c: (pos[c[0]], c[1]["start"]))
    if mode == "template" and len(chosen) > 1:
        best = max(range(len(chosen)), key=lambda i: chosen[i][1]["score"])
        chosen.insert(0, chosen.pop(best))
    # khớp thời lượng: cắt bớt cảnh cuối (không dưới 1 s) hoặc kéo dài trong giới hạn nguồn
    by_id = {s["id"]: s for s in srcs}
    lens = [g["end"] - g["start"] for _, g in chosen]
    diff = target - sum(lens)
    if cfg.get("duration_mode") == "manual" and abs(diff) > 0.05:
        for i in range(len(chosen) - 1, -1, -1):
            sid, g = chosen[i]
            s = by_id[sid]
            if diff < 0:
                cut = min(-diff, lens[i] - 1.0)
                lens[i] -= cut
                diff += cut
            else:
                room = 30.0 if s["kind"] == "image" else float(s["duration"]) - g["end"]
                add = min(diff, max(room, 0.0), 2.5)
                lens[i] += add
                diff -= add
            if abs(diff) <= 0.05:
                break
    edl = EDL(counter=int((state.get("edl") or {}).get("counter", 0)))
    seen_count = {}
    t = 0.0
    for (sid, g), L in zip(chosen, lens):
        s = by_id[sid]
        a = 0.0 if s["kind"] == "image" else g["start"]
        e = EDLEntry(edl._new_id(), sid, s["path"], s["kind"], round(a, 3), round(a + L, 3), round(t, 3),
                     round(t + L, 3), "V1", quality=g["score"],
                     reason=_reason(s["name"], g, seen_count.get(sid, 0), len(per[sid]), content.get(sid)))
        seen_count[sid] = seen_count.get(sid, 0) + 1
        edl.entries.append(e)
        t = e.tl_out
    edl.relayout()
    report = {"target": round(target, 2), "duration": round(edl.total_duration(), 2), "scenes": len(edl.entries),
              "sources_used": len({e.asset_id for e in edl.entries}), "sources": len(srcs),
              "low_quality_used": sum(1 for e in edl.entries if (e.quality or 0) < LOW),
              "short_of_material": edl.total_duration() < target - 0.5}
    return edl, report


def candidates_for(analyses: dict, sources: list, exclude_sig=None, limit: int = 40) -> list:
    """Đoạn thay thế cho một cảnh: mọi đoạn ứng viên, điểm cao trước. Dùng cho 'Thay cảnh'."""
    out = []
    names = {s["id"]: s for s in sources if s["status"] == "ok"}
    for sid, r in analyses.items():
        if sid not in names:
            continue
        for g in r.get("segments", []):
            if exclude_sig is not None and _dist(g["sig"], exclude_sig) < 1e-6:
                continue
            out.append({"source": sid, "name": names[sid]["name"], "kind": names[sid]["kind"], "start": g["start"],
                        "end": g["end"], "score": g["score"], "good": g["good"], "bad": g["bad"]})
    out.sort(key=lambda c: -c["score"])
    return out[:limit]


# ============================================================================ Mốc 3 – dựng theo lời thoại
SHOT_MAX = 4.5           # câu dài hơn -> chia nhiều cảnh (nhịp hình)
SHOT_MIN = 1.2


def _windows(segs: list, total: float) -> list:
    """Khoảng hình cho từng câu: [đầu câu, đầu câu sau) — câu đầu từ 0, câu cuối tới hết lời + đuôi."""
    out = []
    for i, g in enumerate(segs):
        a = 0.0 if i == 0 else float(g["start"])
        b = float(segs[i + 1]["start"]) if i + 1 < len(segs) else total
        if b - a > 0.05:
            out.append((g, a, b))
    return out


def style_plan(state: dict) -> dict:
    """Phần 'plan' của Style Preset đang áp (Mốc 4) — rỗng nếu chưa áp phong cách."""
    return ((state.get("style") or {}).get("plan") or {})


def shot_lengths(pacing: dict, n: int) -> list:
    """Độ dài cảnh theo phong cách: trung vị x mẫu nhịp (xen kẽ dài/ngắn của video mẫu), kẹp [min, max]."""
    t = float(pacing.get("target_shot") or 2.5)
    lo = float(pacing.get("shot_min") or max(0.4, t * 0.5))
    hi = float(pacing.get("shot_max") or t * 2.0)
    lo, hi = min(lo, t), max(hi, t)
    pat = pacing.get("pattern") or []
    out = []
    for k in range(n):
        f = pat[k % len(pat)] if (pacing.get("variation") == "xen_ke" and pat) else 1.0
        out.append(round(min(max(t * f, lo), hi), 3))
    return out


def _beats_of(path: str) -> list:
    from .. import beats as BT
    try:
        return BT.analyze(path, 0.0, None)["beats"]
    except Exception as e:                         # nhạc quá ngắn / không bắt được nhịp: không ép theo beat
        import sys
        print(f"[quick_edit] không bắt được beat nhạc: {e}", file=sys.stderr)
        return []


def snap_to_beats(lens: list, beats: list, lo: float) -> tuple[list, int]:
    """Dời điểm nối về phách gần nhất (≤ 40% độ dài cảnh), không để cảnh ngắn hơn lo. Trả (lens mới, số điểm khớp)."""
    if not beats:
        return lens, 0
    out, t, prev, hit = [], 0.0, 0.0, 0
    bt = sorted(beats)
    for L in lens:
        t += L
        b = min(bt, key=lambda x: abs(x - t))
        if abs(b - t) <= 0.4 * L and b - prev >= lo:
            out.append(round(b - prev, 3))
            prev = b
            t = b
            hit += 1
        else:
            out.append(round(t - prev, 3))
            prev = t
    return out, hit


def plan_styled(state: dict, analyses: dict) -> tuple[EDL, dict]:
    """Dựng theo Style Preset: độ dài từng cảnh theo nhịp của video mẫu (không theo cửa sổ phân tích cố định),
    luân phiên nguồn, cảnh mạnh nhất mở đầu nếu phong cách có hook, cắt theo beat nhạc nếu phong cách cắt theo beat."""
    sp = style_plan(state)
    pacing = sp["pacing"]
    content = state.get("content") or {}
    cfg = state["config"]
    srcs = [s for s in state["sources"] if s["id"] in analyses and s["status"] == "ok"
            and s["kind"] in ("video", "image")]
    if not srcs:
        raise PlanError("Chưa có video / ảnh dùng được đã phân tích")
    by_id = {s["id"]: s for s in srcs}
    per = {s["id"]: sorted((_adjust(g, content.get(s["id"])) for g in analyses[s["id"]].get("segments", [])
                            if g["score"] > 0.05 and "cảnh đen" not in g["bad"]), key=lambda g: -g["score"])
           for s in srcs}
    n_good = sum(1 for v in per.values() for g in v if g["score"] >= LOW)
    target = float(cfg["duration"]) if cfg.get("duration_mode") == "manual" else auto_duration(len(srcs), n_good)
    est_n = max(1, int(target / max(float(pacing.get("target_shot") or 2.5), 0.4)) + 4)
    want = shot_lengths(pacing, est_n * 2)
    order = [s["id"] for s in srcs]
    ptr = {k: 0 for k in order}
    chosen, total, k = [], 0.0, 0
    stalled = 0
    while total < target - 0.05 and stalled < len(order) * 2:
        progressed = False
        for sid in order:
            if total >= target - 0.05:
                break
            segs = per[sid]
            L = want[k % len(want)]
            while ptr[sid] < len(segs):
                g = segs[ptr[sid]]
                ptr[sid] += 1
                if any(c[0] == sid and abs(c[1]["start"] - g["start"]) < 0.5 for c in chosen):
                    continue
                if any(_dist(g["sig"], c[1]["sig"]) < SIMILAR * 0.6 for c in chosen if c[0] != sid):
                    continue
                s = by_id[sid]
                room = 1e9 if s["kind"] == "image" else float(s["duration"]) - g["start"]
                if room < min(L, float(pacing.get("shot_min") or 0.4)):
                    continue
                Lk = min(L, room, target - total + 0.5)
                chosen.append((sid, g, round(Lk, 3)))
                total += Lk
                k += 1
                progressed = True
                break
        stalled = 0 if progressed else stalled + 1
        if not progressed:
            for sid in order:                       # hết đoạn mới: cho phép dùng lại nguồn từ đầu (vị trí khác)
                ptr[sid] = 0 if ptr[sid] >= len(per[sid]) and per[sid] else ptr[sid]
            if stalled >= len(order) * 2:
                break
    if not chosen:
        raise PlanError("Không chọn được cảnh nào (tư liệu lỗi / quá ngắn)")
    struct = sp.get("structure") or {}
    if struct.get("hook_first") and len(chosen) > 1:
        best = max(range(len(chosen)), key=lambda i: chosen[i][1]["score"])
        chosen.insert(0, chosen.pop(best))
    lens = [c[2] for c in chosen]
    beat_hits = 0
    if sp.get("beat_sync") and cfg.get("music"):
        m = next((s for s in state["sources"] if s["id"] == cfg["music"]), None)
        if m:
            lens2, beat_hits = snap_to_beats(lens, _beats_of(m["path"]), float(pacing.get("shot_min") or 0.4))
            fixed = []
            for (sid, g, _), L in zip(chosen, lens2):
                s = by_id[sid]
                room = 1e9 if s["kind"] == "image" else float(s["duration"]) - g["start"]
                fixed.append(min(L, room))
            lens = fixed
    edl = EDL(counter=int((state.get("edl") or {}).get("counter", 0)))
    t = 0.0
    seen = {}
    for (sid, g, _), L in zip(chosen, lens):
        s = by_id[sid]
        a = 0.0 if s["kind"] == "image" else g["start"]
        why = (f"Phong cách '{(state.get('style') or {}).get('name', '')}': cảnh {L:.2f}s (mẫu {pacing.get('target_shot')}s) · "
               + _reason(s["name"], g, seen.get(sid, 0), len(per[sid]), content.get(sid)))
        e = EDLEntry(edl._new_id(), sid, s["path"], s["kind"], round(a, 3), round(a + L, 3), round(t, 3),
                     round(t + L, 3), "V1", quality=g["score"], reason=why)
        seen[sid] = seen.get(sid, 0) + 1
        edl.entries.append(e)
        t = e.tl_out
    edl.relayout()
    shots = [e.duration for e in edl.entries]
    report = {"target": round(target, 2), "duration": round(edl.total_duration(), 2), "scenes": len(edl.entries),
              "sources_used": len({e.asset_id for e in edl.entries}), "sources": len(srcs),
              "low_quality_used": sum(1 for e in edl.entries if (e.quality or 0) < LOW),
              "short_of_material": edl.total_duration() < target - 0.5, "style": (state.get("style") or {}).get("name"),
              "shot_median": round(float(np.median(shots)), 2), "style_target_shot": pacing.get("target_shot"),
              "beat_hits": beat_hits}
    return edl, report


def plan_script(state: dict, analyses: dict) -> tuple[EDL, dict]:
    from . import deep as DP
    from . import script as SC
    if not SC.is_prepared(state):
        raise PlanError("Chưa chuẩn bị lời thoại — nhập kịch bản / chọn file giọng ở bước 3 rồi bấm Dựng nháp")
    sc = state["script"]
    segs = sc["segments"]
    content = state.get("content") or {}
    srcs = [s for s in state["sources"] if s["id"] in analyses and s["status"] == "ok"
            and s["kind"] in ("video", "image")]
    if not srcs:
        raise PlanError("Chưa có video / ảnh dùng được đã phân tích")
    by_id = {s["id"]: s for s in srcs}
    per = {s["id"]: sorted((_adjust(g, content.get(s["id"])) for g in analyses[s["id"]].get("segments", [])
                            if g["score"] > 0.05 and "cảnh đen" not in g["bad"]), key=lambda g: -g["score"])
           for s in srcs}
    qual = {sid: (v[0]["score"] if v else 0.0) for sid, v in per.items()}
    total = round(SC.duration(state) + (SC.TAIL if sc.get("source") != "audio" else 0.0), 3)
    if sc.get("source") == "audio":
        total = max(total, float(segs[-1]["end"]) + 0.2) if segs else total
    used_n, used_seg = {}, set()
    edl = EDL(counter=int((state.get("edl") or {}).get("counter", 0)))
    rep_match, prev_sid = 0, None
    t = 0.0
    pac = style_plan(state).get("pacing") or {}
    shot_max = float(pac["target_shot"]) * 1.3 if pac.get("target_shot") else SHOT_MAX
    shot_min = float(pac.get("shot_min") or SHOT_MIN) if pac else SHOT_MIN
    for g, a, b in _windows(segs, total):
        L = b - a
        n = max(1, int(-(-L // shot_max)))
        if n > 1 and L / n < shot_min:
            n = max(1, int(L // shot_min))
        q = g.get("query") or SC.keywords(g.get("text", ""))
        hits = {h["id"]: h for h in DP.search(content, srcs, q, limit=60)} if q else {}
        top = max((h["score"] for h in hits.values()), default=0.0)
        remain = L
        for k in range(n):
            want = remain if k == n - 1 else L / n
            best, best_v = None, -1e9
            for s in srcs:
                sid = s["id"]
                h = hits.get(sid)
                rel = (h["score"] / top) * (1.0 if h["full"] else 0.6) if h and top > 0 else 0.0
                v = 0.6 * rel + 0.4 * qual[sid] - 0.18 * used_n.get(sid, 0) - (0.5 if sid == prev_sid else 0.0)
                if s["kind"] == "video" and float(s.get("duration") or 0) < min(want, 1.0):
                    continue
                if v > best_v:
                    best, best_v = s, v
            if best is None:
                raise PlanError("Không có video / ảnh đủ dài cho câu " + g["id"])
            sid = best["id"]
            h = hits.get(sid)
            if best["kind"] == "image":
                a_in, dur_take = 0.0, want
                sc_q = qual[sid]
                good = "ảnh"
            else:
                sd = float(best.get("duration") or 0)
                cand = [x for x in per[sid] if (sid, x["start"]) not in used_seg] or per[sid]
                pick = cand[0] if cand else {"start": 0.0, "score": 0.3, "good": [], "bad": []}
                used_seg.add((sid, pick["start"]))
                a_in = max(0.0, min(float(pick["start"]), sd - want))
                dur_take = min(want, sd - a_in)
                sc_q = float(pick["score"])
                good = ", ".join(pick.get("good") or []) or "đủ dùng"
            if h:
                rep_match += 1
                why = f"Câu {g['id']}: khớp “{', '.join(h['matched'])}”" + (f" — {h['mo_ta'][:80]}" if h.get("mo_ta") else "")
            else:
                why = f"Câu {g['id']}: chưa tìm được cảnh khớp lời — chọn cảnh chất lượng cao ({good})"
            why += f"\nLời: {g.get('caption') or g.get('text')}"[:400]
            e = EDLEntry(edl._new_id(), sid, best["path"], best["kind"], round(a_in, 3), round(a_in + dur_take, 3),
                         round(t, 3), round(t + dur_take, 3), "V1", reason=why, quality=round(min(1.0, sc_q), 3),
                         script_link=g["id"])
            edl.entries.append(e)
            t = e.tl_out
            remain -= dur_take
            used_n[sid] = used_n.get(sid, 0) + 1
            prev_sid = sid
        if remain > 0.05:                         # nguồn ngắn: lấy thêm cảnh khác cho hết câu
            s2 = max((s for s in srcs if s["id"] != prev_sid), key=lambda s: qual[s["id"]] - 0.18 * used_n.get(s["id"], 0),
                     default=None)
            if s2 is not None:
                d2 = remain if s2["kind"] == "image" else min(remain, float(s2.get("duration") or 0))
                if d2 >= 0.1:
                    e = EDLEntry(edl._new_id(), s2["id"], s2["path"], s2["kind"], 0.0, round(d2, 3), round(t, 3),
                                 round(t + d2, 3), "V1", reason=f"Câu {g['id']}: thêm cảnh cho đủ thời lượng câu",
                                 quality=round(min(1.0, qual[s2["id"]]), 3), script_link=g["id"])
                    edl.entries.append(e)
                    t = e.tl_out
    edl.relayout()
    report = {"target": round(total, 2), "duration": round(edl.total_duration(), 2), "scenes": len(edl.entries),
              "sources_used": len({e.asset_id for e in edl.entries}), "sources": len(srcs),
              "low_quality_used": sum(1 for e in edl.entries if (e.quality or 0) < LOW),
              "short_of_material": edl.total_duration() < total - 0.5, "segments": len(segs),
              "matched_shots": rep_match, "voice": sc.get("source"), "voice_duration": SC.duration(state)}
    return edl, report
