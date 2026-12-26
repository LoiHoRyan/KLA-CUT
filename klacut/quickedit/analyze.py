"""Phân tích video / ảnh thật cho Quick Edit (MediaAnalysisService, Mốc 2).

Đo trực tiếp từ khung hình đã giải mã (FFmpeg -> numpy), KHÔNG dùng dữ liệu mẫu:
- độ sáng, tương phản, độ nét (phương sai Laplacian), chuyển động (sai khác khung),
- rung (độ giật của chuyển động toàn khung, ước lượng bằng tương quan pha giữa 2 khung liên tiếp),
- cảnh đen, cảnh đứng hình, điểm cắt cảnh (khác biệt histogram), âm lượng (RMS) và đoạn im lặng.
Kết quả: các đoạn ứng viên (2–5 s, không vắt qua điểm cắt) kèm điểm chất lượng 0..1 và lý do bằng tiếng Việt.

Giới hạn (nói rõ): đây là phân tích tín hiệu hình / tiếng; CHƯA nhận biết nội dung (người, sản phẩm, hành động) —
phần "hiểu nội dung" thuộc mốc sau. Lưu đệm theo vân tay file trong ~/.klacut/cache/qe_analysis.
"""
from __future__ import annotations

import json
import os
from pathlib import Path

import numpy as np

from ..util import find_binary, home_dir, run

VERSION = 3
FPS = 5.0                 # số khung lấy mẫu mỗi giây
W, H = 320, 180           # khung phân tích (độ nét); chuyển động / rung dùng 160x90
SEG_MIN, SEG_MAX, SEG_DEF = 2.0, 5.0, 3.5
SCENE_MIN = 1.0


class AnalysisError(RuntimeError):
    pass


# ---------------------------------------------------------------------------- đọc khung
def sample_fps(duration: float) -> float:
    """5 khung/giây; video dài thì giảm để giữ tối đa ~900 khung (RAM < 250 MB)."""
    return FPS if duration <= 180 else max(0.5, 900.0 / duration)


def _frames(path: str, duration: float, cancelled=None) -> np.ndarray:
    fps = sample_fps(duration)
    cmd = [find_binary("ffmpeg"), "-v", "error", "-threads", "0", "-i", path, "-an", "-sn",
           "-vf", f"fps={fps:.4f},scale={W}:{H}:flags=area,format=gray", "-f", "rawvideo", "-"]
    p = run(cmd, check=False)
    if p.returncode != 0 and not p.stdout:
        err = (p.stderr or b"").decode("utf-8", "replace").strip().splitlines()
        raise AnalysisError("không giải mã được video: " + (err[-1] if err else str(p.returncode)))
    raw = np.frombuffer(p.stdout, dtype=np.uint8)
    n = len(raw) // (W * H)
    if n < 1:
        raise AnalysisError("video không có khung hình đọc được")
    return raw[: n * W * H].reshape(n, H, W).astype(np.float32) / 255.0


def _image(path: str) -> np.ndarray:
    p = run([find_binary("ffmpeg"), "-v", "error", "-i", path, "-frames:v", "1", "-vf",
             f"scale={W}:{H}:flags=area,format=gray", "-f", "rawvideo", "-"], check=False)
    raw = np.frombuffer(p.stdout or b"", dtype=np.uint8)
    if len(raw) < W * H:
        raise AnalysisError("không đọc được ảnh")
    return raw[: W * H].reshape(1, H, W).astype(np.float32) / 255.0


def _laplacian_var(f: np.ndarray) -> np.ndarray:
    lap = (-4 * f[:, 1:-1, 1:-1] + f[:, :-2, 1:-1] + f[:, 2:, 1:-1] + f[:, 1:-1, :-2] + f[:, 1:-1, 2:])
    return lap.reshape(len(f), -1).var(axis=1)


def _shift(a: np.ndarray, b: np.ndarray) -> tuple[float, float]:
    """Dịch chuyển toàn khung giữa 2 khung (tương quan pha), đơn vị: điểm ảnh của khung 160x90."""
    fa, fb = np.fft.fft2(a), np.fft.fft2(b)
    r = fa * np.conj(fb)
    r /= np.abs(r) + 1e-9
    c = np.abs(np.fft.ifft2(r))
    y, x = np.unravel_index(int(np.argmax(c)), c.shape)
    if y > a.shape[0] // 2:
        y -= a.shape[0]
    if x > a.shape[1] // 2:
        x -= a.shape[1]
    return float(x), float(y)


def _audio(path: str, duration: float) -> dict:
    from ..analysis import read_pcm
    try:
        x = read_pcm(path, 0.0, None, 16000)
    except Exception as e:
        return {"has_audio": False, "error": str(e)[:200]}
    if x.size < 1600:
        return {"has_audio": False}
    hop = 8000                                           # 0.5 s
    n = len(x) // hop
    if n < 1:
        return {"has_audio": True, "db": [], "hop": 0.5, "mean_db": None, "silent_ratio": None}
    rms = np.sqrt((x[: n * hop].reshape(n, hop).astype(np.float64) ** 2).mean(axis=1) + 1e-12)
    db = 20 * np.log10(rms + 1e-9)
    return {"has_audio": True, "db": [round(float(v), 1) for v in db], "hop": 0.5,
            "mean_db": round(float(db.mean()), 1), "silent_ratio": round(float((db < -45).mean()), 3)}


# ---------------------------------------------------------------------------- tính chỉ số
def _metrics(fr: np.ndarray) -> dict:
    n = len(fr)
    small = fr.reshape(n, H // 2, 2, W // 2, 2).mean(axis=(2, 4))
    bright = fr.mean(axis=(1, 2))
    contrast = fr.std(axis=(1, 2))
    sharp = _laplacian_var(fr) * 1000.0
    motion = np.zeros(n)
    shift = np.zeros((n, 2))
    hist_d = np.zeros(n)
    hists = np.stack([np.histogram(f, bins=32, range=(0, 1))[0] / f.size for f in small])
    for i in range(1, n):
        motion[i] = float(np.abs(small[i] - small[i - 1]).mean())
        shift[i] = _shift(small[i - 1], small[i])
        hist_d[i] = float(np.abs(hists[i] - hists[i - 1]).sum())
    if n > 1:
        motion[0] = motion[1]
    # rung = phần giật (tần số cao) của chuyển động toàn khung, bỏ phần lia máy đều
    k = 5
    ker = np.ones(k) / k
    jit = np.zeros(n)
    for ax in range(2):
        s = shift[:, ax]
        smooth = np.convolve(np.pad(s, (k // 2, k // 2), mode="edge"), ker, mode="valid")[:n]
        jit += (s - smooth) ** 2
    jitter = np.sqrt(jit)
    return {"bright": bright, "contrast": contrast, "sharp": sharp, "motion": motion, "jitter": jitter,
            "hist_d": hist_d, "thumb": small[:, ::5, ::5]}


def _cuts(m: dict, duration: float, fps: float = FPS) -> list:
    d = m["hist_d"]
    if len(d) < 3:
        return []
    med = float(np.median(d[1:])) + 1e-6
    thr = max(0.35, med * 8)
    cand = [i for i in range(1, len(d)) if d[i] > thr and m["motion"][i] > 0.03]
    out, last = [], 0.0
    for i in cand:
        t = round(i / fps, 2)
        if t - last >= SCENE_MIN and duration - t >= SCENE_MIN * 0.5:
            out.append(t)
            last = t
    return out


def _flags_and_score(sl: dict, ref_sharp: float, ref_jit: float) -> tuple[float, list, list]:
    b, c = float(np.mean(sl["bright"])), float(np.mean(sl["contrast"]))
    s, mo, j = float(np.median(sl["sharp"])), float(np.mean(sl["motion"])), float(np.mean(sl["jitter"]))
    good, bad = [], []
    if b < 0.06 and c < 0.03:
        return 0.0, [], ["cảnh đen"]
    q_sharp = float(np.clip(s / max(ref_sharp, 1e-6), 0, 1))
    if q_sharp >= 0.7:
        good.append("rõ nét")
    elif q_sharp < 0.35:
        bad.append("mờ")
    q_expo = float(np.clip(1.0 - abs(b - 0.5) * 2.2, 0, 1))
    if b < 0.18:
        bad.append("thiếu sáng")
        q_expo *= 0.5
    elif b > 0.88 and c < 0.12:
        bad.append("quá sáng")
        q_expo *= 0.5
    else:
        good.append("đủ sáng")
    if c < 0.05:
        bad.append("ít tương phản")
    q_stab = float(np.clip(1.0 - j / max(ref_jit, 0.8), 0, 1))
    if j > max(ref_jit, 0.8):
        bad.append("rung")
    elif j < 0.6:
        good.append("ổn định")
    if mo < 0.002:
        q_mot = 0.45                                      # đứng hình: hạ điểm, KHÔNG loại (có thể có giá trị nội dung)
        bad.append("gần như đứng hình")
    elif mo < 0.05:
        q_mot = 1.0
        good.append("chuyển động mượt")
    else:
        q_mot = float(np.clip(1.0 - (mo - 0.05) * 6, 0.2, 1))
        if mo > 0.12:
            bad.append("chuyển động gắt")
    score = 0.35 * q_sharp + 0.25 * q_expo + 0.2 * q_stab + 0.2 * q_mot
    return round(float(np.clip(score, 0, 1)), 3), good, bad


def _segments(m: dict, cuts: list, duration: float, ref_sharp: float, ref_jit: float, fps: float = FPS) -> list:
    n = len(m["bright"])
    bounds = [0.0] + cuts + [duration]
    segs = []
    for si in range(len(bounds) - 1):
        a, b = bounds[si], bounds[si + 1]
        L = b - a
        if L < SEG_MIN * 0.75:
            continue
        win = min(SEG_DEF, L) if L < SEG_MAX * 1.6 else SEG_DEF
        starts = [a + (L - win) / 2] if L < SEG_MAX * 1.6 else list(np.arange(a, b - win + 1e-6, 1.0))
        cands = []
        for t0 in starts:
            i0, i1 = int(t0 * fps), max(int((t0 + win) * fps), int(t0 * fps) + 1)
            i1 = min(i1, n)
            if i1 - i0 < 1:
                continue
            sl = {k: m[k][i0:i1] for k in ("bright", "contrast", "sharp", "motion", "jitter")}
            sc, good, bad = _flags_and_score(sl, ref_sharp, ref_jit)
            cands.append((sc, round(float(t0), 2), round(float(t0 + win), 2), good, bad, i0, i1))
        cands.sort(key=lambda x: -x[0])
        picked = []
        for cnd in cands:                                  # không chồng nhau trong cùng cảnh
            if all(cnd[2] <= p[1] + 1e-6 or cnd[1] >= p[2] - 1e-6 for p in picked):
                picked.append(cnd)
        for sc, t0, t1, good, bad, i0, i1 in sorted(picked, key=lambda x: x[1]):
            th = m["thumb"][(i0 + i1) // 2]
            segs.append({"scene": si, "start": t0, "end": t1, "score": sc, "good": good, "bad": bad,
                         "sig": [round(float(v), 3) for v in th.ravel()]})
    return segs


def _cache_path(fp: str) -> Path:
    return home_dir() / "cache" / "qe_analysis" / f"{fp}_v{VERSION}.json"


def analyze_source(src: dict, cancelled=None) -> dict:
    """Phân tích 1 nguồn (dict nguồn của Quick Edit). Trả về dict kết quả; có lưu đệm."""
    if src.get("status") != "ok":
        raise AnalysisError(f"{src.get('name')}: file lỗi hoặc thiếu")
    fp = src.get("fp") or ""
    path, kind, dur = src["path"], src["kind"], float(src.get("duration") or 0)
    if kind == "audio":
        res = {"kind": "audio", "audio": _audio(path, dur), "duration": dur}
    else:
        fr = _image(path) if kind == "image" else _frames(path, dur, cancelled)
        m = _metrics(fr)
        if kind == "image":
            res = {"kind": "image", "frames": 1, "cuts": [], "duration": 0.0,
                   "raw": {"sharp_p90": float(m["sharp"][0]), "jitter_med": 0.0},
                   "curves": {k: [round(float(m[k][0]), 4)] for k in ("bright", "contrast", "sharp", "motion",
                                                                        "jitter")},
                   "_thumbs": m["thumb"]}
        else:
            fps = sample_fps(dur)
            dur = dur or len(fr) / fps
            cuts = _cuts(m, dur, fps)
            res = {"kind": "video", "frames": int(len(fr)), "fps": fps, "duration": dur, "cuts": cuts,
                   "raw": {"sharp_p90": float(np.percentile(m["sharp"], 90)),
                           "jitter_med": float(np.median(m["jitter"]))},
                   "curves": {k: [round(float(v), 4) for v in m[k]] for k in
                              ("bright", "contrast", "sharp", "motion", "jitter")},
                   "_thumbs": m["thumb"]}
            res["audio"] = _audio(path, dur) if src.get("has_audio") else {"has_audio": False}
    res.update(version=VERSION, fp=fp, name=src["name"])
    return res


def finalize(results: dict) -> dict:
    """Chấm điểm đoạn ứng viên theo thang chung của cả lô (độ nét / rung tương đối giữa các nguồn)."""
    vids = [r for r in results.values() if r.get("kind") == "video"]
    ref_sharp = float(np.median([r["raw"]["sharp_p90"] for r in vids])) if vids else 1.0
    ref_jit = float(np.percentile([r["raw"]["jitter_med"] for r in vids], 75)) * 2.0 if vids else 1.0
    for r in results.values():
        if r.get("kind") not in ("video", "image"):
            continue
        if "segments" in r and r.get("ref") == [round(ref_sharp, 4), round(ref_jit, 4)]:
            continue
        cv = {k: np.array(v, dtype=np.float32) for k, v in r["curves"].items()}
        th = r.get("_thumbs")
        if th is None:
            th = np.zeros((len(cv["bright"]), 9, 16), dtype=np.float32)
        if r["kind"] == "image":
            cv["motion"] = np.array([0.01], dtype=np.float32)             # ảnh tĩnh: không tính là đứng hình
            sc, good, bad = _flags_and_score(cv, ref_sharp, max(ref_jit, 1.0))
            good = [x for x in good if x != "chuyển động mượt"]
            r["segments"] = [{"scene": 0, "start": 0.0, "end": 3.0, "score": sc,
                              "good": good, "bad": bad, "sig": [round(float(v), 3) for v in th[0].ravel()]}]
        else:
            m = {**cv, "thumb": th}
            r["segments"] = _segments(m, r["cuts"], float(r["duration"]), ref_sharp, ref_jit,
                                      float(r.get("fps", FPS)))
        r["ref"] = [round(ref_sharp, 4), round(ref_jit, 4)]
    return results


def save_cache(res: dict) -> None:
    if not res.get("fp"):
        return
    p = _cache_path(res["fp"])
    p.parent.mkdir(parents=True, exist_ok=True)
    data = {k: v for k, v in res.items() if k not in ("_thumbs", "segments", "ref")}
    if "_thumbs" in res:
        data["_thumbs_list"] = np.asarray(res["_thumbs"]).round(3).tolist()
    tmp = p.with_name(p.name + f".{os.getpid()}.tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, p)


def load_cached(src: dict) -> dict | None:
    fp = src.get("fp")
    if not fp:
        return None
    p = _cache_path(fp)
    if not p.is_file():
        return None
    try:
        d = json.loads(p.read_text(encoding="utf-8"))
    except ValueError:
        return None
    if "_thumbs_list" in d:
        d["_thumbs"] = np.array(d.pop("_thumbs_list"), dtype=np.float32)
    return d


def analyze_all(sources: list, progress=None, cancelled=None) -> tuple[dict, list]:
    """Phân tích các nguồn video / ảnh dùng được. Trả về ({id nguồn: kết quả}, [lỗi])."""
    todo = [s for s in sources if s.get("status") == "ok" and s.get("kind") in ("video", "image")]
    out, errors = {}, []
    for i, s in enumerate(todo):
        if cancelled and cancelled():
            break
        if progress:
            progress(i, len(todo), s["name"])
        r = load_cached(s)
        if r is None:
            try:
                r = analyze_source(s, cancelled)
            except AnalysisError as e:
                errors.append({"id": s["id"], "name": s["name"], "error": str(e)})
                continue
            save_cache(r)
        out[s["id"]] = r
    if progress:
        progress(len(todo), len(todo), "")
    finalize(out)
    return out, errors


def summary(res: dict) -> dict:
    """Tóm tắt gọn để lưu vào qe.json / hiển thị (không kèm đường cong)."""
    segs = res.get("segments", [])
    best = max((s["score"] for s in segs), default=0.0)
    flags = sorted({b for s in segs for b in s["bad"]})
    return {"kind": res.get("kind"), "scenes": len(res.get("cuts", [])) + 1 if res.get("kind") == "video" else 1,
            "candidates": len(segs), "best": best, "flags": flags,
            "audio_db": (res.get("audio") or {}).get("mean_db"),
            "frames": res.get("frames"), "version": res.get("version")}
