"""Đánh giá chất lượng bản thu theo 4 mặt riêng + mức độ nghiêm trọng, chấm điểm xếp hạng, hướng dẫn micro, chuẩn hóa xuất.

Bốn mặt (hiển thị riêng):
  noise      Tiếng nền       — SNR (giọng so với nền) và mức nền tuyệt đối
  level      Âm lượng giọng  — mức giọng, đỉnh, vỡ tiếng
  stability  Độ ổn định      — dao động âm lượng TRONG câu + lệch so với bộ dữ liệu đã duyệt
  transcript Độ chính xác lời — CER Whisper so với kịch bản (sau khi đổi số sang chữ)

Mức độ: good (tốt) · ok (đạt) · minor (chấp nhận được) · major (nghiêm trọng — nên thu lại) · fail (không dùng được)
Chỉ 'fail' chặn duyệt (trừ khi ghi lý do). 'major' được duyệt nhưng phải xác nhận. 'minor' là chấp nhận được.

Ngưỡng hiệu chỉnh trên giọng đọc thật: dao động âm lượng 400 ms của giọng đọc bình thường ≈ 2–4 dB; câu đọc hạ giọng
cuối câu tự nhiên tới ~5–7 dB. Âm lượng NHỎ mà nền sạch không làm hỏng dữ liệu (16-bit còn dư ~50 dB) — xuất sẽ chuẩn hóa.
"""
from __future__ import annotations

import math

import numpy as np

GRADES = ("good", "ok", "minor", "major", "fail")
GRADE_LABELS = {"good": "Tốt", "ok": "Đạt", "minor": "Chấp nhận được", "major": "Nghiêm trọng", "fail": "Không đạt",
                "unknown": "Chưa kiểm tra", "info": "Ghi chú"}
RESULT_LABELS = {"pass": "Đạt", "minor": "Chấp nhận được", "major": "Nghiêm trọng", "fail": "KHÔNG ĐẠT"}
ASPECTS = {"noise": "Tiếng nền", "level": "Âm lượng giọng", "stability": "Độ ổn định âm lượng",
           "transcript": "Độ chính xác lời"}
SEV = {g: i for i, g in enumerate(GRADES)}

T = {
    # tiếng nền (SNR dB)
    "snr_good": 35.0, "snr_ok": 30.0, "snr_minor": 25.0, "snr_major": 20.0,
    # âm lượng giọng (dBFS, mức trung vị khung có tiếng)
    "lvl_low_minor": -34.0, "lvl_low_major": -45.0, "lvl_high_minor": -14.0,
    "peak_hot": -1.0, "clip_fail_ratio": 0.001, "clip_major_samples": 5,
    # ổn định
    "stab_good": 4.0, "stab_ok": 5.5, "stab_minor": 8.0, "drift_minor": 8.0,
    "dev_ok": 3.0, "dev_minor": 6.0, "dev_major": 10.0,
    # lời
    "cer_good": 0.02, "cer_ok": 0.05, "cer_fail": 0.15,
    # khác
    "min_dur": 1.0, "max_dur": 20.0, "pause_minor": 1.5, "pause_major": 3.0, "rate_min": 2.5, "rate_max": 7.5,
    "dc": 0.02, "edge": 1.0,
}
TARGET_PEAK = -6.0          # đỉnh khuyến nghị khi chỉnh gain
EXPORT_TARGET_LEVEL = -24.0  # mức giọng sau chuẩn hóa xuất
EXPORT_PEAK_CEIL = -1.0


def _worst(*gs: str) -> str:
    gs = [g for g in gs if g in SEV]
    return max(gs, key=lambda g: SEV[g]) if gs else "good"


# ---------------------------------------------------------------- đo thêm (gọi từ audio_qc.analyze)
def stability(e20: np.ndarray, active: np.ndarray) -> dict:
    """e20: dB theo khung 20 ms; active: khung có tiếng. Cửa sổ 400 ms có ≥ 50 % tiếng."""
    k = 20
    m = len(e20) // k
    if m < 3:
        return {"stability_db": None, "level_drift_db": None, "level_range_db": None}
    p = np.power(10.0, e20[: m * k] / 10.0).reshape(m, k).mean(1)          # công suất trung bình mỗi 400 ms
    w = 10 * np.log10(p + 1e-12)
    va = active[: m * k].reshape(m, k).mean(1)
    sel = w[va >= 0.5]
    if sel.size < 3:
        return {"stability_db": None, "level_drift_db": None, "level_range_db": None}
    h = sel.size // 2
    return {"stability_db": round(float(np.std(sel)), 2),
            "level_drift_db": round(float(np.median(sel[h:]) - np.median(sel[:h])), 2),
            "level_range_db": round(float(np.percentile(sel, 90) - np.percentile(sel, 10)), 2)}


# ---------------------------------------------------------------- tham chiếu bộ dữ liệu
def reference(takes: list[dict]) -> dict | None:
    """Trung vị của các bản đã DUYỆT (≥ 5); chưa đủ thì dùng mọi bản chưa bị loại (≥ 5)."""
    def med(ts):
        ts = [t for t in ts if t["metrics"]["speech_level_db"] > -100]
        if len(ts) < 5:
            return None
        g = lambda k: float(np.median([t["metrics"][k] for t in ts]))       # noqa: E731
        return {"speech_level_db": round(g("speech_level_db"), 1), "noise_floor_db": round(g("noise_floor_db"), 1),
                "peak_dbfs": round(g("peak_dbfs"), 1), "snr_db": round(g("snr_db"), 1), "n": len(ts)}
    r = med([t for t in takes if t.get("status") == "approved"])
    if r:
        r["basis"] = "approved"
        return r
    r = med([t for t in takes if t.get("status") != "rejected"])
    if r:
        r["basis"] = "all"
    return r


# ---------------------------------------------------------------- đánh giá
def assess(m: dict, ref: dict | None = None, asr: dict | None = None) -> dict:
    """Trả về {aspects: {noise|level|stability|transcript: {grade, value, msg}}, issues: [...], result}."""
    issues: list[dict] = []

    def add(level, code, aspect, msg):
        issues.append({"level": level, "code": code, "aspect": aspect, "msg": msg})

    # --- tiếng nền
    snr, nf = m["snr_db"], m["noise_floor_db"]
    if snr >= T["snr_good"]:
        g_noise = "good"
    elif snr >= T["snr_ok"]:
        g_noise = "ok"
    elif snr >= T["snr_minor"]:
        g_noise = "minor"
        add("minor", "noise", "noise", f"Hơi ồn: SNR {snr:.0f} dB (nền {nf:.0f} dBFS) — dùng được, nên ≥ 30 dB")
    elif snr >= T["snr_major"]:
        g_noise = "major"
        add("major", "noise", "noise", f"Ồn: SNR {snr:.0f} dB (nền {nf:.0f} dBFS) — mô hình sẽ học cả tiếng ồn, nên thu lại")
    else:
        g_noise = "fail"
        add("fail", "noise", "noise", f"Ồn nặng: SNR {snr:.0f} dB < {T['snr_major']:.0f} — không dùng để huấn luyện")
    noise_val = f"SNR {snr:.1f} dB · nền {nf:.1f} dBFS"

    # --- âm lượng giọng
    lvl, pk = m["speech_level_db"], m["peak_dbfs"]
    g_level = "good" if lvl >= T["lvl_low_minor"] and lvl <= T["lvl_high_minor"] else "ok"
    if m["clip_ratio"] > T["clip_fail_ratio"]:
        g_level = "fail"
        add("fail", "clipping", "level", f"Vỡ tiếng: {m['clipped_samples']} mẫu chạm trần — giảm gain, thu lại")
    elif m["clipped_samples"] >= T["clip_major_samples"]:
        g_level = "major"
        add("major", "clipping", "level", f"Chạm trần {m['clipped_samples']} mẫu — có thể nghe rè, nên thu lại với gain thấp hơn")
    elif pk > T["peak_hot"]:
        g_level = _worst(g_level, "minor")
        add("minor", "peak_hot", "level", f"Đỉnh {pk:.1f} dBFS sát trần — giảm gain 3–6 dB cho an toàn")
    if lvl < T["lvl_low_major"]:
        g_level = _worst(g_level, "major")
        add("major", "quiet", "level", f"Giọng quá nhỏ ({lvl:.0f} dBFS) — nhiễu thiết bị sẽ lộ khi chuẩn hóa")
    elif lvl < T["lvl_low_minor"]:
        g_level = _worst(g_level, "minor")
        add("minor", "quiet", "level", f"Giọng nhỏ ({lvl:.0f} dBFS) nhưng dùng được — khi xuất sẽ chuẩn hóa âm lượng "
                                         f"(nhân hệ số, không méo); chỉ cần tiếng nền tốt")
    elif lvl > T["lvl_high_minor"]:
        g_level = _worst(g_level, "minor")
        add("minor", "loud", "level", f"Giọng rất to ({lvl:.0f} dBFS) — dễ vỡ ở chữ nhấn mạnh")
    level_val = f"giọng {lvl:.1f} dBFS · đỉnh {pk:.1f} dBFS" + (f" · chạm trần {m['clipped_samples']}" if m["clipped_samples"] else "")

    # --- ổn định
    st, drift = m.get("stability_db"), m.get("level_drift_db")
    g_stab = "good"
    parts = []
    if st is not None:
        parts.append(f"dao động trong câu {st:.1f} dB")
        if st > T["stab_minor"]:
            g_stab = "major"
            add("major", "unstable", "stability", f"Âm lượng dao động mạnh trong câu ({st:.1f} dB) — giữ đầu cố định trước micro")
        elif st > T["stab_ok"]:
            g_stab = "minor"
            add("minor", "unstable", "stability", f"Âm lượng hơi dao động trong câu ({st:.1f} dB)")
        elif st > T["stab_good"]:
            g_stab = "ok"
    if drift is not None and abs(drift) > T["drift_minor"]:
        g_stab = _worst(g_stab, "minor")
        add("minor", "drift", "stability", f"Âm lượng {'tụt' if drift < 0 else 'tăng'} {abs(drift):.0f} dB từ đầu tới cuối câu — "
                                             "có thể đã dịch ra xa / lại gần micro")
    dev = None
    if ref:
        dev = lvl - ref["speech_level_db"]
        parts.append(f"lệch bộ dữ liệu {dev:+.1f} dB")
        if abs(dev) > T["dev_major"]:
            g_stab = _worst(g_stab, "major")
            add("major", "level", "stability", f"Mức giọng lệch {dev:+.1f} dB so với bộ dữ liệu — {diagnose(m, ref)['short']}")
        elif abs(dev) > T["dev_minor"]:
            g_stab = _worst(g_stab, "minor")
            add("minor", "level", "stability", f"Mức giọng lệch {dev:+.1f} dB so với bộ dữ liệu — {diagnose(m, ref)['short']}; "
                                                 "chuẩn hóa khi xuất sẽ cân lại âm lượng")
        elif abs(dev) > T["dev_ok"]:
            g_stab = _worst(g_stab, "ok")
    stab_val = " · ".join(parts) if parts else "câu quá ngắn để đo"

    # --- lời
    if asr and asr.get("cer") is not None:
        c = asr["cer"]
        if c > T["cer_fail"]:
            g_tr = "fail"
            add("fail", "transcript", "transcript", f"Đọc sai/thiếu so với kịch bản (CER {c:.0%}) — Whisper nghe: “{asr.get('heard', '')[:80]}”")
        elif c > T["cer_ok"]:
            g_tr = "minor"
            add("minor", "transcript", "transcript", f"Có thể lệch kịch bản (CER {c:.0%}) — nghe lại; Whisper hay nghe sai tên riêng")
        else:
            g_tr = "good" if c <= T["cer_good"] else "ok"
        tr_val = f"CER {c:.1%} · WER {asr.get('wer', 0):.0%}"
    else:
        g_tr, tr_val = "unknown", "chưa kiểm tra bằng Whisper"

    # --- khác (thời lượng, ngắt, tốc độ, DC)
    if m["duration"] < T["min_dur"] or m["voiced_seconds"] < 0.5:
        add("fail", "too_short", "other", f"Quá ngắn ({m['duration']}s) hoặc không có tiếng")
    if m["duration"] > T["max_dur"]:
        add("minor", "too_long", "other", f"Dài {m['duration']}s — nên tách câu (mô hình học tốt nhất với câu 3–15 s)")
    if m["longest_pause"] > T["pause_major"]:
        add("major", "long_pause", "other", f"Ngắt quãng {m['longest_pause']:.1f}s giữa câu — đọc lại liền mạch")
    elif m["longest_pause"] > T["pause_minor"]:
        add("minor", "long_pause", "other", f"Ngắt quãng {m['longest_pause']:.1f}s giữa câu")
    r = m.get("speech_rate_sps")
    if r and not T["rate_min"] <= r <= T["rate_max"]:
        add("minor", "rate", "other", f"Tốc độ nói bất thường ({r} âm tiết/giây) — ngập ngừng hoặc đọc vội?")
    if abs(m.get("dc_offset") or 0) > T["dc"]:
        add("minor", "dc", "other", "Lệch DC — kiểm tra micro / sound card")
    if m["lead_silence"] > T["edge"] or m["trail_silence"] > T["edge"]:
        add("info", "edge_silence", "other", f"Khoảng lặng đầu/cuối {m['lead_silence']:.1f}s / {m['trail_silence']:.1f}s — tự cắt khi xuất")

    aspects = {"noise": {"grade": g_noise, "value": noise_val}, "level": {"grade": g_level, "value": level_val},
               "stability": {"grade": g_stab, "value": stab_val}, "transcript": {"grade": g_tr, "value": tr_val}}
    for k, a in aspects.items():
        a["label"] = ASPECTS[k]
        a["msgs"] = [i["msg"] for i in issues if i["aspect"] == k]
    return {"aspects": aspects, "issues": issues, "result": result_of(issues),
            "dataset_dev_db": round(dev, 1) if dev is not None else None,
            "dataset_cause": diagnose(m, ref)["kind"] if ref else None}


def result_of(issues: list[dict]) -> str:
    lv = [i["level"] for i in issues]
    return "fail" if "fail" in lv else "major" if "major" in lv else "minor" if "minor" in lv else "pass"


# ---------------------------------------------------------------- điểm xếp hạng
def score(m: dict, qc: dict, asr: dict | None) -> dict:
    """0–100, cao hơn = tốt hơn để HUẤN LUYỆN. Bản 'fail' luôn ≤ 20."""
    pen = {}
    pen["noise"] = min(45.0, max(0.0, (38.0 - m["snr_db"]) * 2.5))
    pen["clip"] = (5.0 + min(20.0, m["clipped_samples"])) if m["clipped_samples"] else 0.0
    pen["peak"] = 5.0 if m["peak_dbfs"] > T["peak_hot"] else 0.0
    if asr and asr.get("cer") is not None:
        pen["transcript"] = min(40.0, asr["cer"] * 150)       # 1 ký tự Whisper nghe sai không lật thứ hạng
    else:
        pen["transcript"] = 6.0                                  # chưa biết đọc đúng hay không
    lvl = m["speech_level_db"]
    pen["level"] = min(10.0, max(0.0, T["lvl_low_minor"] - 6 - lvl)) + (5.0 if lvl > T["lvl_high_minor"] else 0.0)
    st = m.get("stability_db")
    pen["stability"] = min(12.0, max(0.0, (st - 5.0) * 2)) if st is not None else 0.0
    dev = qc.get("dataset_dev_db")
    # lệch do đổi GAIN: chuẩn hóa xuất sửa trọn (âm sắc không đổi) -> phạt nhẹ; đổi khoảng cách: âm sắc đổi -> phạt nặng
    k = {"gain": 0.5, "same": 0.5}.get(qc.get("dataset_cause"), 1.5)
    pen["dataset"] = min(15.0, max(0.0, abs(dev) - 3.0) * k) if dev is not None else 0.0
    pen["other"] = sum({"long_pause": 5.0, "rate": 4.0, "dc": 2.0, "too_long": 3.0, "near_duplicate": 8.0}.get(i["code"], 0.0)
                       for i in qc.get("issues", []))
    s = max(0.0, 100.0 - sum(pen.values()))
    if qc.get("result") == "fail":
        s = min(s, 20.0)
    return {"score": round(s, 1), "penalties": {k: round(v, 1) for k, v in pen.items() if v}}


def rank(takes: list[dict]) -> list[dict]:
    """Xếp hạng các bản chưa bị loại (điểm cao trước; bằng điểm thì bản mới hơn trước). Không sửa gì."""
    live = [t for t in takes if t.get("status") != "rejected"]
    return sorted(live, key=lambda t: ((t.get("score") or {}).get("score", 0), t.get("seq", 0), t["created"]), reverse=True)


def suggestion(entry: dict, min_gain: float = 5.0) -> dict | None:
    """Đề xuất bản tốt nhất cho 1 câu. Chỉ là gợi ý — KHÔNG tự đổi bản đã duyệt."""
    r = rank(entry.get("takes", []))
    if not r:
        return None
    best = r[0]
    bs = (best.get("score") or {}).get("score", 0)
    chosen = next((t for t in entry["takes"] if t["id"] == entry.get("chosen")), None)
    out = {"best": best["id"], "score": bs, "order": [t["id"] for t in r], "chosen": entry.get("chosen")}
    if best.get("qc", {}).get("result") == "fail":
        out["action"] = "rerecord"
        out["msg"] = "Mọi bản đều không đạt — nên thu lại"
    elif chosen is None:
        out["action"] = "approve"
        out["msg"] = f"Đề xuất duyệt bản điểm {bs:.0f}"
    elif chosen["id"] == best["id"]:
        out["action"] = "keep"
        out["msg"] = "Bản đã duyệt đang là bản tốt nhất"
    else:
        cs = (chosen.get("score") or {}).get("score", 0)
        if bs - cs >= min_gain:
            out["action"] = "switch"
            out["msg"] = f"Có bản tốt hơn bản đã duyệt {bs - cs:.0f} điểm ({cs:.0f} → {bs:.0f}) — bạn quyết định có đổi không"
        else:
            out["action"] = "keep"
            out["msg"] = f"Bản đã duyệt chỉ kém bản tốt nhất {bs - cs:.1f} điểm (< {min_gain:.0f}) — giữ nguyên được"
    return out


# ---------------------------------------------------------------- chẩn đoán + hướng dẫn micro
def diagnose(m: dict, ref: dict) -> dict:
    """So với bộ dữ liệu: lệch do đổi GAIN (giọng và nền cùng lệch) hay đổi KHOẢNG CÁCH (chỉ giọng lệch)."""
    ds = m["speech_level_db"] - ref["speech_level_db"]
    dn = m["noise_floor_db"] - ref["noise_floor_db"]
    if abs(ds) <= 3:
        return {"kind": "same", "ds": ds, "dn": dn, "short": "mức giọng đồng đều"}
    if abs(dn - ds) <= 3.5:
        return {"kind": "gain", "ds": ds, "dn": dn,
                "short": f"có vẻ đã {'giảm' if ds < 0 else 'tăng'} GAIN ~{abs(ds):.0f} dB (giọng và nền cùng {'giảm' if ds < 0 else 'tăng'})"}
    if abs(dn) <= 2.5:
        f = 10 ** (-ds / 20)
        return {"kind": "distance", "ds": ds, "dn": dn, "factor": f,
                "short": f"có vẻ đã đổi KHOẢNG CÁCH micro (giọng lệch, nền giữ nguyên; ≈ {f:.1f}× khoảng cách cũ)"}
    return {"kind": "mixed", "ds": ds, "dn": dn,
            "short": f"giọng lệch {ds:+.0f} dB, nền lệch {dn:+.0f} dB — đổi cả gain lẫn khoảng cách, hoặc tiếng ồn phòng khác"}


def mic_advice(m: dict, ref: dict | None = None) -> list[str]:
    """Hướng dẫn chỉnh khoảng cách micro / mức đầu vào theo số đo THẬT của bản thu."""
    out = []
    snr, nf, lvl, pk = m["snr_db"], m["noise_floor_db"], m["speech_level_db"], m["peak_dbfs"]
    if m["clipped_samples"] or pk > T["peak_hot"]:
        out.append(f"GIẢM gain khoảng {max(3, round(pk - TARGET_PEAK))} dB (đỉnh hiện {pk:.1f} dBFS, mục tiêu ≈ {TARGET_PEAK:.0f} dBFS), "
                   "hoặc lùi xa micro thêm vài cm.")
    if snr < T["snr_ok"]:
        need = T["snr_good"] - snr
        frac = 10 ** (-(T["snr_ok"] - snr) / 20)
        out.append(f"Tiếng nền đang ở {nf:.0f} dBFS, SNR {snr:.0f} dB. Tăng/giảm GAIN KHÔNG cải thiện SNR (giọng và nền lên xuống cùng nhau).")
        out.append(f"Để SNR ≥ {T['snr_ok']:.0f} dB: lại gần micro, còn ≈ {frac:.0%} khoảng cách hiện tại (vd 20 cm → {20 * frac:.0f} cm) — "
                   f"giọng to lên, nền giữ nguyên. Muốn đạt mức tốt ({T['snr_good']:.0f} dB) cần thêm ~{need:.0f} dB.")
        out.append("Giảm nguồn ồn: tắt quạt / máy lạnh, để micro xa thùng máy & quạt laptop, mặt sau micro hướng về phía nguồn ồn; "
                   "rèm / chăn sau lưng giảm vang. KHÔNG bật lọc ồn / noise gate (làm méo giọng, mô hình học theo).")
    elif snr < T["snr_good"]:
        out.append(f"SNR {snr:.0f} dB là đạt. Muốn tốt hơn (≥ {T['snr_good']:.0f} dB): lại gần micro thêm một chút hoặc giảm nguồn ồn — không cần chỉnh gain.")
    if not (m["clipped_samples"] or pk > T["peak_hot"]):
        if pk < -15 and snr >= T["snr_ok"]:
            out.append(f"Giọng hơi nhỏ (đỉnh {pk:.0f} dBFS) nhưng nền sạch — KHÔNG bắt buộc chỉnh: khi xuất sẽ chuẩn hóa. "
                       f"Nếu muốn, tăng gain ~{round(TARGET_PEAK - pk)} dB để đỉnh ≈ {TARGET_PEAK:.0f} dBFS, rồi GIỮ NGUYÊN gain cho cả bộ.")
        elif pk < -15:
            out.append(f"Giọng nhỏ (đỉnh {pk:.0f} dBFS) và nền ồn: lại gần micro (cải thiện cả hai), đừng chỉ tăng gain.")
    if ref:
        dg = diagnose(m, ref)
        if dg["kind"] == "gain":
            out.append(f"So với bộ dữ liệu (giọng {ref['speech_level_db']:.0f} dBFS, nền {ref['noise_floor_db']:.0f} dBFS): {dg['short']}. "
                       f"SNR gần như không đổi. Nên đưa gain về mức cũ ({'+' if dg['ds'] < 0 else '−'}{abs(dg['ds']):.0f} dB) và giữ cố định "
                       "— âm sắc không đổi nên chuẩn hóa khi xuất vẫn cân được.")
        elif dg["kind"] == "distance":
            out.append(f"So với bộ dữ liệu: {dg['short']}. Đổi khoảng cách làm đổi cả âm sắc (gần micro → trầm, dày hơn) mà chuẩn hóa "
                       "âm lượng không sửa được — nên quay lại khoảng cách quen dùng, đánh dấu vị trí ngồi.")
        elif dg["kind"] == "mixed":
            out.append(f"So với bộ dữ liệu: {dg['short']} — kiểm tra lại gain, khoảng cách và phòng thu.")
    st = m.get("stability_db")
    if st is not None and st > T["stab_ok"]:
        out.append("Âm lượng dao động trong câu: giữ đầu cố định, nói cách micro cùng một khoảng suốt câu, không quay đi khi đọc.")
    if not out:
        out.append("Số đo tốt — giữ nguyên khoảng cách, gain và vị trí ngồi cho các câu tiếp theo.")
    return out


def room_tone(pcm: np.ndarray, sr: int, speech_level_db: float | None) -> dict:
    """Đo tiếng nền phòng (thu im lặng vài giây): mức nền, ù điện 50/100 Hz, SNR dự kiến."""
    x = pcm.astype(np.float64) / 32768.0
    if x.size < sr:
        raise ValueError("Cần ít nhất 1 giây im lặng")
    n = int(sr * 0.02)
    f = x[: len(x) // n * n].reshape(-1, n)
    e = 20 * np.log10(np.sqrt((f * f).mean(1)) + 1e-9)
    floor = float(np.percentile(e, 50))
    spec = np.abs(np.fft.rfft(x * np.hanning(x.size)))
    freqs = np.fft.rfftfreq(x.size, 1 / sr)

    def band(lo, hi):
        s = (freqs >= lo) & (freqs < hi)
        return float(np.sum(spec[s] ** 2))
    hum = sum(band(h - 2, h + 2) for h in (50, 100, 150)) / max(band(20, 1000), 1e-20)
    out = {"noise_floor_db": round(floor, 1), "hum_ratio": round(hum, 3), "advice": []}
    if hum > 0.3:
        out["advice"].append("Có tiếng ù điện 50/100 Hz: thử cắm micro cổng USB khác (sau thùng máy), tránh hub, xa dây nguồn / sạc.")
    if speech_level_db is not None and speech_level_db > -100:
        snr = speech_level_db - floor
        out["expected_snr_db"] = round(snr, 1)
        if snr < T["snr_ok"]:
            out["advice"].append(f"Với mức giọng bộ dữ liệu ({speech_level_db:.0f} dBFS), SNR dự kiến chỉ {snr:.0f} dB: "
                                 f"cần nền ≤ {speech_level_db - T['snr_ok']:.0f} dBFS (hoặc lại gần micro).")
        else:
            out["advice"].append(f"SNR dự kiến {snr:.0f} dB — phòng đủ yên tĩnh.")
    if floor > -50:
        out["advice"].append(f"Nền phòng to ({floor:.0f} dBFS): tắt quạt / máy lạnh / đóng cửa sổ trước khi thu.")
    return out


# ---------------------------------------------------------------- chuẩn hóa khi xuất (chỉ nhân hệ số)
def normalize_gain(pcm: np.ndarray, speech_level_db: float, target: float = EXPORT_TARGET_LEVEL,
                   ceiling: float = EXPORT_PEAK_CEIL) -> tuple[np.ndarray, dict]:
    """Nhân MỘT hệ số cho cả file để mức giọng = target; giới hạn để đỉnh ≤ ceiling (không nén, không limiter,
    không lọc → không làm méo). Trả về PCM mới (file gốc không đổi) + thông tin."""
    x = pcm.astype(np.float64)
    peak = float(np.abs(x).max()) / 32768.0 if x.size else 0.0
    peak_db = 20 * math.log10(peak + 1e-12)
    want = target - speech_level_db
    allowed = ceiling - peak_db
    g = min(want, allowed)
    y = np.clip(np.round(x * (10 ** (g / 20))), -32768, 32767).astype(np.int16)
    return y, {"gain_db": round(g, 2), "wanted_db": round(want, 2), "limited_by_peak": bool(allowed < want),
               "peak_after_dbfs": round(peak_db + g, 2), "level_after_db": round(speech_level_db + g, 1)}
