"""Phase 3a.1-C — chấm điểm giọng AI trên bộ câu kiểm thử KLACUT (câu CHƯA có trong dữ liệu huấn luyện).

Tiêu chí (tự động + phiếu nghe):
  độ giống giọng   cosine(speaker embedding giọng AI, tâm giọng THẬT của tập test)  — mốc trần: bản thu thật của bạn
                   (cùng bộ mã hóa x-vector của VieNeu -> thiên vị cho hệ có điều kiện bằng embedding; tai bạn quyết định)
  độ rõ tiếng Việt CER của Whisper large-v3-turbo so với lời (chuẩn hóa v5) — mốc: CER của bản thu thật cùng bộ nhận dạng
  thương hiệu      Whisper có nghe ra thuật ngữ (KLACUT, Shopee, TikTok Shop…) không + cột chấm tay
  tốc độ đọc       âm tiết / giây (phần có tiếng) so với nhịp thật của bạn trong tập train (tỉ lệ 0,9–1,1 là khớp)
  độ tự nhiên      CHỈ chấm bằng tai: phiếu nghe MOS 1–5, trộn mù, có bản thu thật làm mốc
"""
from __future__ import annotations

import csv
import json
import random
from pathlib import Path

import numpy as np

from . import audio_qc as Q
from . import eval_klacut as EZ
from . import vi_text


def cos(a, b) -> float:
    a, b = np.asarray(a, float), np.asarray(b, float)
    return float(a @ b / (np.linalg.norm(a) * np.linalg.norm(b) + 1e-12))


def centroid(embs) -> np.ndarray:
    E = np.asarray(embs, float)
    E = E / (np.linalg.norm(E, axis=1, keepdims=True) + 1e-12)
    c = E.mean(0)
    return c / (np.linalg.norm(c) + 1e-12)


def real_pace(train_rows: list[dict]) -> float:
    """Nhịp thật: trung vị âm tiết / giây trên đoạn có tiếng của các câu train."""
    v = [EZ.syllables(r["text"]) / r["seconds"] for r in train_rows if r.get("seconds")]
    return float(np.median(v)) if v else 0.0


def speech_seconds(pcm: np.ndarray) -> float:
    a, b = Q.analyze(pcm, "")["trim"]
    return max(1e-3, b - a)


def score_system(synth: dict, synth_dir: Path, transcribe, test_embs: list, train_embs: list, pace_ref: float) -> dict:
    """transcribe(pcm_48k_int16) -> chuỗi. Trả về điểm từng câu + tổng hợp."""
    terms = {s[0]: s[3] for s in EZ.SENTENCES}
    texts = {s[0]: s[2] for s in EZ.SENTENCES}
    c_test = centroid(test_embs)
    rows = []
    for it in synth["items"]:
        pcm = Q.decode_any(str(synth_dir / it["file"]))
        heard = transcribe(pcm)
        text = texts[it["id"]]
        sp = speech_seconds(pcm)
        pace = EZ.syllables(text) / sp
        bh = EZ.brand_hits(heard, terms.get(it["id"], []))
        rows.append({"id": it["id"], "take": it["take"], "file": it["file"], "text": text, "heard": heard,
                     "cer": round(vi_text.cer(text, heard), 4), "wer": round(vi_text.wer(text, heard), 4),
                     "brand": bh, "speaker_sim": round(cos(it["speaker_embedding"], c_test), 4),
                     "pace_syl_s": round(pace, 2), "pace_ratio": round(pace / pace_ref, 3) if pace_ref else None,
                     "seconds": it["seconds"], "rtf": it.get("rtf")})
    brand_all = [v for r in rows for v in r["brand"].values()]
    cers = [r["cer"] for r in rows]
    agg = {"mode": synth["mode"], "n": len(rows), "reference_clip": synth.get("reference"),
           "speaker_sim_mean": round(float(np.mean([r["speaker_sim"] for r in rows])), 4),
           "cer_mean": round(float(np.mean(cers)), 4), "cer_median": round(float(np.median(cers)), 4),
           "cer_le_5pct": sum(c <= 0.05 for c in cers), "cer_gt_15pct": [r["id"] for r in rows if r["cer"] > 0.15],
           "brand_hit_rate": round(sum(brand_all) / len(brand_all), 3) if brand_all else None,
           "brand_missed": sorted({f"{r['id']}:{k}" for r in rows for k, v in r["brand"].items() if not v}),
           "pace_ratio_median": round(float(np.median([r["pace_ratio"] for r in rows if r["pace_ratio"]])), 3) if pace_ref else None,
           "pace_out_of_range": [r["id"] for r in rows if r["pace_ratio"] and not 0.85 <= r["pace_ratio"] <= 1.15],
           "rtf_median": round(float(np.median([r["rtf"] for r in rows if r["rtf"] is not None])), 3),
           "load_seconds": synth.get("load_seconds"), "peak_vram_gb": synth.get("peak_vram_gb")}
    return {"summary": agg, "rows": rows}


def real_baseline(test_rows: list[dict], train_embs: list, test_real_cer: list[float], pace_ref: float) -> dict:
    """Mốc trần từ bản thu THẬT: giống giọng (câu test so tâm train), CER Whisper trên giọng thật, nhịp thật."""
    c_train = centroid(train_embs)
    sims = [cos(r["speaker_embedding"], c_train) for r in test_rows]
    c_test = centroid([r["speaker_embedding"] for r in test_rows])
    loo = []
    for i, r in enumerate(test_rows):                          # bản thật so tâm test (bỏ chính nó) — cùng thước đo với AI
        others = [x["speaker_embedding"] for j, x in enumerate(test_rows) if j != i]
        if others:
            loo.append(cos(r["speaker_embedding"], centroid(others)))
    return {"speaker_sim_real_vs_train_centroid": round(float(np.mean(sims)), 4),
            "speaker_sim_real_vs_test_centroid_loo": round(float(np.mean(loo)), 4) if loo else None,
            "speaker_sim_real_min": round(float(np.min(loo)), 4) if loo else None,
            "cer_real_mean": round(float(np.mean(test_real_cer)), 4) if test_real_cer else None,
            "pace_real_syl_s": round(pace_ref, 2), "n_test": len(test_rows), "c_test_norm": round(float(np.linalg.norm(c_test)), 3)}


def listening_sheet(out_dir: Path, systems: dict[str, tuple[Path, dict]], anchors: list[tuple[str, bytes, str]],
                    seed: int = 7) -> dict:
    """Thư mục nghe MÙ: file đặt tên ngẫu nhiên N001.wav…; phieu_nghe.csv để chấm; dap_an.json (mở SAU khi chấm).
    systems: nhãn -> (thư mục synth, synth.json). anchors: (mã, wav_bytes, lời) bản thu thật làm mốc."""
    out_dir.mkdir(parents=True, exist_ok=True)
    texts = {s[0]: s[2] for s in EZ.SENTENCES}
    pool = []
    for label, (d, syn) in systems.items():
        for it in syn["items"]:
            pool.append((label, it["id"], (d / it["file"]).read_bytes(), texts[it["id"]]))
    for sid, wav, text in anchors:
        pool.append(("THAT", sid, wav, text))
    rng = random.Random(seed)
    rng.shuffle(pool)
    key = {}
    with open(out_dir / "phieu_nghe.csv", "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(["file", "loi", "giong_giong_toi_1_5", "tu_nhien_1_5", "ro_tieng_1_5", "thuong_hieu_dung_Y_N",
                    "toc_do_cham_vua_nhanh", "loi_nghe_thay", "ghi_chu"])
        for i, (label, sid, wav, text) in enumerate(pool, 1):
            name = f"N{i:03d}.wav"
            (out_dir / name).write_bytes(wav)
            key[name] = {"system": label, "id": sid}
            w.writerow([name, text, "", "", "", "", "", "", ""])
    (out_dir / "dap_an.json").write_text(json.dumps(key, ensure_ascii=False, indent=1), encoding="utf-8")
    (out_dir / "HUONG_DAN.txt").write_text(
        "Nghe từng file theo thứ tự trong phieu_nghe.csv, CHƯA mở dap_an.json.\n"
        "Chấm 1–5: 1 rất tệ · 3 tạm dùng · 5 không phân biệt được với giọng thật.\n"
        "Trong đó có lẫn vài bản thu THẬT của bạn làm mốc. Chấm xong mới mở dap_an.json.\n"
        "Âm thanh AI chỉ để đánh giá — thư mục này nằm trong hồ sơ giọng (giới hạn quyền); xóa khi không cần.\n",
        encoding="utf-8")
    return {"files": len(pool), "dir": str(out_dir)}


# ------------------------------------------------------------------ Phase 3a.1-C: phát âm, ổn định, lỗi âm thanh
def audio_defects(pcm: np.ndarray, text: str, pace_ref: float) -> dict:
    """Dấu hiệu lỗi đo được (không thay tai nghe): cắt đỉnh, khoảng lặng dài giữa câu, độ dài bất thường (mất chữ / nói thêm)."""
    x = pcm.astype(np.float64) / 32768.0
    clip = float(np.mean(np.abs(x) > 0.985)) if x.size else 0.0
    e = Q.frames_db(pcm)                                      # khung 20 ms
    a, b = Q.analyze(pcm, "")["trim"]
    inner = e[int(a / 0.02): int(b / 0.02)]
    thr = max(float(np.percentile(e, 10)) + 12, float(e.max()) - 45)
    longest, run, gaps = 0, 0, []
    for k, v in enumerate(list(inner) + [thr + 1]):          # phần tử chặn cuối để đóng đoạn lặng cuối
        if v < thr:
            run += 1
        else:
            if run * 0.02 >= 0.5:                          # các đoạn lặng ≥ 0,5 s: [bắt đầu (s), dài (s)]
                gaps.append([round(a + (k - run) * 0.02, 2), round(run * 0.02, 2)])
            run = 0
        longest = max(longest, run)
    syl = EZ.syllables(text)
    expect = syl / pace_ref if pace_ref else None
    ratio = (b - a) / expect if expect else None
    flags = []
    if clip > 0.001:
        flags.append("cắt đỉnh (méo)")
    if longest * 0.02 > 0.9:
        flags.append(f"lặng {longest * 0.02:.1f}s giữa câu")
    if ratio is not None and ratio < 0.6:
        flags.append("ngắn bất thường (có thể mất chữ)")
    if ratio is not None and ratio > 1.7:
        flags.append("dài bất thường (có thể nói thêm / lặp)")
    return {"clip_ratio": round(clip, 5), "longest_gap_s": round(longest * 0.02, 2), "gaps": gaps,
            "speech_span_s": [round(a, 2), round(b, 2)],
            "duration_ratio": round(ratio, 3) if ratio else None, "flags": flags}


def wav_probe(pcm: np.ndarray) -> dict:
    """Chẩn đoán một file nghi lỗi (không thay tai nghe): mức âm, tỉ lệ khung có tiếng, độ 'phẳng phổ' (gần 1 = giống tiếng ồn
    trắng / rè, giọng nói thường < 0,3), tỉ lệ năng lượng trên 4 kHz, các đoạn lặng."""
    x = pcm.astype(np.float64) / 32768.0
    n = int(0.04 * Q.SR)
    fr = [x[i:i + n] for i in range(0, max(len(x) - n, 0), n)]
    e = Q.frames_db(pcm)
    thr = max(float(np.percentile(e, 10)) + 12, float(e.max()) - 45) if len(e) else 0
    flat, hf = [], []
    win = np.hanning(n)
    f = np.fft.rfftfreq(n, 1 / Q.SR)
    for seg in fr:
        if 20 * np.log10(np.sqrt(np.mean(seg ** 2)) + 1e-9) < thr:
            continue
        sp = np.abs(np.fft.rfft(seg * win)) ** 2 + 1e-12
        band = sp[(f > 100) & (f < 8000)]
        flat.append(float(np.exp(np.mean(np.log(band))) / np.mean(band)))
        hf.append(float(sp[f > 4000].sum() / sp.sum()))
    d = audio_defects(pcm, "", 0)
    return {"seconds": round(len(x) / Q.SR, 2), "peak_dbfs": round(float(20 * np.log10(np.max(np.abs(x)) + 1e-9)), 1) if x.size else None,
            "voiced_ratio": round(float(np.mean(e >= thr)), 3) if len(e) else 0.0,
            "spectral_flatness_median": round(float(np.median(flat)), 3) if flat else None,
            "hf_ratio_median": round(float(np.median(hf)), 3) if hf else None,
            "longest_gap_s": d["longest_gap_s"], "gaps": d["gaps"], "clip_ratio": d["clip_ratio"]}


def score_system_v2(synth: dict, synth_dir: Path, transcribe, test_embs: list, pace_ref: float, lex: dict,
                    texts: dict) -> dict:
    """Chấm một hệ (nhiều lần sinh / câu): CER/WER, thuật ngữ, nhịp, lỗi âm thanh, độ ổn định, x-vector (hệ cũ)."""
    c_test = centroid(test_embs)
    rows = []
    for it in synth["items"]:
        pcm = Q.decode_any(str(synth_dir / it["file"]))
        heard = transcribe(pcm)
        text = texts[it["id"]]
        sp = speech_seconds(pcm)
        th = EZ.term_hits(heard, EZ.term_checks(text, lex))
        rows.append({"id": it["id"], "take": it["take"], "file": it["file"], "text": text, "heard": heard,
                     "cer": round(vi_text.cer(text, heard), 4), "wer": round(vi_text.wer(text, heard), 4),
                     "terms": [{"term": t["term"], "rule": t["rule"], "ok": t["ok"]} for t in th],
                     "xvec_sim": round(cos(it["speaker_embedding"], c_test), 4),
                     "pace_syl_s": round(EZ.syllables(text) / sp, 2), "seconds": it["seconds"],
                     "gen_seconds": it.get("gen_seconds"), "rtf": it.get("rtf"),
                     "defects": audio_defects(pcm, text, pace_ref)})
    return {"summary": summarize(rows, pace_ref, synth), "rows": rows}


def summarize(rows: list[dict], pace_ref: float, synth: dict | None = None) -> dict:
    def mean(v):
        v = [x for x in v if x is not None]
        return round(float(np.mean(v)), 4) if v else None
    by_rule: dict[str, list[bool]] = {}
    by_full: dict[str, list[bool]] = {}
    for r in rows:
        for t in r["terms"]:
            key = ("mã sản phẩm" if t["rule"].startswith("mã ") else "size" if t["rule"].startswith("size ") else t["rule"])
            by_rule.setdefault(key, []).append(t["ok"])
            by_full.setdefault(t["rule"], []).append(t["ok"])
    sales = [r for r in rows if r["id"].startswith("E")]
    groups: dict[str, list[dict]] = {}
    for r in rows:
        groups.setdefault(r["id"], []).append(r)
    cv = [float(np.std([x["seconds"] for x in g]) / max(np.mean([x["seconds"] for x in g]), 1e-6))
          for g in groups.values() if len(g) > 1]
    unstable = sorted(i for i, g in groups.items() if len(g) > 1 and
                      (max(x["cer"] for x in g) - min(x["cer"] for x in g) > 0.15 or any(x["cer"] > 0.3 for x in g)))
    pace_e = [r["pace_syl_s"] for r in sales]
    return {
        "mode": (synth or {}).get("mode"), "lexicon": bool((synth or {}).get("lexicon")), "n_files": len(rows),
        "n_sentences": len(groups), "takes": (synth or {}).get("takes"),
        "cer_mean": mean([r["cer"] for r in rows]), "cer_median": round(float(np.median([r["cer"] for r in rows])), 4),
        "wer_mean": mean([r["wer"] for r in rows]),
        "cer_sales_mean": mean([r["cer"] for r in sales]),
        "files_cer_gt_15pct": sum(r["cer"] > 0.15 for r in rows),
        "terms": {k: {"ok": sum(v), "n": len(v), "rate": round(sum(v) / len(v), 3)} for k, v in sorted(by_rule.items())},
        "xvec_sim_mean": mean([r["xvec_sim"] for r in rows]),
        "xvec_sim_sales_mean": mean([r["xvec_sim"] for r in sales]),
        "pace_sales_median": round(float(np.median(pace_e)), 2) if pace_e else None,
        "pace_ratio_sales": round(float(np.median(pace_e)) / pace_ref, 3) if pace_e and pace_ref else None,
        "stability_duration_cv_mean": round(float(np.mean(cv)), 4) if cv else None,
        "unstable_sentences": unstable,
        "defect_files": sum(1 for r in rows if r["defects"]["flags"]),
        "defects_by_kind": _count_flags(rows),
        "gap_gt_1s_files": sum(1 for r in rows if (r["defects"].get("longest_gap_s") or 0) > 1.0),
        "gap_gt_1_5s_files": sum(1 for r in rows if (r["defects"].get("longest_gap_s") or 0) > 1.5),
        "gap_max_s": max([r["defects"].get("longest_gap_s") or 0 for r in rows], default=0),
        "terms_detail": {k: {"ok": sum(v), "n": len(v), "rate": round(sum(v) / len(v), 3)} for k, v in sorted(by_full.items())},
        "gen_seconds_mean": mean([r["gen_seconds"] for r in rows]), "rtf_median": round(float(np.median(
            [r["rtf"] for r in rows if r["rtf"] is not None])), 3) if rows else None,
        "load_seconds": (synth or {}).get("load_seconds"), "peak_vram_gb": (synth or {}).get("peak_vram_gb"),
        "peak_rss_mb": (synth or {}).get("peak_rss_mb"), "adapter": (synth or {}).get("adapter")}


def _count_flags(rows):
    out: dict[str, int] = {}
    for r in rows:
        for f in r["defects"]["flags"]:
            k = f.split(" ")[0] if f.startswith("lặng") else f
            out[k] = out.get(k, 0) + 1
    return out


def ab_sheet(out_dir: Path, a: tuple[str, Path, dict], b: tuple[str, Path, dict], texts: dict, seed: int = 11) -> dict:
    """Phiếu nghe MÙ A/B: mỗi câu 2 file (thứ tự ngẫu nhiên, tên X/Y), bạn chọn file giống giọng thật + tự nhiên hơn.
    Âm lượng đã cân bằng sẵn (một hệ số, không méo). Đáp án ở dap_an_ab.json — mở SAU khi chấm."""
    from . import quality as QL
    out_dir.mkdir(parents=True, exist_ok=True)
    rng = random.Random(seed)
    la, da, sa = a
    lb, db, sb = b
    ia = {it["id"]: it for it in sa["items"] if it["take"] == 1}
    ib = {it["id"]: it for it in sb["items"] if it["take"] == 1}
    key, n = {}, 0
    ids = sorted(set(ia) & set(ib))
    rng.shuffle(ids)
    with open(out_dir / "phieu_ab.csv", "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(["cap", "file_X", "file_Y", "loi", "chon_X_hoac_Y_hoac_ngang", "ghi_chu"])
        for k, sid in enumerate(ids, 1):
            pair = [(la, da / ia[sid]["file"]), (lb, db / ib[sid]["file"])]
            rng.shuffle(pair)
            names = []
            for tag, (label, src) in zip("XY", pair):
                pcm = Q.decode_any(str(src))
                lvl = Q.analyze(pcm, "")["speech_level_db"]
                pcm2, _ = QL.normalize_gain(pcm, lvl)
                name = f"C{k:02d}_{tag}.wav"
                (out_dir / name).write_bytes(Q.pcm_to_wav(pcm2))
                key[name] = {"system": label, "id": sid}
                names.append(name)
            w.writerow([f"C{k:02d}", names[0], names[1], texts[sid], "", ""])
            n += 1
    (out_dir / "dap_an_ab.json").write_text(json.dumps(key, ensure_ascii=False, indent=1), encoding="utf-8")
    (out_dir / "HUONG_DAN.txt").write_text(
        "Mỗi cặp Cxx có 2 file X và Y cùng một câu, đã cân âm lượng. Nghe cả hai, ghi X, Y hoặc 'ngang' vào cột "
        "chon_X_hoac_Y_hoac_ngang: file nào GIỐNG GIỌNG THẬT của bạn và TỰ NHIÊN hơn. Chưa mở dap_an_ab.json.\n"
        "Chấm xong chạy: tools\\cham_phieu_ab.bat để tính tỉ lệ thắng.\n", encoding="utf-8")
    return {"pairs": n, "dir": str(out_dir)}


def ab_result(sheet_dir: Path) -> dict:
    """Đọc phiếu A/B đã chấm + đáp án -> tỉ lệ mỗi hệ thắng (chỉ tính lượt hợp lệ X/Y; 'ngang' tính riêng)."""
    key = json.loads((sheet_dir / "dap_an_ab.json").read_text(encoding="utf-8"))
    wins: dict[str, int] = {}
    tie = invalid = 0
    with open(sheet_dir / "phieu_ab.csv", encoding="utf-8-sig") as f:
        for r in csv.DictReader(f):
            v = (r.get("chon_X_hoac_Y_hoac_ngang") or "").strip().upper()
            if v in ("X", "Y"):
                s = key[r["file_X"] if v == "X" else r["file_Y"]]["system"]
                wins[s] = wins.get(s, 0) + 1
            elif v.lower() in ("ngang", "=", "hoa"):
                tie += 1
            else:
                invalid += 1
    valid = sum(wins.values())
    return {"valid": valid, "tie": tie, "unfilled": invalid,
            "win_rate": {k: round(v / valid, 3) for k, v in wins.items()} if valid else {}}
