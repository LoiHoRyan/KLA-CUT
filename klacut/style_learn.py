"""HỌC PHONG CÁCH DỰNG (Mốc 4) — AI LOCAL mặc định, không gọi cloud.

Đo bằng tín hiệu (FFmpeg + numpy) trước; Qwen3-VL / Whisper chỉ gọi khi cần (phụ đề, cấu trúc) và luôn qua hàng đợi
GPU (gpu_guard, có nhường GPU). Mỗi nhóm trả: số đo + "evidence" (bằng chứng đo được) + "confidence" + "exec" (thông
số KLACUT thực thi được). Không khẳng định điều không đo / thấy được (font, tên plugin chuyển cảnh, nhạc gốc…).

Nguồn: file video (MP4/MOV), video tham chiếu đã tải (reference.py), DỰ ÁN KLACUT cũ (đọc dữ liệu thật, chỉ đọc).
Gemini (cloud) chỉ chạy qua analyze_gemini(confirm_paid=True) — không tự chuyển sang cloud khác khi lỗi.
"""
from __future__ import annotations

import json
import re
import subprocess
import sys
import time
from pathlib import Path

import numpy as np

from . import style_preset as SP
from .util import find_binary

FPS = 10.0          # tốc độ lấy mẫu để đo tín hiệu
VL_TYPO_MAX = 3    # số khung tối đa mỗi lần gửi Qwen3-VL (vừa ngữ cảnh 4096 token mặc định của Ollama)
SAME_SHOT = 0.48    # ngưỡng 'cùng cảnh' (đo trên quảng cáo ZCT024 + vlog 0220 + bản dựng nghiệm thu)
W, H = 96, 54       # khung thu nhỏ để đo (đủ cho cắt cảnh / màu / chuyển động)


class LearnError(RuntimeError):
    pass


def _cf():
    return getattr(subprocess, "CREATE_NO_WINDOW", 0)


# ============================================================================ đọc khung hình thu nhỏ
def decode(path: str, fps: float = FPS, max_s: float = 600.0, cancel=None) -> tuple[np.ndarray, float]:
    """Toàn bộ video ở fps thấp, 96x54 RGB float32 [0..1]. Trả (frames[N,H,W,3], fps)."""
    cmd = [find_binary("ffmpeg"), "-v", "error", "-t", f"{max_s:.1f}", "-i", path, "-an", "-vf",
           f"fps={fps},scale={W}:{H}:flags=area", "-pix_fmt", "rgb24", "-f", "rawvideo", "-"]
    p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, creationflags=_cf())
    chunks = []
    fsz = W * H * 3
    while True:
        b = p.stdout.read(fsz * 50)
        if not b:
            break
        chunks.append(b)
        if cancel and cancel():
            p.kill()
            raise LearnError("Đã hủy")
    p.stdout.close()
    err = p.stderr.read()
    p.stderr.close()
    p.wait()
    raw = b"".join(chunks)
    n = len(raw) // fsz
    if n < 2:
        raise LearnError(f"Không đọc được khung hình: {err.decode('utf-8', 'replace')[-300:]}")
    return np.frombuffer(raw[:n * fsz], dtype=np.uint8).reshape(n, H, W, 3).astype(np.float32) / 255.0, fps


def _luma(f):
    return f[..., 0] * 0.299 + f[..., 1] * 0.587 + f[..., 2] * 0.114


def _hist(f, bins=8):
    q = np.clip((f * bins).astype(int), 0, bins - 1)
    idx = q[..., 0] * bins * bins + q[..., 1] * bins + q[..., 2]
    h = np.bincount(idx.ravel(), minlength=bins ** 3).astype(np.float32)
    return h / h.sum()


# ============================================================================ 2.1 + 2.2 cắt cảnh & chuyển cảnh
def cuts_and_transitions(frames: np.ndarray, fps: float) -> dict:
    """Chỗ nối cảnh + loại chuyển cảnh, đo bằng tín hiệu:
    - Phát hiện: khoảng cách histogram màu giữa khung trước và sau (±0,3 s) có đỉnh rõ -> đổi cảnh (chuyển động
      trong cùng cảnh giữ histogram gần như cũ nên không bị tính).
    - Phân loại: thay đổi dồn vào 1 khung -> cắt thẳng; trải đều ≥ 3 khung -> hòa tan (crossfade);
      độ sáng tụt ~0 giữa chừng -> qua đen (dip); vọt ~1 -> chớp trắng (flash).
    Zoom / whip chỉ thấy như chuyển động mạnh — không khẳng định tên hiệu ứng / plugin."""
    L = _luma(frames)
    n = len(frames)
    d = np.zeros(n)
    d[1:] = np.abs(L[1:] - L[:-1]).mean(axis=(1, 2))
    hists = np.array([_hist(f) for f in frames])
    meanl = L.mean(axis=(1, 2))
    k = max(2, int(round(fps * 0.3)))
    hd = np.zeros(n)
    for i in range(k, n - k):
        hd[i] = 0.5 * np.abs(hists[i - k] - hists[i + k]).sum()
    events = []
    i = k
    while i < n - k:
        if hd[i] <= 0.28:
            i += 1
            continue
        j = i
        while j + 1 < n - k and hd[j + 1] > 0.28:            # cả vùng đổi cảnh liền nhau = MỘT chỗ nối
            j += 1
        a, b = max(1, i - k), min(n - 1, j + k)
        win = d[a:b + 1]
        tot = float(win.sum()) + 1e-9
        top = float(win.max())
        c = int(np.argmax(win)) + a
        seg = meanl[a:b + 1]
        span_f = max(0, (j - i + 1) - 2 * k)                 # độ dài vùng trừ phần do cửa sổ so sánh ±k
        if seg.min() < 0.06 and meanl[a] > 0.12 and meanl[b] > 0.12:
            kind = "dip"
        elif seg.max() > 0.92 and meanl[a] < 0.8 and meanl[b] < 0.8:
            kind = "flash"
        elif top > 0.55 * tot and span_f <= 1:
            kind = "cut"
        else:
            kind = "dissolve"
        t = c / fps if kind == "cut" else (i + j) / 2 / fps
        ev = {"t": round(t, 2), "kind": kind, "change": round(float(hd[i:j + 1].max()), 2)}
        if kind != "cut":
            ev["span"] = round(max(span_f, 2) / fps, 2)
        events.append(ev)
        i = j + 1
    events = [e for e in events if 0.2 < e["t"] < n / fps - 0.2]
    return {"events": events, "diff": d, "hists": hists, "meanl": meanl}



def _window(path: str, t: float, half: float = 0.5, fps: float = 30.0) -> np.ndarray:
    cmd = [find_binary("ffmpeg"), "-v", "error", "-ss", f"{max(0.0, t - half):.3f}", "-t", f"{2 * half:.3f}", "-i", path,
           "-an", "-vf", f"fps={fps},scale={W}:{H}:flags=area", "-pix_fmt", "rgb24", "-f", "rawvideo", "-"]
    raw = subprocess.run(cmd, capture_output=True, creationflags=_cf()).stdout
    n = len(raw) // (W * H * 3)
    return np.frombuffer(raw[:n * W * H * 3], dtype=np.uint8).reshape(n, H, W, 3).astype(np.float32) / 255.0



def _ncc(a, b) -> float:
    a = a - a.mean()
    b = b - b.mean()
    return float((a * b).sum() / (np.sqrt((a * a).sum() * (b * b).sum()) + 1e-9))


def same_shot_score(path: str, t: float, gap: float = 0.6, r: int = 8) -> float:
    """Tương quan hình (độ sáng) giữa t-gap và t+gap sau khi dò dịch khung ±r điểm ảnh.
    Cùng cảnh, máy quay lia / rung -> cao (đo trên video thật: 0,52–0,62); hai cảnh hòa tan vào nhau -> thấp (0,32–0,42)."""
    f = _window(path, t, gap, fps=10.0)
    if len(f) < 2:
        return 0.0
    L = _luma(f)
    a, b = L[0], L[-1]
    h, w = a.shape
    best = -1.0
    for dy in range(-r, r + 1, 2):
        for dx in range(-r, r + 1, 2):
            A = a[max(0, dy):h + min(0, dy), max(0, dx):w + min(0, dx)]
            B = b[max(0, -dy):h + min(0, -dy), max(0, -dx):w + min(0, -dx)]
            best = max(best, _ncc(A, B))
    return best

def refine_events(path: str, events: list, duration: float, limit: int = 120) -> list:
    """Phân loại lại từng chỗ nối ở 30 khung/giây (đo 10 khung/giây không tách được cắt thẳng với hòa tan 0,2 s):
    - thay đổi dồn vào ≤ 2 khung liền nhau -> cắt thẳng (thời điểm chính xác tới 1/30 s);
    - trải 3–20 khung -> hòa tan, độ dài = số khung / 30;
    - trải cả cửa sổ 1 s -> 'chậm' (hòa tan dài HOẶC máy quay chuyển động: tín hiệu không phân biệt chắc chắn được,
      ghi rõ, độ tin cậy thấp);
    - tối dần về đen ở cuối video -> 'fade_out' (kết thúc, không tính là chỗ nối).
    Hai chỗ nối cách nhau < 0,7 s là cùng một chỗ (giữ chỗ thay đổi rõ hơn)."""
    out = []
    for e in events[:limit]:
        f = _window(path, e["t"])
        if len(f) < 6:
            out.append(dict(e, act=None))
            continue
        hs = np.array([_hist(x) for x in f])
        h1 = 0.5 * np.abs(hs[1:] - hs[:-1]).sum(axis=1)
        top = float(h1.max())
        act = int((h1 > 0.25 * top).sum())
        ml = _luma(f).mean(axis=(1, 2))
        q = dict(e, act=act, jump=round(top, 2))
        if e["kind"] in ("dip", "flash"):
            pass
        elif ml[-1] < 0.08 and ml[0] > 0.12 and e["t"] > duration - 1.5:
            q["kind"] = "fade_out"
        elif act <= 2:
            q["kind"] = "cut"
            q["t"] = round(max(0.0, e["t"] - 0.5) + (int(np.argmax(h1)) + 1) / 30.0, 2)
            q.pop("span", None)
        elif act <= 20:
            q["kind"] = "dissolve"
            q["span"] = round(act / 30.0, 2)
        else:
            sc = same_shot_score(path, e["t"])
            q["same_shot"] = round(sc, 2)
            if sc >= SAME_SHOT:                      # cùng một cảnh, chỉ máy quay chuyển động -> không phải chỗ nối
                q["kind"] = "motion"
            else:
                q["kind"] = "slow"
                q["span"] = 1.0
        out.append(q)
    merged = []
    for q in sorted(out, key=lambda x: x["t"]):
        if merged and q["t"] - merged[-1]["t"] < 0.7:
            a = merged[-1]
            keep = q if (q.get("jump") or 0) > (a.get("jump") or 0) else a
            if "dissolve" in (a["kind"], q["kind"]) and keep["kind"] != "cut":
                keep = dict(keep, kind="dissolve", span=max(a.get("span") or 0, q.get("span") or 0) or 0.2)
            merged[-1] = keep
        else:
            merged.append(q)
    return merged + [dict(e, act=None) for e in events[limit:]]

def pacing_from_cuts(times: list, duration: float) -> dict:
    bounds = [0.0] + sorted(times) + [duration]
    shots = [b - a for a, b in zip(bounds, bounds[1:]) if b - a > 0.05]
    if not shots:
        shots = [duration]
    arr = np.array(shots)
    med = float(np.median(arr))
    win = max(duration / 10.0, 1e-6)
    curve = []
    for w in range(10):
        a, b = w * win, (w + 1) * win
        c = sum(1 for t in times if a <= t < b)
        curve.append(round(c / win * 60.0, 1))
    m = float(np.median(curve)) if curve else 0.0
    fast = [i for i, c in enumerate(curve) if m > 0 and c > m * 1.5]
    slow = [i for i, c in enumerate(curve) if c < m * 0.5 or (m == 0 and c == 0)]
    pattern = [round(float(s) / med, 3) for s in shots[:12]] if med > 0 and len(shots) >= 4 else []
    return {"shots": len(shots), "shot_avg": round(float(arr.mean()), 2), "shot_median": round(med, 2),
            "shot_min": round(float(arr.min()), 2), "shot_max": round(float(arr.max()), 2),
            "shot_p10": round(float(np.percentile(arr, 10)), 2), "shot_p90": round(float(np.percentile(arr, 90)), 2),
            "cuts_per_min": round(len(times) / max(duration, 1e-6) * 60, 1),
            "short_ratio": round(float((arr < 1.5).mean()), 2), "long_ratio": round(float((arr > 4.0).mean()), 2),
            "curve_cpm": curve, "fast_tenths": fast, "slow_tenths": slow, "pattern": pattern}


# ============================================================================ 2.4 màu
def color_stats(frames: np.ndarray, shot_bounds: list, fps: float) -> dict:
    L = _luma(frames)
    mx, mn = frames.max(axis=3), frames.min(axis=3)
    sat = np.where(mx > 1e-3, (mx - mn) / np.maximum(mx, 1e-3), 0)
    warm = float((frames[..., 0] - frames[..., 2]).mean())
    per_shot = []
    for a, b in zip(shot_bounds, shot_bounds[1:]):
        i0, i1 = int(a * fps), max(int(a * fps) + 1, int(b * fps))
        if i0 < len(L):
            per_shot.append(float(L[i0:i1].mean()))
    pix = frames[:, ::3, ::3].reshape(-1, 3)
    rng = np.random.default_rng(0)
    pix = pix[rng.choice(len(pix), size=min(6000, len(pix)), replace=False)]
    cent = pix[rng.choice(len(pix), 4, replace=False)]
    for _ in range(12):
        lab = np.argmin(((pix[:, None, :] - cent[None]) ** 2).sum(-1), axis=1)
        cent = np.array([pix[lab == k].mean(0) if (lab == k).any() else cent[k] for k in range(4)])
    share = np.bincount(lab, minlength=4) / len(lab)
    dom = [("#%02X%02X%02X" % tuple(int(c * 255) for c in cent[k]), round(float(share[k]), 2))
           for k in np.argsort(-share)]
    return {"luma": round(float(L.mean()), 3), "spread": round(float(L.std(axis=(1, 2)).mean()), 3),
            "saturation": round(float(sat.mean()), 3), "warmth": round(warm, 3),
            "tone": "ấm" if warm > 0.04 else ("lạnh" if warm < -0.04 else "trung tính"),
            "dominant": dom, "consistency": round(1.0 - min(1.0, float(np.std(per_shot)) * 4), 2) if per_shot else 1.0}


# ============================================================================ 2.6 bố cục / chuyển động máy
def _shift(a: np.ndarray, b: np.ndarray) -> tuple[float, float, float]:
    """Dịch chuyển (dx, dy) giữa 2 ảnh xám bằng tương quan pha + độ tin cậy."""
    A, B = np.fft.fft2(a - a.mean()), np.fft.fft2(b - b.mean())
    R = A * np.conj(B)
    R /= np.abs(R) + 1e-9
    r = np.fft.ifft2(R).real
    y, x = np.unravel_index(np.argmax(r), r.shape)
    h, w = a.shape
    dy = y if y <= h // 2 else y - h
    dx = x if x <= w // 2 else x - w
    return float(dx), float(dy), float(r.max())


def camera_motion(frames: np.ndarray, fps: float, shot_bounds: list) -> dict:
    L = _luma(frames)
    step = max(1, int(round(fps * 0.5)))
    pans, zooms, dens = [], [], []
    for a, b in zip(shot_bounds, shot_bounds[1:]):
        i0, i1 = int(a * fps) + 1, int(b * fps) - 1
        for i in range(i0, i1 - step, step):
            f0, f1 = L[i], L[i + step]
            dx, dy, _ = _shift(f0, f1)
            hh, ww = f0.shape[0] // 2, f0.shape[1] // 2
            q = []
            for (ys, xs), (sy, sx) in (((slice(0, hh), slice(0, ww)), (-1, -1)), ((slice(0, hh), slice(ww, None)), (-1, 1)),
                                        ((slice(hh, None), slice(0, ww)), (1, -1)), ((slice(hh, None), slice(ww, None)), (1, 1))):
                qx, qy, _ = _shift(f0[ys, xs], f1[ys, xs])
                q.append(-(qx * sx + qy * sy))
            pans.append(np.hypot(dx, dy) / step * fps / W)          # bề ngang khung / giây
            zooms.append(float(np.mean(q)))
            dens.append(float(np.abs(f1 - f0).mean()))
    if not pans:
        return {"pan_speed": 0.0, "zoom_ratio": 0.0, "motion_density": 0.0, "moving_ratio": 0.0}
    pans, zooms = np.array(pans), np.array(zooms)
    return {"pan_speed": round(float(np.median(pans)), 3),
            "moving_ratio": round(float(((pans > 0.03) | (np.abs(zooms) > 0.5)).mean()), 2),
            "zoom_ratio": round(float((np.abs(zooms) > 0.5).mean()), 2),
            "motion_density": round(float(np.mean(dens)), 3)}


def subjects(path: str, duration: float, n: int = 8) -> dict:
    """Vị trí / cỡ chủ thể từ khuôn mặt (YuNet có sẵn). Không có model -> báo, không đoán."""
    from .quickedit import deep as DP
    times = [duration * (i + 0.5) / n for i in range(n)]
    try:
        frs = DP._frames_bgr(path, times, height=480)
        boxes = []
        for f in frs:
            fh, fw = f.shape[:2]
            fs = DP.detect_faces(f)
            if fs:
                x, y, w, h, _ = max(fs, key=lambda b: b[2] * b[3])
                boxes.append(((x + w / 2) / fw, (y + h / 2) / fh, h / fh))
    except Exception as e:                                   # thiếu YuNet: bỏ phần khuôn mặt, ghi lý do
        return {"faces": None, "error": str(e)[:200]}
    if not boxes:
        return {"faces": 0, "face_ratio": 0.0, "frames": len(times)}
    b = np.array(boxes)
    size = float(np.median(b[:, 2]))
    return {"faces": len(boxes), "face_ratio": round(len(boxes) / len(times), 2), "subject_x": round(float(b[:, 0].mean()), 2),
            "subject_y": round(float(b[:, 1].mean()), 2), "face_h": round(size, 3),
            "shot_size": "cận" if size > 0.22 else ("trung" if size > 0.09 else "toàn")}


# ============================================================================ 2.3 phụ đề (tín hiệu + Qwen3-VL)
def text_bands(frames: np.ndarray) -> dict:
    """Vùng có chữ lặp lại: điểm sáng / tối tương phản mạnh, nhiều cạnh ngang-dọc dày — theo 10 dải ngang."""
    L = _luma(frames)
    gx = np.abs(np.diff(L, axis=2))[:, :-1, :]
    gy = np.abs(np.diff(L, axis=1))[:, :, :-1]
    edge = (gx + gy) > 0.25
    bands = []
    hh = edge.shape[1]
    for k in range(10):
        a, b = int(k * hh / 10), int((k + 1) * hh / 10)
        dens = edge[:, a:b].mean(axis=(1, 2))
        bands.append(round(float((dens > 0.08).mean()), 2))
    best = int(np.argmax(bands))
    pos = "top" if best <= 2 else ("bottom" if best >= 6 else "center")
    return {"bands": bands, "best_band": best, "text_ratio": bands[best], "position_guess": pos,
            "margin_frac": round(1.0 - (best + 0.5) / 10, 2)}


VL_TYPO = """Bạn là chuyên gia dựng video. Đây là {n} khung hình lấy từ MỘT video (theo thứ tự thời gian).
Chỉ trả lời điều NHÌN THẤY trong các khung. Không đoán tên font. Không thấy thì để null.
Trả về DUY NHẤT JSON:
{{"co_phu_de": true/false, "vi_tri": "top|center|bottom|null", "mau_chu": "#RRGGBB|null", "co_vien": true/false/null,
"mau_vien": "#RRGGBB|null", "nen_hop": true/false/null, "mau_nen": "#RRGGBB|null", "chu_hoa": true/false/null,
"so_chu_moi_dong": số|null, "nhan_tu_khoa": true/false/null, "mau_nhan": "#RRGGBB|null",
"co_chu_lon_tieu_de": true/false, "bo_cuc": "mô tả ngắn bố cục và cỡ cảnh (cận/trung/toàn)",
"vung_trong_cho_chu": "top|center|bottom|null", "mo_ta_tung_khung": ["…"], "bang_chung": "dẫn chứng ngắn từ khung nào"}}"""


def vl_frames(path: str, times: list, prompt: str, progress=None, cancel=None) -> dict:
    """Gọi Qwen3-VL (Ollama trên máy) với nhiều khung; qua hàng đợi GPU. Trả JSON hoặc {'error':…}.
    Đo thật (preflight Mốc 4, Ollama 0.40.16, qwen3-vl:8b-instruct): ngữ cảnh mặc định 4096 token; mỗi khung ≈ 1030 token
    BẤT KỂ cỡ ảnh gửi lên (Ollama tự đổi cỡ: 336 px còn ra 4585 token cho 4 khung) -> 4 khung bị HTTP 400 "exceeds the
    available context size". Vì vậy gửi tối đa VL_TYPO_MAX khung (3 khung ≈ 3380 token + trả lời ≤ 600 token < 4096),
    KHÔNG đổi num_ctx (Ollama phải nạp lại model, tốn VRAM / thời gian). Vẫn bị 400 thì thử lại 1 lần với 2 khung."""
    import base64
    import urllib.error
    import urllib.request
    from . import gpu_guard as G
    from .quickedit import deep as DP
    chk = DP.ollama_check()
    if not chk.get("ok"):
        return {"error": chk.get("error") or "Ollama chưa có model Qwen3-VL"}
    st = DP.settings()
    hpx = int(st.get("vl_height", 448))
    if len(times) > VL_TYPO_MAX:                    # trải đều trên các thời điểm được yêu cầu
        idx = [round(i * (len(times) - 1) / (VL_TYPO_MAX - 1)) for i in range(VL_TYPO_MAX)]
        times = [times[i] for i in idx]
    imgs = [b for b in (DP._jpeg(path, t, hpx) for t in times) if b]
    if not imgs:
        return {"error": "không lấy được khung hình"}
    errors = []
    with G.slot("vl", need_mb=0 if DP.ollama_loaded() else None, progress=progress, cancel=cancel):
        for use in (imgs, [imgs[0], imgs[-1]] if len(imgs) > 2 else []):
            if not use:
                break
            body = {"model": st["vl_model"], "stream": False, "format": "json", "keep_alive": "10m",
                    "prompt": prompt.format(n=len(use)), "images": [base64.b64encode(b).decode() for b in use],
                    "options": {"temperature": 0.1, "num_predict": 600}}
            t0 = time.time()
            req = urllib.request.Request(f"{st['ollama_url']}/api/generate", json.dumps(body).encode("utf-8"),
                                         {"Content-Type": "application/json"})
            try:
                with urllib.request.urlopen(req, timeout=st["vl_timeout"]) as r:
                    txt = json.loads(r.read()).get("response", "")
            except urllib.error.HTTPError as e:  # giữ nội dung lỗi của Ollama để biết nguyên nhân
                errors.append(f"HTTP {e.code} ({len(use)} khung cao {hpx}px, {sum(map(len, use)) // 1024} KB): "
                              + e.read().decode("utf-8", "replace")[:300])
                if e.code != 400:
                    break
                continue
            out = DP._parse_vl_json(txt)
            out["_seconds"] = round(time.time() - t0, 1)
            out["_model"] = st["vl_model"]
            out["_frames"] = len(use)
            out["_height"] = hpx
            if errors:
                out["_retry_after"] = errors
            return out
    return {"error": "Qwen3-VL từ chối: " + " | ".join(errors)}


def _hex(v):
    return v.upper() if isinstance(v, str) and re.fullmatch(r"#[0-9A-Fa-f]{6}", v) else None


def typography(path: str, frames: np.ndarray, duration: float, words: list | None, use_vl: bool = True,
               progress=None, cancel=None) -> dict:
    tb = text_bands(frames)
    res = {"signal": tb, "evidence": [f"dải có nét chữ dày nhất: {tb['best_band'] + 1}/10 từ trên xuống "
                                      f"({int(tb['text_ratio'] * 100)}% khung)"]}
    vl = {}
    if use_vl:
        times = [duration * f for f in (0.2, 0.45, 0.7, 0.9)]
        try:
            vl = vl_frames(path, times, VL_TYPO, progress, cancel)
        except Exception as e:                       # Qwen3-VL lỗi: vẫn có số đo tín hiệu, ghi rõ
            vl = {"error": str(e)[:200]}
    res["vl"] = vl
    has = vl.get("co_phu_de") if "error" not in vl else (tb["text_ratio"] > 0.5)
    pos = vl.get("vi_tri") if vl.get("vi_tri") in ("top", "center", "bottom") else tb["position_guess"]
    style = {"position": pos}
    if pos == "bottom":
        style["margin_v"] = int(max(60, min(700, tb["margin_frac"] * 1920 * 0.9))) if tb["best_band"] >= 6 else 160
    for src, dst in (("mau_chu", "color"), ("mau_nhan", "highlight")):
        if _hex(vl.get(src)):
            style[dst] = _hex(vl[src])
    if vl.get("co_vien") is not None:
        style["outline"] = 4 if vl.get("co_vien") else 0
    if vl.get("nen_hop") is not None:
        style["box"] = bool(vl["nen_hop"])
    if vl.get("chu_hoa") is not None:
        style["uppercase"] = bool(vl["chu_hoa"])
    if isinstance(vl.get("so_chu_moi_dong"), (int, float)) and vl["so_chu_moi_dong"] > 0:
        style["max_words"] = int(vl["so_chu_moi_dong"])
    preset = "boxed" if style.get("box") else ("tiktok_pop" if vl.get("nhan_tu_khoa") or style.get("uppercase")
                                               else "clean")
    wps = None
    if words:
        span = max(1e-6, words[-1]["e"] - words[0]["s"])
        wps = round(len(words) / span, 2)
    res.update(has_captions=bool(has), words_per_sec=wps, font_note="Không xác minh được tên font từ video đã render")
    if not use_vl:
        res["evidence"].append("Qwen3-VL không dùng (chỉ số đo tín hiệu — độ tin cậy thấp)")
        vl = {"error": "không dùng"}
    elif "error" not in vl:
        res["evidence"].append(f"Qwen3-VL ({vl.get('_seconds')}s): {str(vl.get('bang_chung') or '')[:160]}")
    else:
        res["evidence"].append(f"Qwen3-VL không chạy: {vl['error']}")
    conf = 0.75 if "error" not in vl else 0.35
    res["exec"] = {"captions": "on" if has else "off", "preset": preset, "style": style}
    res["confidence"] = conf if has is not None else 0.2
    return res


# ============================================================================ 2.5 nhạc
def loudness(path: str) -> float | None:
    p = subprocess.run([find_binary("ffmpeg"), "-hide_banner", "-nostats", "-i", path, "-vn", "-af", "ebur128",
                        "-f", "null", "-"], capture_output=True, text=True, encoding="utf-8", errors="replace",
                       creationflags=_cf())
    m = re.findall(r"I:\s+(-?[\d.]+) LUFS", p.stderr)
    return float(m[-1]) if m else None


def energy_peak(path: str, duration: float) -> float | None:
    """Giây có năng lượng tiếng lớn nhất (gợi ý cao trào)."""
    from .analysis import read_pcm
    try:
        x = read_pcm(path, 0.0, None, 8000)
    except Exception:
        return None
    if x.size < 8000:
        return None
    sec = x[: len(x) // 8000 * 8000].reshape(-1, 8000)
    rms = np.sqrt((sec ** 2).mean(axis=1))
    k = np.convolve(rms, np.ones(3) / 3, mode="same")
    return float(np.argmax(k)) + 0.5


# ============================================================================ phân tích đầy đủ 1 video
def analyze_video(path: str, name: str | None = None, video_type: str = "khác", use_vl: bool = True,
                  use_whisper: bool = True, progress=None, cancel=None, out_dir: Path | None = None) -> dict:
    """AI LOCAL: 7 nhóm -> preset v2 (chưa lưu). Không gọi cloud."""
    from . import media
    from . import reference as R
    say = progress or (lambda s: None)
    t0 = time.time()
    timing = {}
    info = media.probe(path)
    dur = float(info.get("duration") or 0)
    if dur <= 0.5:
        raise LearnError("Video quá ngắn hoặc không đọc được thời lượng")
    out_dir = Path(out_dir) if out_dir else Path(path).with_suffix("").parent
    say("Đo nhịp cắt, BPM, beat (thuật toán có sẵn)…")
    facts = R.measure(path, out_dir)
    timing["measure"] = round(time.time() - t0, 1)
    say("Đọc khung hình thu nhỏ, dò chuyển cảnh…")
    t1 = time.time()
    frames, fps = decode(path, cancel=cancel)
    ct = cuts_and_transitions(frames, fps)
    ct["events"] = refine_events(path, ct["events"], dur)
    fade_out = [e for e in ct["events"] if e["kind"] == "fade_out"]
    motion_ev = [e for e in ct["events"] if e["kind"] == "motion"]
    ct["events"] = [e for e in ct["events"] if e["kind"] not in ("fade_out", "motion")]
    ev_t = [e["t"] for e in ct["events"]]
    # điểm cắt của bộ đo cũ (scene>0.32) chỉ bổ sung khi cách mọi chỗ nối đã phân loại > 0,8 s (tránh đếm đôi 1 lần hòa tan)
    extra = [t for t in (facts.get("cuts") or []) if all(abs(t - x) > 0.8 for x in ev_t)]
    merged = sorted(ev_t + extra)
    timing["signal"] = round(time.time() - t1, 1)
    p = SP.new_preset(name or Path(path).stem, video_type)
    p["engine"] = "local"
    p["sources"] = [{"kind": "video", "path": str(path), "duration": round(dur, 2),
                     "size": f"{info.get('width')}x{info.get('height')}", "fps": info.get("fps")}]
    # 2.1 nhịp
    pc = pacing_from_cuts(merged, dur)
    tgt = pc["shot_median"]
    variation = "deu"
    if pc["pattern"]:
        sd = float(np.std(pc["pattern"]))
        variation = "xen_ke" if sd > 0.35 else "deu"
    p["pacing"].update(pc, confidence=0.9 if pc["shots"] >= 4 else (0.6 if pc["shots"] >= 2 else 0.4),
                       evidence=[f"{pc['shots']} cảnh / {dur:.1f}s, trung vị {tgt}s, {pc['cuts_per_min']} cắt/phút"],
                       exec={"target_shot": tgt, "shot_min": max(0.4, pc["shot_p10"]), "shot_max": pc["shot_p90"],
                             "variation": variation, "pattern": pc["pattern"]})
    if pc["shots"] < 2:
        p["pacing"]["evidence"].append("video quay liền một cảnh — nhịp dựng = cảnh rất dài")
    # 2.2 chuyển cảnh
    kinds = [e["kind"] for e in ct["events"]]
    cnt = {k: kinds.count(k) for k in set(kinds)}
    total = max(1, len(kinds))
    dom = max(cnt, key=cnt.get) if cnt else "cut"
    zmap = {"cut": "none", "dissolve": "x_fade", "dip": "dip", "flash": "flash", "slow": "x_fade"}
    spans = [e.get("span") for e in ct["events"] if e.get("span")]
    tr_exec = {"kind": zmap.get(dom, "none")}
    if spans and dom != "cut":
        tr_exec["duration"] = round(float(np.median(spans)), 2)
    soft = sum(cnt.get(k, 0) for k in ("dissolve", "dip", "flash", "slow"))
    if dom != "cut" and soft:
        tr_exec["every"] = max(1, int(round(total / soft)))
    p["transitions"].update(counts=cnt, dominant=dom, events=ct["events"][:60],
                            confidence=round(min(0.85, 0.3 + 0.1 * len(kinds)), 2) if kinds else 0.2,
                            evidence=[f"{len(kinds)} chỗ nối: " + ", ".join(f"{k} {v}" for k, v in cnt.items())]
                            if kinds else ["không thấy chỗ nối rõ ràng"], exec=tr_exec)
    if cnt.get("slow"):
        p["transitions"]["evidence"].append(f"{cnt['slow']} chỗ đổi chậm ~1 s: hòa tan dài HOẶC máy quay chuyển động "
                                            "(tín hiệu không phân biệt chắc chắn)")
        if dom == "slow":
            p["transitions"]["confidence"] = 0.45
    if motion_ev:
        p["transitions"]["evidence"].append(f"bỏ {len(motion_ev)} chỗ đổi chậm là máy quay chuyển động trong cùng cảnh")
    if fade_out:
        p["transitions"]["ending"] = "fade_out"
        p["transitions"]["evidence"].append(f"kết thúc tối dần về đen ở {fade_out[-1]['t']}s")
    p["unsupported"].append("Không nhận ra tên plugin / preset chuyển cảnh gốc; zoom/whip chỉ thấy như chuyển động mạnh")
    # 2.4 màu
    bounds = [0.0] + merged + [dur]
    col = color_stats(frames, bounds, fps)
    p["color"].update(col, confidence=0.85,
                      evidence=[f"sáng {col['luma']}, tương phản {col['spread']}, bão hòa {col['saturation']}, "
                                f"tông {col['tone']}, đồng đều {col['consistency']}"],
                      exec={"mode": "match", "target": {"luma": col["luma"], "spread": col["spread"],
                                                        "sat": col["saturation"]}})
    if abs(col["warmth"]) > 0.04:
        p["unsupported"].append(f"Nhiệt độ màu ({col['tone']}) chỉ ghi nhận — KLACUT chưa có chỉnh nhiệt độ màu theo cảnh")
    # 2.6 bố cục
    say("Đo chuyển động máy, vị trí chủ thể…")
    t2 = time.time()
    cam = camera_motion(frames, fps, bounds)
    sub = subjects(path, dur)
    aspect = facts.get("aspect")
    motion = "all" if cam["moving_ratio"] > 0.45 or cam["zoom_ratio"] > 0.3 else ("images" if cam["moving_ratio"] > 0.15
                                                                                   else "none")
    p["layout"].update(aspect=aspect, camera=cam, subject=sub, confidence=0.7,
                       evidence=[f"chuyển động máy {int(cam['moving_ratio'] * 100)}% mẫu, zoom {int(cam['zoom_ratio'] * 100)}%",
                                 f"khuôn mặt: {sub.get('faces')} / cỡ cảnh {sub.get('shot_size', '?')}"],
                       exec={"motion": motion, "aspect": aspect})
    timing["layout"] = round(time.time() - t2, 1)
    # Whisper (lời nói) cho phụ đề + cấu trúc
    words = []
    if use_whisper and info.get("has_audio"):
        say("Whisper chép lời (trên máy, qua hàng đợi GPU)…")
        t3 = time.time()
        try:
            from . import gpu_guard as G
            from .transcribe import transcribe_range
            with G.slot("whisper", progress=progress, cancel=cancel):
                words = transcribe_range(path, 0.0, min(dur, 600.0))
        except Exception as e:                   # thiếu Whisper / lỗi GPU: ghi rõ, không đoán lời
            p["structure"].setdefault("evidence", []).append(f"Whisper không chạy: {str(e)[:150]}")
        timing["whisper"] = round(time.time() - t3, 1)
    # 2.3 phụ đề
    say("Phụ đề & chữ: dò vùng chữ + Qwen3-VL đọc khung…")
    t4 = time.time()
    ty = typography(path, frames, dur, words, use_vl=use_vl, progress=progress, cancel=cancel)
    p["typography"].update(ty)
    timing["typography"] = round(time.time() - t4, 1)
    # 2.5 nhạc
    say("Nhạc: BPM, beat, độ lớn…")
    lufs = loudness(path) if info.get("has_audio") else None
    peak = energy_peak(path, dur) if info.get("has_audio") else None
    speech_ratio = None
    if words:
        speech_ratio = round(sum(w["e"] - w["s"] for w in words) / dur, 2)
    bpm, conf_b, onb = facts.get("bpm"), facts.get("beat_conf"), facts.get("cuts_on_beat")
    beat_sync = bool(onb is not None and onb >= 0.6 and len(merged) >= 4)
    mvol = 0.22 if (speech_ratio or 0) > 0.25 else 0.5
    p["music"].update(bpm=bpm, beat_conf=conf_b, cuts_on_beat=onb, lufs=lufs, climax_s=peak, speech_ratio=speech_ratio,
                      confidence=0.7 if bpm else 0.3,
                      evidence=[f"BPM {bpm} (tin cậy {conf_b}), cắt trúng beat {onb}, {lufs} LUFS, lời nói {speech_ratio}"],
                      exec={"music_volume": mvol, "beat_sync": beat_sync})
    p["unsupported"].append("Không chép nhạc của video mẫu sang video mới (chỉ học BPM / nhịp / độ lớn)")
    # 2.7 cấu trúc
    sections, hook_s, cta = structure_from(words, dur, pc, peak)
    p["structure"].update(sections=sections, transcript=" ".join(w["w"] for w in words)[:1500] if words else "",
                          confidence=0.6 if words else 0.3,
                          evidence=p["structure"].get("evidence", []) + [f"{len(words)} chữ Whisper; hook {hook_s}s; CTA "
                                                                         f"{'có' if cta else 'không thấy'}"],
                          exec={"hook_first": True, "hook_s": hook_s, "cta_end": cta})
    vl = p["typography"].get("vl") or {}
    if vl.get("mo_ta_tung_khung"):
        p["structure"]["frames_vl"] = [str(x)[:160] for x in vl["mo_ta_tung_khung"]][:6]
    if vl.get("vung_trong_cho_chu"):
        p["layout"]["text_space"] = vl["vung_trong_cho_chu"]
    if vl.get("bo_cuc"):
        p["layout"]["vl_note"] = str(vl["bo_cuc"])[:200]
    if facts.get("sheet"):
        p["_sheet"] = facts["sheet"]
    timing["total"] = round(time.time() - t0, 1)
    p["timing"] = timing
    return SP.normalize({**p, "timing": timing, "_sheet": p.get("_sheet")})


CTA_WORDS = ("đăng ký", "subscribe", "follow", "theo dõi", "inbox", "liên hệ", "mua ngay", "đặt hàng", "link",
             "gọi ngay", "nhắn tin", "chốt đơn", "hotline", "ghé", "like", "share")


def structure_from(words: list, dur: float, pc: dict, peak: float | None) -> tuple[list, float, bool]:
    hook_s = round(min(3.0, max(1.0, dur * 0.1)), 2)
    text_end = " ".join(w["w"] for w in words if w["s"] > dur * 0.75).lower() if words else ""
    cta = any(k in text_end for k in CTA_WORDS)
    secs = [{"role": "hook", "start": 0.0, "end": round(hook_s / dur, 3), "note": "3 giây đầu"},
            {"role": "giới thiệu", "start": round(hook_s / dur, 3), "end": 0.3}]
    if peak and 0.35 < peak / dur < 0.9:
        c = round(peak / dur, 3)
        secs += [{"role": "nội dung chính", "start": 0.3, "end": max(0.31, c - 0.08)},
                 {"role": "cao trào", "start": max(0.31, c - 0.08), "end": min(0.95, c + 0.08),
                  "note": f"năng lượng tiếng lớn nhất ~{peak:.0f}s"}]
        last = min(0.95, c + 0.08)
    else:
        secs.append({"role": "nội dung chính", "start": 0.3, "end": 0.85})
        last = 0.85
    secs.append({"role": "CTA" if cta else "kết thúc", "start": last, "end": 1.0,
                 "note": "có lời kêu gọi" if cta else ""})
    return secs, hook_s, cta


# ============================================================================ 1C: học từ dự án KLACUT cũ (chỉ đọc)
def from_project(project_dir: str, name: str | None = None) -> dict:
    pj = json.loads((Path(project_dir) / "project.json").read_text(encoding="utf-8"))
    from . import project as P
    tracks = pj.get("tracks") or []
    vtr = next((t for t in tracks if t.get("kind") == "video"), {"clips": []})
    v1 = sorted(vtr["clips"], key=lambda c: c["start"])
    if not v1:
        raise LearnError("Dự án không có clip trên track video chính")
    durs = [P.clip_duration(c) for c in v1]
    end = max(P.clip_end(c) for c in v1)
    cuts = [round(float(c["start"]), 2) for c in v1[1:]]
    p = SP.new_preset(name or f"Từ dự án {pj.get('name') or Path(project_dir).name}", "khác")
    p["engine"] = "project"
    p["sources"] = [{"kind": "project", "path": str(Path(project_dir).resolve()), "name": pj.get("name")}]
    pc = pacing_from_cuts(cuts, end)
    p["pacing"].update(pc, confidence=1.0, evidence=[f"{len(v1)} clip trên timeline (dữ liệu dự án thật)"],
                       exec={"target_shot": pc["shot_median"], "shot_min": max(0.4, pc["shot_p10"]),
                             "shot_max": pc["shot_p90"], "pattern": pc["pattern"],
                             "variation": "xen_ke" if np.std(pc["pattern"] or [1]) > 0.35 else "deu"})
    trs = [c.get("trans_in") for c in v1[1:] if c.get("trans_in")]
    kinds = [t["kind"] for t in trs]
    ex = {"kind": max(set(kinds), key=kinds.count) if kinds else "none"}
    if trs:
        ex["duration"] = round(float(np.median([t.get("duration", 0.35) for t in trs])), 2)
        ex["every"] = max(1, int(round((len(v1) - 1) / len(trs))))
    p["transitions"].update(counts={k: kinds.count(k) for k in set(kinds)}, dominant=ex["kind"], confidence=1.0,
                            evidence=[f"{len(trs)}/{len(v1) - 1} chỗ nối có chuyển cảnh"], exec=ex)
    cap = pj.get("captions") or {}
    st = cap.get("style") or {}
    items = cap.get("items") or []
    tex = {"captions": "on" if items else "off"}
    keep = {k: st[k] for k in ("position", "margin_v", "size", "color", "highlight", "outline", "box", "uppercase",
                               "max_words") if k in st}
    if keep:
        tex["style"] = keep
    from .subtitles import CAPTION_PRESETS
    best, score = None, -1
    for k, v in CAPTION_PRESETS.items():
        s = sum(1 for kk, vv in v.items() if st.get(kk) == vv)
        if s > score:
            best, score = k, s
    if items and best:
        tex["preset"] = best
    p["typography"].update(items=len(items), confidence=1.0 if items else 0.6,
                           evidence=[f"{len(items)} dòng phụ đề, kiểu gần nhất {best}"], exec=tex)
    adj = [c.get("color_adjust") for c in v1 if c.get("color_adjust")]
    luts = [c.get("lut", {}).get("name") for c in v1 if c.get("lut")]
    cex = {"mode": "none"}
    if adj:
        cex = {"mode": "values", "values": {k: round(float(np.median([a.get(k, d) for a in adj])), 3)
                                            for k, d in (("brightness", 0.0), ("contrast", 1.0), ("saturation", 1.0))}}
    p["color"].update(luts=luts, adjusted=len(adj), confidence=1.0,
                      evidence=[f"{len(adj)} clip chỉnh màu, LUT {sorted(set(luts)) or 'không'}"], exec=cex)
    mus = [c for t in tracks if t.get("kind") == "audio" for c in t["clips"] if c.get("role") == "music"]
    voice = [c for t in tracks if t.get("kind") == "audio" for c in t["clips"] if c.get("role") == "voice"]
    mex = {}
    if mus:
        mex["music_volume"] = round(float(np.median([c.get("volume", 1) for c in mus])), 3)
    vols = sorted({round(c.get("volume", 1), 2) for c in v1})
    if voice:
        mex["source_audio"] = "mute" if vols == [0.0] else ("low" if vols and vols[0] < 0.5 else "keep")
    p["music"].update(music_clips=len(mus), voice_clips=len(voice), duck=pj["settings"].get("duck"), confidence=0.9,
                      evidence=[f"{len(mus)} clip nhạc, {len(voice)} clip giọng, tiếng gốc V1 {vols}"], exec=mex)
    kb = [c for c in v1 if c.get("kenburns")]
    mv = "none" if not kb else ("all" if len(kb) > len(v1) * 0.6 else "images")
    fits = [c.get("fit") for c in v1]
    W_, H_ = pj["settings"]["width"], pj["settings"]["height"]
    asp = "9:16" if H_ > W_ * 1.2 else ("1:1" if abs(H_ - W_) < 50 else "16:9")
    p["layout"].update(aspect=asp, kenburns=len(kb), fits={f: fits.count(f) for f in set(fits)}, confidence=1.0,
                       evidence=[f"{len(kb)} clip chuyển động chậm, khung {W_}x{H_}"],
                       exec={"motion": mv, "aspect": asp, "fit": max(set(fits), key=fits.count) if fits else "auto"})
    texts = [c for t in tracks if t.get("kind") == "text" for c in t["clips"]]
    qe = (pj.get("meta") or {}).get("quick_edit") or {}
    p["structure"].update(text_clips=len(texts), confidence=0.5,
                          evidence=[f"{len(texts)} chữ trên màn; dựng bởi Quick Edit: {bool(qe)}"],
                          exec={"hook_first": True})
    p["unsupported"] = ["Chữ / đồ họa theo từng cảnh của dự án nguồn không chép sang (nội dung riêng của dự án)"]
    return SP.normalize(p)


# ============================================================================ Gemini (tùy chọn, phải duyệt phí)
def gemini_estimate(path: str) -> dict:
    from . import media
    from .util import api_key, load_config
    info = media.probe(path)
    dur = float(info.get("duration") or 0)
    cfg = load_config()
    model = ((cfg.get("models") or {}).get("gemini") or "gemini (mặc định trong cấu hình)")
    tokens = int(min(dur, 600) * 290)                # ~263 token/giây hình (1 fps) + ~32 token/giây tiếng
    return {"provider": "Google Gemini (cloud)", "model": model, "duration_s": round(dur, 1),
            "data": "bản nhẹ của video (cạnh ngắn 480px, 24fps, tiếng mono 64k) + số đo nhịp",
            "tokens_est": tokens, "cost": "Không xác định chính xác được (tùy gói / bảng giá Google hiện hành)",
            "has_key": bool(api_key("gemini"))}


def analyze_gemini(path: str, out_dir: Path, confirm_paid: bool = False, notes: str = "", progress=None) -> dict:
    """Gemini xem video -> bảng prompt -> preset. BẮT BUỘC confirm_paid. Lỗi thì báo lỗi (không tự chuyển cloud khác)."""
    if not confirm_paid:
        raise LearnError("Gemini là dịch vụ cloud có thể tính phí — cần bạn xác nhận trước (confirm_paid)")
    from . import reference as R
    from .ai_hub import cost
    from .util import load_config
    facts = R.measure(path, Path(out_dir))
    est = gemini_estimate(path)
    cfg = load_config()
    gm = cfg.get("ref_model") or (cfg.get("models") or {}).get("gemini") or "gemini"
    task = cost.PaidTask("gemini", gm, "Học phong cách bằng Gemini (xem video mẫu)", est["data"],
                         f"≈ {est['tokens_est']:,} token video + prompt", estimate=None, warning=est["cost"],
                         max_requests=4)
    with cost.ensure(task):                      # hộp thoại duyệt chi phí chung (Mốc 5)
        board, used = R.analyze(path, facts, Path(out_dir), notes, None, on_progress=progress, allow_fallback=False)
    board["_nguon"] = {"path": str(path), "model": used}
    p = SP.from_board(board, {"kind": "gemini", "path": str(path), "model": used})
    p["engine"] = "gemini"
    sig = analyze_video(path, p["name"], p["video_type"], use_vl=False, use_whisper=False, progress=progress,
                        out_dir=out_dir)                 # số đo tín hiệu (không AI) thay số đo đoán
    for g in ("pacing", "transitions", "color", "music", "layout"):
        p[g] = sig[g]
    return SP.normalize(p)


CLI_ENGINES = ("claude", "codex", "agy")


def analyze_cli(path: str, out_dir: Path, backend: str, notes: str = "", progress=None) -> dict:
    """Claude Code / Codex / Antigravity (tài khoản đã đăng nhập, không phí API): xem ảnh khung hình + lời nói nhận dạng
    trên máy -> bảng prompt -> preset. Nhóm đo được bằng tín hiệu (nhịp, chuyển cảnh, màu, nhạc, bố cục) lấy số đo thật."""
    from . import reference as R
    if backend not in CLI_ENGINES:
        raise LearnError(f"Không hỗ trợ máy phân tích {backend}")
    facts = R.measure(path, Path(out_dir))
    board, used = R.analyze(path, facts, Path(out_dir), notes, None, on_progress=progress, engine=backend)
    board["_nguon"] = {"path": str(path), "model": used}
    p = SP.from_board(board, {"kind": backend, "path": str(path), "model": used})
    p["engine"] = backend
    sig = analyze_video(path, p["name"], p["video_type"], use_vl=False, use_whisper=False, progress=progress,
                        out_dir=out_dir)
    for g in ("pacing", "transitions", "color", "music", "layout"):
        p[g] = sig[g]
    return SP.normalize(p)

