"""Phase 3a.1-C — ĐÓNG BĂNG bộ dữ liệu giọng + chọn tập huấn luyện sạch + chia train/val/test cố định.

Nguyên tắc:
- KHÔNG sửa / xóa / ghi đè bản thu (.zv), dataset.json, script.json. Mọi kết quả ghi vào thư mục MỚI <hồ sơ>/freeze/.
- Sau khi đóng băng, VoiceProfile chặn mọi thao tác sửa (thu, duyệt, xóa, sửa kịch bản, Whisper, chấm lại).
- Tập sạch = bản ĐÃ DUYỆT có CER ≤ 15% (chuẩn hóa lời nói v5) VÀ đoạn đã cắt dài 3–15 giây (giới hạn của
  prepare_dataset.py chính thức). Câu lệch Whisper / câu ngắn KHÔNG vào train — chỉ liệt kê để kiểm tra riêng.
- Test = các câu đã khóa test từ trước (giao với tập sạch) — KHÔNG đổi về sau. Val chọn lại trong tập sạch.
- Chống rò rỉ giữa MỌI cặp tập: lời trùng / chứa nhau / giống ≥ 90%, cùng file âm thanh (sha256),
  bản thu gần giống (đường bao năng lượng tương quan > 0,985 và lệch độ dài < 0,25 s).
"""
from __future__ import annotations

import hashlib
import json
import time
from pathlib import Path

import numpy as np

from . import vi_text
from .store import SPLITS, VoiceError, VoiceProfile, _atomic, _now

FREEZE_VERSION = 1
CLEAN_RULES = {"max_cer": 0.15, "min_seconds": 3.0, "max_seconds": 15.0, "cer_normalization": "vi_text.norm_spoken v5",
               "source": "bản đã duyệt (chosen) của mỗi câu"}
EVAL_EXCLUDE_STYLES = ("phu_am",)


def _sha_file(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def _chosen(e: dict) -> dict | None:
    c = e.get("chosen")
    return next((t for t in e.get("takes", []) if t["id"] == c), None) if c else None


# ------------------------------------------------------------------ phân loại câu đã duyệt
def classify(vp: VoiceProfile, d: dict | None = None, sc: dict | None = None) -> list[dict]:
    """Mỗi câu đã duyệt -> 1 dòng với 'category': clean | cer_high | short | long | no_asr."""
    d = d or vp.data()
    sc = sc or {s["id"]: s for s in vp.script()}
    rows = []
    for sid in sorted(d["sentences"]):
        e = d["sentences"][sid]
        t = _chosen(e)
        if t is None or sid not in sc:
            continue
        a, b = t["metrics"]["trim"]
        dur = round(b - a, 3)
        asr = t.get("asr") or {}
        cer = asr.get("cer")
        qc = (t.get("qc") or {}).get("result")
        if cer is None:
            cat = "no_asr"
        elif cer > CLEAN_RULES["max_cer"]:
            cat = "cer_high"
        elif dur < CLEAN_RULES["min_seconds"]:
            cat = "short"
        elif dur > CLEAN_RULES["max_seconds"]:
            cat = "long"
        else:
            cat = "clean"
        flags = []
        if qc == "fail":
            flags.append("qc_fail")
        if t.get("forced"):
            flags.append("duyet_co_ly_do")
        if (t.get("dup") or {}).get("code"):
            flags.append(t["dup"]["code"])
        rows.append({"sid": sid, "tid": t["id"], "text": sc[sid]["text"], "style": sc[sid]["style"],
                     "trim": [round(a, 3), round(b, 3)], "seconds": dur, "cer": cer, "heard": asr.get("heard"),
                     "qc": qc, "score": t.get("score"), "speech_level_db": t["metrics"].get("speech_level_db"),
                     "snr_db": t["metrics"].get("snr_db"), "wav_sha256": t["sha256"],
                     "fingerprint": t.get("fingerprint"), "category": cat, "flags": flags})
    return rows


# ------------------------------------------------------------------ nhóm câu gần giống + rò rỉ
def _near_text(na: str, nb: str) -> bool:
    if na == nb or (len(na) > 15 and len(nb) > 15 and (na in nb or nb in na)):
        return True
    if abs(len(na) - len(nb)) > 0.25 * max(len(na), len(nb), 1):
        return False
    import difflib
    sm = difflib.SequenceMatcher(None, na, nb)
    return sm.real_quick_ratio() >= 0.9 and sm.quick_ratio() >= 0.9 and sm.ratio() >= 0.9


def _near_audio(ra: dict, rb: dict) -> bool:
    fa, fb = ra.get("fingerprint"), rb.get("fingerprint")
    if not fa or not fb or abs(ra["seconds"] - rb["seconds"]) >= 0.25:
        return False
    a, b = np.asarray(fa, float), np.asarray(fb, float)
    return bool(a.std() > 1 and b.std() > 1 and float(np.corrcoef(a, b)[0, 1]) > 0.985)


def groups_of(rows: list[dict]) -> dict[str, list[str]]:
    """Gom câu có lời gần giống / cùng file / bản thu gần giống vào một nhóm (union-find)."""
    parent = {r["sid"]: r["sid"] for r in rows}

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x
    norm = {r["sid"]: vi_text.norm_text(r["text"]) for r in rows}
    for i, ra in enumerate(rows):
        for rb in rows[i + 1:]:
            if (_near_text(norm[ra["sid"]], norm[rb["sid"]]) or ra["wav_sha256"] == rb["wav_sha256"]
                    or _near_audio(ra, rb)):
                parent[find(ra["sid"])] = find(rb["sid"])
    g: dict[str, list[str]] = {}
    for r in rows:
        g.setdefault(find(r["sid"]), []).append(r["sid"])
    return g


def leakage(rows: list[dict], split: dict[str, str]) -> dict:
    """Kiểm tra MỌI cặp câu thuộc 2 tập khác nhau (train/val/test)."""
    rs = [r for r in rows if r["sid"] in split]
    norm = {r["sid"]: vi_text.norm_text(r["text"]) for r in rs}
    problems = []
    for i, ra in enumerate(rs):
        for rb in rs[i + 1:]:
            sa, sb = split[ra["sid"]], split[rb["sid"]]
            if sa == sb:
                continue
            why = ("lời gần giống / chứa nhau" if _near_text(norm[ra["sid"]], norm[rb["sid"]]) else
                   "cùng một file âm thanh" if ra["wav_sha256"] == rb["wav_sha256"] else
                   "bản thu gần giống (đường bao năng lượng)" if _near_audio(ra, rb) else None)
            if why:
                problems.append({"a": ra["sid"], "split_a": sa, "b": rb["sid"], "split_b": sb, "why": why})
    pairs = sum(1 for i, ra in enumerate(rs) for rb in rs[i + 1:] if split[ra["sid"]] != split[rb["sid"]])
    return {"ok": not problems, "pairs_checked": pairs, "problems": problems[:100]}


# ------------------------------------------------------------------ lập kế hoạch (KHÔNG ghi gì)
def plan(vp: VoiceProfile, val_ratio: float = 0.05, min_val: int = 20, seed: int = 11) -> dict:
    d = vp.data()
    sc = {s["id"]: s for s in vp.script()}
    rows = classify(vp, d, sc)
    clean = [r for r in rows if r["category"] == "clean"]
    meta = d.get("split_meta") or {}
    old = d.get("splits") or {}
    locked = set(meta.get("test_locked", [])) | {k for k, v in old.items() if v == "test"}
    groups = groups_of(rows)                       # nhóm theo MỌI câu đã duyệt (kể cả câu bị loại)
    clean_ids = {r["sid"] for r in clean}
    by_id = {r["sid"]: r for r in rows}
    split: dict[str, str] = {}
    for g in groups.values():                      # nhóm có câu test đã khóa -> mọi câu sạch của nhóm vào test
        if any(s in locked for s in g):
            for s in g:
                if s in clean_ids:
                    split[s] = "test"

    def eval_ok(g):
        return all(by_id[s]["style"] not in EVAL_EXCLUDE_STYLES and by_id[s]["qc"] != "fail"
                   and "duyet_co_ly_do" not in by_id[s]["flags"] for s in g)
    free = [[s for s in g if s in clean_ids] for g in groups.values() if not any(s in split for s in g)]
    free = [g for g in free if g]
    rng = np.random.default_rng(seed)
    order = [free[i] for i in rng.permutation(len(free))]
    order.sort(key=lambda g: 0 if any(old.get(s) == "val" for s in g) else 1)   # ưu tiên giữ val cũ (ổn định)
    by_style: dict[str, list] = {}
    for g in order:
        by_style.setdefault(by_id[g[0]]["style"], []).append(g)
    inter = []
    while any(by_style.values()):
        for st in sorted(by_style):
            if by_style[st]:
                inter.append(by_style[st].pop(0))
    want_val = max(min_val, int(round(len(clean) * val_ratio)))
    n_val = 0
    for g in inter:
        tgt = "val" if n_val < want_val and eval_ok(g) else "train"
        for s in g:
            split[s] = tgt
        n_val += len(g) if tgt == "val" else 0
    lk = leakage(clean, split)
    cnt = {k: sum(1 for v in split.values() if v == k) for k in SPLITS}
    mins = {k: round(sum(by_id[s]["seconds"] for s, v in split.items() if v == k) / 60, 2) for k in SPLITS}
    excluded = {cat: [{k: r[k] for k in ("sid", "tid", "text", "style", "seconds", "cer", "heard", "qc", "flags")}
                      for r in rows if r["category"] == cat] for cat in ("cer_high", "short", "long", "no_asr")}
    locked_unclean = sorted(s for s in locked if s in by_id and s not in clean_ids)
    return {"rules": CLEAN_RULES, "seed": seed, "val_ratio": val_ratio,
            "approved": len(rows), "approved_minutes": round(sum(r["seconds"] for r in rows) / 60, 2),
            "clean": len(clean), "clean_minutes": round(sum(r["seconds"] for r in clean) / 60, 2),
            "categories": {c: sum(1 for r in rows if r["category"] == c) for c in ("clean", "cer_high", "short", "long", "no_asr")},
            "counts": cnt, "minutes": mins, "split": split, "leakage": lk,
            "test_fixed_sha256": hashlib.sha256(",".join(sorted(s for s, v in split.items() if v == "test")).encode()).hexdigest(),
            "test_locked_not_clean": locked_unclean,
            "flags_in_clean": {f: [r["sid"] for r in clean if f in r["flags"]] for f in ("qc_fail", "duyet_co_ly_do", "near_duplicate")},
            "per_style": {st: {k: sum(1 for r in clean if r["style"] == st and split.get(r["sid"]) == k) for k in SPLITS}
                          for st in sorted({r["style"] for r in clean})},
            "rows": rows, "excluded": excluded}


# ------------------------------------------------------------------ đóng băng / kiểm tra / mở băng
def snapshot(vp: VoiceProfile) -> dict:
    """Mã băm mọi file dữ liệu + từng bản thu mã hóa (.zv) — để chứng minh không có gì bị đổi."""
    d = vp.data()
    takes = {}
    for sid, e in sorted(d["sentences"].items()):
        for t in e["takes"]:
            p = vp._take_path(sid, t["id"])
            takes[f"{sid}/{t['id']}"] = {"zv_sha256": _sha_file(p) if p.exists() else None, "wav_sha256": t["sha256"],
                                         "status": t["status"], "bytes": p.stat().st_size if p.exists() else 0}
    return {"dataset_sha256": _sha_file(vp.f_data), "script_sha256": _sha_file(vp.f_script),
            "profile_consent": vp.profile()["consent"], "takes": takes,
            "n_takes": len(takes), "n_approved": sum(1 for v in takes.values() if v["status"] == "approved")}


def freeze(vp: VoiceProfile, reason: str, p: dict | None = None) -> dict:
    """Ghi <hồ sơ>/freeze/{freeze.json, training_set_v1.json}. Không sửa file nào có sẵn."""
    vp.require_consent()
    if vp.frozen():
        raise VoiceError("Hồ sơ đã đóng băng rồi")
    p = p or plan(vp)
    if not p["leakage"]["ok"]:
        raise VoiceError(f"Còn rò rỉ giữa các tập ({len(p['leakage']['problems'])} chỗ) — không đóng băng")
    fdir = vp.dir / "freeze"
    fdir.mkdir(exist_ok=True)
    snap = snapshot(vp)
    stamp = time.strftime("%Y%m%d_%H%M%S")
    rows = [{**{k: r[k] for k in ("sid", "tid", "text", "style", "trim", "seconds", "cer", "qc", "score",
                                  "speech_level_db", "snr_db", "wav_sha256", "flags")},
             "split": p["split"][r["sid"]], "zv_sha256": snap["takes"][f"{r['sid']}/{r['tid']}"]["zv_sha256"]}
            for r in p["rows"] if r["category"] == "clean"]
    ts = {"schema": "klacut.voice.trainset/1", "profile": vp.id, "version": f"v1_{stamp}", "created": _now(),
          "rules": p["rules"], "seed": p["seed"], "counts": p["counts"], "minutes": p["minutes"],
          "clean": p["clean"], "clean_minutes": p["clean_minutes"], "test_fixed_sha256": p["test_fixed_sha256"],
          "leakage": p["leakage"], "per_style": p["per_style"], "flags_in_clean": p["flags_in_clean"],
          "test_locked_not_clean": p["test_locked_not_clean"], "rows": rows, "excluded": p["excluded"],
          "note": ("Câu trong 'excluded' KHÔNG dùng để huấn luyện. 'short' chỉ dùng khi đã kiểm tra riêng từng câu; "
                   "'cer_high' cần nghe lại (Whisper có thể nghe sai giọng miền Nam).")}
    _atomic(fdir / "training_set_v1.json", ts)
    info = {"schema": "klacut.voice.freeze/1", "version": FREEZE_VERSION, "active": True, "frozen_at": _now(),
            "frozen_by": vp.profile()["consent"]["owner_name"], "reason": reason, "trainset": "training_set_v1.json",
            "trainset_sha256": _sha_file(fdir / "training_set_v1.json"), **snap}
    _atomic(vp.f_freeze, info)
    vp.audit(f"ĐÓNG BĂNG bộ dữ liệu ({snap['n_takes']} bản thu, {snap['n_approved']} đã duyệt; tập sạch {p['clean']} câu "
             f"= {p['clean_minutes']} phút; train/val/test {p['counts']}). Lý do: {reason}")
    return {"freeze": {k: v for k, v in info.items() if k != "takes"}, "trainset": {k: v for k, v in ts.items()
                                                                                    if k not in ("rows", "excluded")}}


def verify(vp: VoiceProfile) -> dict:
    """So từng bản thu + dataset/script với ảnh chụp lúc đóng băng."""
    fi = vp.freeze_info()
    if not fi:
        raise VoiceError("Hồ sơ chưa đóng băng")
    now = snapshot(vp)
    changed = [k for k, v in fi["takes"].items() if now["takes"].get(k, {}).get("zv_sha256") != v["zv_sha256"]]
    added = sorted(set(now["takes"]) - set(fi["takes"]))
    ts_ok = _sha_file(vp.dir / "freeze" / fi["trainset"]) == fi["trainset_sha256"]
    res = {"ok": not changed and not added and now["dataset_sha256"] == fi["dataset_sha256"]
           and now["script_sha256"] == fi["script_sha256"] and ts_ok,
           "takes_checked": len(fi["takes"]), "changed_or_missing": changed[:50], "added": added[:50],
           "dataset_unchanged": now["dataset_sha256"] == fi["dataset_sha256"],
           "script_unchanged": now["script_sha256"] == fi["script_sha256"], "trainset_unchanged": ts_ok}
    return res


def verify_training(vp: VoiceProfile) -> dict:
    """Kiểm phần DÙNG CHO HUẤN LUYỆN / GIỌNG ĐÃ NGHIỆM THU: mọi bản thu (mã hóa) + tập huấn luyện + kịch bản y hệt lúc đóng
    băng. Tách riêng khỏi `verify` (so cả file quản lý dataset.json): file quản lý có thể đổi vì thao tác ngoài luồng
    (vd. cửa sổ phần mềm cũ bấm 'Loại' 1 câu) mà không chạm dữ liệu huấn luyện — báo rõ câu nào đổi trạng thái."""
    fi = vp.freeze_info()
    if not fi:
        raise VoiceError("Hồ sơ chưa đóng băng")
    full = verify(vp)
    now = vp.data()
    status_changed = []
    for key, rec in fi["takes"].items():
        sid, tid = key.split("/", 1)
        tk = next((t for t in (now["sentences"].get(sid) or {}).get("takes", []) if t.get("id") == tid), None)
        if tk is not None and rec.get("status") and tk.get("status") != rec["status"]:
            status_changed.append({"take": key, "luc_dong_bang": rec["status"], "hien_tai": tk.get("status")})
    in_train = {f"{r['sid']}/{r['tid']}" for r in load_trainset(vp).get("rows", [])}
    for x in status_changed:
        x["trong_tap_huan_luyen"] = x["take"] in in_train
    ok = (not full["changed_or_missing"] and not full["added"] and full["trainset_unchanged"]
          and full["script_unchanged"] and not any(x["trong_tap_huan_luyen"] for x in status_changed))
    return {"ok_for_training": ok, "full_freeze_ok": full["ok"], "takes_checked": full["takes_checked"],
            "recordings_unchanged": not full["changed_or_missing"] and not full["added"],
            "trainset_unchanged": full["trainset_unchanged"], "script_unchanged": full["script_unchanged"],
            "dataset_file_unchanged": full["dataset_unchanged"], "status_changed": status_changed}


def unfreeze(vp: VoiceProfile, reason: str) -> dict:
    """Mở băng (hoàn tác). Giữ lại toàn bộ hồ sơ đóng băng cũ trong freeze/history/ để đối chiếu."""
    fi = vp.freeze_info()
    if not fi:
        raise VoiceError("Hồ sơ chưa đóng băng")
    if not (reason or "").strip():
        raise VoiceError("Cần ghi lý do mở băng")
    hist = vp.dir / "freeze" / "history"
    hist.mkdir(exist_ok=True)
    stamp = time.strftime("%Y%m%d_%H%M%S")
    _atomic(hist / f"freeze_{stamp}.json", fi)
    fi.update(active=False, unfrozen_at=_now(), unfreeze_reason=reason.strip())
    _atomic(vp.f_freeze, fi)
    vp.audit(f"MỞ BĂNG bộ dữ liệu. Lý do: {reason.strip()}")
    return {"unfrozen_at": fi["unfrozen_at"]}


def load_trainset(vp: VoiceProfile) -> dict:
    fi = vp.freeze_info()
    if not fi:
        raise VoiceError("Chưa đóng băng — chưa có tập huấn luyện cố định")
    return json.loads((vp.dir / "freeze" / fi["trainset"]).read_text(encoding="utf-8"))
