"""Phép kiểm ĐO THẬT trên file video đã dựng (bản nháp xem trước hoặc bản xuất) — QC01/02/03/04/05.

Dùng FFmpeg (blackdetect / freezedetect / ebur128 / silencedetect / giải mã), numpy (độ sáng, độ nét Laplacian,
RMS), YuNet (khuôn mặt, nếu có trong máy). Phép nào không chạy được thì ghi rõ "skipped"/"error" — không bao giờ coi
như đạt. Không gắn nhãn lỗi khẩu hình (lip-sync) vì chưa có bộ đo đủ khả năng xác minh.
"""
from __future__ import annotations

import re
import subprocess
import tempfile
import time
from pathlib import Path

import numpy as np

from .. import project as P
from ..util import find_binary
from .findings import finding
from .probe import probe

try:
    from ..util import CREATE_NO_WINDOW
except Exception:                          # pragma: no cover
    CREATE_NO_WINDOW = 0

SR = 16000
SIL_DB = -50.0
SPEECH_DB = -42.0
LUFS_TOL = 1.0
TP_MAX = -1.0
LEVEL_SPREAD_DB = 6.0
MASK_DB = 6.0
NOISE_FLOOR_DB = -45.0
DARK_LUMA, BRIGHT_LUMA = 0.13, 0.86
BLUR_VAR = 18.0


def _run(cmd, timeout=1800):
    return subprocess.run(cmd, capture_output=True, timeout=timeout, creationflags=CREATE_NO_WINDOW)


def _ff(*a):
    return [find_binary("ffmpeg"), "-hide_banner", "-nostdin", *a]


def _db(x: float) -> float:
    return 20 * np.log10(max(float(x), 1e-9))


# ------------------------------------------------------------------ ánh xạ thời gian -> clip
def base_clip_at(p, t: float):
    for tr in p["tracks"]:
        if tr["kind"] != "video" or tr.get("hidden"):
            continue
        for c in tr["clips"]:
            if c.get("pip"):
                continue
            if float(c["start"]) - 1e-3 <= t < P.clip_end(c) - 1e-3:
                return tr, c
        break
    return None, None


def src_time(c, t: float) -> float:
    return float(c.get("src_in", 0)) + (t - float(c["start"])) * float(c.get("speed", 1.0))


def grab(path: str, t: float, height: int = 360, gray: bool = True):
    fmt = "gray" if gray else "rgb24"
    r = _run(_ff("-v", "error", "-ss", f"{max(t, 0):.3f}", "-i", str(path), "-frames:v", "1",
                 "-vf", f"scale=-2:{height}:flags=area", "-f", "rawvideo", "-pix_fmt", fmt, "-"), timeout=120)
    if r.returncode or not r.stdout:
        return None
    info = probe(path)
    W, H = info.get("width") or 0, info.get("height") or 0
    if not W or not H:
        return None
    w = int(round(W * height / H / 2)) * 2 or 2
    ch = 1 if gray else 3
    n = w * height * ch
    if len(r.stdout) < n:
        # scale=-2 có thể làm tròn khác: suy w từ số byte
        w = len(r.stdout) // (height * ch)
        n = w * height * ch
        if w <= 0:
            return None
    a = np.frombuffer(r.stdout[:n], dtype=np.uint8)
    return a.reshape(height, w) if gray else a.reshape(height, w, 3)


def laplacian_var(g: np.ndarray) -> float:
    f = g.astype(np.float32)
    lap = (-4 * f[1:-1, 1:-1] + f[:-2, 1:-1] + f[2:, 1:-1] + f[1:-1, :-2] + f[1:-1, 2:])
    return float(lap.var())


def pcm(path, start: float | None = None, dur: float | None = None, sr: int = SR):
    a = []
    if start is not None:
        a += ["-ss", f"{max(start, 0):.3f}"]
    if dur is not None:
        a += ["-t", f"{max(dur, 0.01):.3f}"]
    r = _run(_ff("-v", "error", *a, "-i", str(path), "-vn", "-ac", "1", "-ar", str(sr), "-f", "f32le", "-"))
    if r.returncode:
        raise RuntimeError(r.stderr.decode("utf-8", "replace")[-300:])
    return np.frombuffer(r.stdout, dtype=np.float32).copy()


def frames_rms(x: np.ndarray, sr: int = SR, hop: float = 0.05) -> np.ndarray:
    h = max(1, int(sr * hop))
    n = len(x) // h
    if n == 0:
        return np.zeros(0)
    return np.sqrt((x[: n * h].reshape(n, h) ** 2).mean(1) + 1e-12)


# ------------------------------------------------------------------ dựng riêng tiếng (stem) không chuẩn hóa
def render_mix(p: dict, out: Path, roles: set | None = None) -> Path:
    """Dựng TIẾNG timeline ra WAV 16 kHz mono, KHÔNG loudnorm (để trừ được: mix − giọng = nhạc + sfx).
    roles: chỉ giữ clip thuộc nhóm này ("speech" / "music" / "sfx"); None = tất cả."""
    from ..render import Graph, filter_complex_script_flag
    from .static import _role
    q = P.deep(p)
    q["settings"]["loudness"] = None
    if roles is not None:
        for tr in q["tracks"]:
            for c in tr["clips"]:
                if tr["kind"] in ("video", "audio") and c.get("media") and _role(tr, c) not in roles:
                    c["mute"] = True
    g = Graph(q)
    srcs = []
    for tr in g.p["tracks"]:
        if tr["kind"] in ("video", "audio"):
            for c in tr["clips"]:
                if c.get("kind") in ("text", "mg") or not c.get("media"):
                    continue
                m = g.p["media"].get(c["media"], {})
                if m.get("kind") == "image" or not m.get("has_audio"):
                    continue
                srcs.append((c, tr["kind"], g.add_input(c)))
    g.build_audio(srcs)
    cmd = [find_binary("ffmpeg"), "-hide_banner", "-loglevel", "error", "-y"]
    for inp in g.inputs:
        cmd += inp
    with tempfile.TemporaryDirectory(prefix="klacut_qcmix_") as tmp:
        (Path(tmp) / "graph.txt").write_text(";\n".join(g.lines), encoding="utf-8")
        cmd += [filter_complex_script_flag(), "graph.txt", "-map", "[aout]", "-ac", "1", "-ar", str(SR), "-c:a", "pcm_f32le",
                "-t", f"{g.duration:.3f}", str(out)]
        r = subprocess.run(cmd, cwd=tmp, capture_output=True, creationflags=CREATE_NO_WINDOW, timeout=1800)
    if r.returncode:
        raise RuntimeError("Dựng tiếng để đo thất bại: " + r.stderr.decode("utf-8", "replace")[-400:])
    return Path(out)


# ------------------------------------------------------------------ QC01
FULLFRAME_MG = ("diagram", "data_table", "explainer")


def _overlay_start(p, base_track, a: float, b: float):
    """Lớp phủ (đồ họa chữ động, chữ 3D, clip hình ở track trên) bắt đầu ngay trước đoạn tối và còn hiện suốt đoạn:
    (track, clip, start) — khung tối là do đồ họa (vd. mẫu sơ đồ có nền tối), không phải lỗi dựng."""
    if b - a > 1.5:
        return None
    for t in p.get("tracks", []):
        if t is base_track or t.get("hidden"):
            continue
        if t["kind"] not in ("text", "video"):
            continue
        for c in t["clips"]:
            if t["kind"] == "video" and (c.get("pip") or not c.get("media")):
                continue
            if t["kind"] == "text":
                mg = c.get("mg") or {}
                # chỉ cảnh đồ họa PHỦ KÍN khung có nền tối (sơ đồ / bảng số liệu / explainer), không phải chữ nổi
                if c.get("kind") != "mg" or mg.get("template") not in FULLFRAME_MG or mg.get("bg") == "none":
                    continue
            st = float(c.get("start", 0))
            if st - 0.1 <= a <= st + 1.2 and P.clip_end(c) >= b - 0.05:
                return t["id"], c["id"], st
    return None


def check_black_freeze(rep, p, video, scope=None, ss: float = 0.0, has_gap=None):
    r = _run(_ff("-ss", f"{ss:.3f}", *(["-t", f"{float(scope['t1']) - ss + 0.5:.3f}"] if scope and scope.get("t1") else []),
                 "-i", str(video), "-an", "-vf", "blackdetect=d=0.1:pix_th=0.10,freezedetect=n=0.003:d=1.0",
                 "-f", "null", "-"))
    txt = r.stderr.decode("utf-8", "replace")
    if r.returncode:
        raise RuntimeError(txt[-300:])
    black = [(float(a) + ss, float(b) + ss) for a, b in re.findall(r"black_start:([\d.]+)\s+black_end:([\d.]+)", txt)]
    fs = [float(x) + ss for x in re.findall(r"freeze_start:\s*([\d.]+)", txt)]
    fe = [float(x) + ss for x in re.findall(r"freeze_end:\s*([\d.]+)", txt)]
    D = P.timeline_duration(p)
    freeze = list(zip(fs, fe + [D] * (len(fs) - len(fe))))
    from ..quickedit.finish import measure as src_measure
    for a, b in black:
        mid = (a + b) / 2
        tr, c = base_clip_at(p, mid)
        if c is None:
            if has_gap and has_gap(a, b):
                continue
            rep.add(finding("QC01", "black_frames", "ERROR", "verified", "Khung đen ngoài ý muốn (không có hình)",
                            t0=a, t1=b, evidence=f"blackdetect: đen {b - a:.2f}s; không có clip hình tại {mid:.2f}s",
                            fix="Lấp khoảng trống bằng clip / kéo clip lại"))
            continue
        m = p["media"].get(c.get("media")) or {}
        tri = c.get("trans_in") or {}
        prev_adj = any(abs(P.clip_end(x) - float(c["start"])) < 0.05 for x in tr["clips"] if x is not c)
        # đen do chủ ý CHỈ khi: hiện dần từ đen (clip đầu / sau khoảng trống, hoặc kiểu chuyển qua đen) hay fade in/out,
        # và đen không dài hơn hiệu ứng. Chuyển cảnh hòa trộn giữa 2 clip (x_fade…) không bao giờ tạo khung đen.
        allow = 0.0
        if tri.get("kind") and (not prev_adj or "black" in str(tri["kind"])) and a <= float(c["start"]) + 0.3:
            allow = float(tri.get("duration", 0.5))
        if float(c.get("fade_in", 0)) > 0 and a <= float(c["start"]) + 0.3:
            allow = max(allow, float(c["fade_in"]))
        if float(c.get("fade_out", 0)) > 0 and b >= P.clip_end(c) - 0.3:
            allow = max(allow, float(c["fade_out"]))
        if allow > 0 and (b - a) <= allow + 0.15:
            rep.add(finding("QC01", "black_fade", "INFO", "verified", "Khung đen ngắn do hiệu ứng mờ dần (chủ ý)",
                            t0=a, t1=b, track=tr["id"], clip=c["id"], evidence=f"đen {b - a:.2f}s tại chuyển cảnh/fade"))
            continue
        ov = _overlay_start(p, tr, a, b)
        if ov is not None:
            rep.add(finding("QC01", "black_overlay", "INFO", "threshold", "Khung tối do đồ họa phủ kín khung (chủ ý)",
                            t0=a, t1=b, track=ov[0], clip=ov[1],
                            evidence=f"tối {b - a:.2f}s ngay khi đồ họa {ov[1]} hiện ({ov[2]:.2f}s)",
                            threshold="lớp đồ họa / chữ phía trên bắt đầu ≤ 1,2 s trước đoạn tối và còn hiện"))
            continue
        sm = src_measure(m["path"], src_time(c, mid)) if m.get("path") and Path(m["path"]).exists() else None
        if sm is not None and sm["luma"] < 0.10:
            rep.add(finding("QC01", "dark_source", "INFO", "threshold", "Cảnh rất tối — nguồn gốc cũng tối (có thể chủ ý)",
                            t0=a, t1=b, track=tr["id"], clip=c["id"],
                            evidence=f"bản dựng đen {b - a:.2f}s; nguồn tại {src_time(c, mid):.2f}s độ sáng {sm['luma']:.2f}",
                            threshold="độ sáng nguồn < 0,10 → coi là cảnh tối có chủ đích"))
        else:
            rep.add(finding("QC01", "black_frames", "ERROR", "verified", "Khung đen trong clip — nguồn KHÔNG tối (lỗi dựng/giải mã)",
                            t0=a, t1=b, track=tr["id"], clip=c["id"],
                            evidence=f"đen {b - a:.2f}s; nguồn sáng {sm['luma']:.2f}" if sm else f"đen {b - a:.2f}s; không đo được nguồn",
                            confidence=0.9 if sm else 0.6, fix="Kiểm tra file nguồn / dựng lại đoạn này"))
    for a, b in freeze:
        mid = (a + min(b, a + 3)) / 2
        tr, c = base_clip_at(p, mid)
        if c is None:
            continue
        m = p["media"].get(c.get("media")) or {}
        if m.get("kind") == "image" or float(c.get("speed", 1)) < 0.2:
            continue
        if b >= P.clip_end(c) - 0.05 and a >= P.clip_end(c) - 1.2:
            continue                                      # giữ khung cuối khi chuyển cảnh
        s1, s2 = src_time(c, a + 0.2), src_time(c, min(b, P.clip_end(c)) - 0.2)
        f1 = grab(m["path"], s1, 96) if m.get("path") and Path(m["path"]).exists() else None
        f2 = grab(m["path"], s2, 96) if f1 is not None else None
        if f1 is not None and f2 is not None and f1.shape == f2.shape:
            diff = float(np.abs(f1.astype(np.float32) - f2.astype(np.float32)).mean() / 255)
            if diff < 0.006:
                rep.add(finding("QC01", "static_source", "INFO", "threshold", "Hình đứng yên — nguồn gốc cũng tĩnh",
                                t0=a, t1=b, track=tr["id"], clip=c["id"], evidence=f"đứng {b - a:.2f}s; nguồn khác biệt {diff:.4f}"))
                continue
            rep.add(finding("QC01", "freeze", "ERROR", "verified", "Đứng hình bất thường (nguồn có chuyển động)",
                            t0=a, t1=b, track=tr["id"], clip=c["id"],
                            evidence=f"freezedetect: đứng {b - a:.2f}s; nguồn khác biệt {diff:.4f} (có chuyển động)",
                            fix="Dựng lại đoạn này / kiểm tra codec nguồn"))
        else:
            rep.add(finding("QC01", "freeze", "WARNING", "threshold", "Đứng hình — không đo được nguồn để so",
                            t0=a, t1=b, track=tr["id"], clip=c["id"], evidence=f"freezedetect: đứng {b - a:.2f}s",
                            confidence=0.5, fix="Xem lại đoạn này"))
    rep.ran("Khung đen / đứng hình (blackdetect, freezedetect + so với nguồn)", "QC01")


def check_decode(rep, video, final: bool):
    r = _run(_ff("-v", "error", "-i", str(video), "-f", "null", "-"))
    errs = [x for x in r.stderr.decode("utf-8", "replace").splitlines() if x.strip()]
    if r.returncode or errs:
        rep.add(finding("QC01", "decode", "BLOCKER" if final else "ERROR", "verified", "File dựng có lỗi giải mã",
                        evidence="; ".join(errs[:3])[:400] or f"ffmpeg mã lỗi {r.returncode}",
                        fix="Xuất lại; nếu lặp lại, đổi bộ mã hóa sang x264"))
    rep.ran("Giải mã toàn bộ file", "QC01")


# ------------------------------------------------------------------ QC02
def check_picture(rep, p, video, scope=None, draft=False):
    info = probe(video)
    W, H = int(p["settings"]["width"]), int(p["settings"]["height"])
    ew, eh = (W, H) if not draft else (max(2, int(round(W / 4)) * 2), max(2, int(round(H / 4)) * 2))
    ow, oh = info.get("width"), info.get("height")
    if not draft and (ow, oh) != (W, H):
        rep.add(finding("QC08", "resolution", "ERROR", "verified", "Độ phân giải file khác cài đặt dự án",
                        evidence=f"file {ow}x{oh}, dự án {W}x{H}", fix="Xuất lại với đúng cài đặt"))
    if draft and ow and oh and abs(ow / oh - W / H) > 0.01:
        rep.add(finding("QC02", "aspect", "ERROR", "verified", "Tỷ lệ khung bản dựng khác dự án",
                        evidence=f"file {ow}x{oh} ({ow / oh:.3f}), dự án {W}x{H} ({W / H:.3f})", fix="Dựng lại"))
    sar = info.get("sar") or "1:1"
    if sar not in ("1:1", "0:1", "N/A"):
        rep.add(finding("QC02", "stretched", "ERROR", "verified", "Điểm ảnh không vuông (SAR) — hình bị kéo méo khi phát",
                        evidence=f"sample_aspect_ratio = {sar}", fix="Xuất lại (bộ dựng luôn đặt SAR 1:1)"))
    vt = [t for t in p["tracks"] if t["kind"] == "video" and not t.get("hidden")]
    clips = [c for c in (vt[0]["clips"] if vt else []) if not c.get("pip")]
    if scope and scope.get("t0") is not None:
        a, b = float(scope["t0"]), float(scope.get("t1") or 1e9)
        clips = [c for c in clips if P.clip_end(c) >= a and float(c["start"]) <= b]
    n_ok = 0
    for c in clips:
        t = float(c["start"]) + P.clip_duration(c) * 0.5
        g = grab(video, t, 360)
        if g is None:
            continue
        n_ok += 1
        lum = float(g.mean() / 255)
        clip_hi = float((g >= 250).mean())
        lv = laplacian_var(g)
        m = p["media"].get(c.get("media")) or {}
        if lum < DARK_LUMA:
            rep.add(finding("QC02", "underexposed", "WARNING", "threshold", "Cảnh thiếu sáng", t0=c["start"], t1=P.clip_end(c),
                            track=vt[0]["id"], clip=c["id"], evidence=f"độ sáng trung bình {lum:.2f} tại {t:.2f}s",
                            measured=round(lum, 3), threshold=f"≥ {DARK_LUMA}", confidence=0.7,
                            fix="Tăng sáng (Màu → brightness) nếu không chủ ý"))
        elif lum > BRIGHT_LUMA or clip_hi > 0.25:
            rep.add(finding("QC02", "overexposed", "WARNING", "threshold", "Cảnh quá sáng / cháy sáng", t0=c["start"],
                            t1=P.clip_end(c), track=vt[0]["id"], clip=c["id"],
                            evidence=f"độ sáng {lum:.2f}, {clip_hi:.0%} điểm ảnh cháy trắng tại {t:.2f}s",
                            measured={"luma": round(lum, 3), "clipped": round(clip_hi, 3)},
                            threshold=f"độ sáng ≤ {BRIGHT_LUMA}, điểm cháy ≤ 25%", confidence=0.7, fix="Giảm sáng"))
        if lv < BLUR_VAR and lum > 0.08 and m.get("kind") != "image":
            rep.add(finding("QC02", "blur", "WARNING", "threshold", "Cảnh có thể bị mờ / mất nét", t0=c["start"],
                            t1=P.clip_end(c), track=vt[0]["id"], clip=c["id"],
                            evidence=f"phương sai Laplacian {lv:.1f} (khung 360p tại {t:.2f}s)", measured=round(lv, 1),
                            threshold=f"≥ {BLUR_VAR}", confidence=0.55,
                            fix="Thay bằng đoạn nét hơn (Quick Edit → Thay cảnh)"))
    rep.ran("Độ sáng / độ nét / tỷ lệ / kéo méo (khung giữa mỗi cảnh)", "QC02", "ok" if n_ok or not clips else "error",
            f"đo {n_ok}/{len(clips)} cảnh")


def check_shake(rep, p, qe_analysis: dict | None):
    """Rung: dùng số đo rung (jitter) THẬT của bước phân tích Quick Edit nếu có (không đo lại)."""
    meta = (p.get("meta") or {}).get("quick_edit") or {}
    scenes = meta.get("scenes") or []
    if not qe_analysis or not scenes:
        rep.ran("Rung hình (theo phân tích Quick Edit)", "QC02", "skipped",
                "không có số đo rung của Quick Edit cho dự án này")
        return
    vt = next((t for t in p["tracks"] if t["kind"] == "video"), None)
    by = {c["id"]: c for c in (vt["clips"] if vt else [])}
    n = 0
    for sc in scenes:
        a = qe_analysis.get(sc.get("asset") or "") or {}
        c = by.get(sc.get("clip"))
        if not c or not a.get("segments"):
            continue
        n += 1
        s0, s1 = float(c.get("src_in", 0)), float(c.get("src_out", 0))
        segs = [s for s in a["segments"] if float(s.get("end", 0)) > s0 and float(s.get("start", 0)) < s1]
        if any("rung" in " ".join(s.get("bad") or []).lower() for s in segs):
            rep.add(finding("QC02", "shake", "WARNING", "threshold", "Cảnh rung (theo phân tích nguồn)",
                            t0=c["start"], t1=P.clip_end(c), track=vt["id"], clip=c["id"],
                            evidence="phân tích Quick Edit gắn cờ rung cho đoạn nguồn này", confidence=0.7,
                            fix="Thay bằng đoạn ổn định hơn"))
    rep.ran("Rung hình (theo phân tích Quick Edit)", "QC02", "ok", f"{n} cảnh có số đo")


def check_reframe(rep, p, scope=None):
    """Cắt mất chủ thể khi reframe: khuôn mặt (YuNet) trên khung NGUỒN có nằm trong vùng crop của fit=cover không."""
    from ..quickedit import deep as DP
    if DP.yunet_path() is None:
        rep.ran("Chủ thể bị cắt khi reframe (khuôn mặt)", "QC02", "skipped", "máy không có model YuNet — không đo")
        return
    W, H = int(p["settings"]["width"]), int(p["settings"]["height"])
    n = 0
    for tr in p["tracks"]:
        if tr["kind"] != "video" or tr.get("hidden"):
            continue
        for c in tr["clips"]:
            m = p["media"].get(c.get("media")) or {}
            if c.get("pip") or c.get("fit", "cover") != "cover" or m.get("kind") not in ("video", "image"):
                continue
            if scope and scope.get("t0") is not None and (P.clip_end(c) < float(scope["t0"]) or
                                                         float(c["start"]) > float(scope.get("t1") or 1e9)):
                continue
            sw, sh = int(m.get("width") or 0), int(m.get("height") or 0)
            if (m.get("rotation") or 0) in (90, 270, -90):
                sw, sh = sh, sw
            if not sw or not sh or abs(sw / sh - W / H) < 0.05 or not Path(m.get("path", "")).exists():
                continue
            st = src_time(c, float(c["start"]) + P.clip_duration(c) / 2) if m["kind"] == "video" else 0.0
            frs = DP._frames_bgr(m["path"], [st], 640)
            if not frs:
                continue
            fr = frs[0]
            fh, fw = fr.shape[:2]
            faces = [f for f in DP.detect_faces(fr) if f[2] * f[3] / (fw * fh) >= 0.004]
            n += 1
            if not faces:
                continue
            zoom = max(1.0, float(c.get("zoom", 1.0)))
            s = max(W / fw, H / fh) * zoom
            cw, ch = W / s, H / s
            fx, fy = float(c.get("focus_x", 0.5)), float(c.get("focus_y", 0.5))
            x0, y0 = (fw - cw) * fx, (fh - ch) * fy
            cut = []
            for (x, y, w, h, sc) in faces:
                ix = max(0.0, min(x + w, x0 + cw) - max(x, x0))
                iy = max(0.0, min(y + h, y0 + ch) - max(y, y0))
                inside = ix * iy / max(w * h, 1)
                if inside < 0.75:
                    cut.append((x, y, w, h, sc, inside))
            if cut:
                x, y, w, h, sc, inside = max(cut, key=lambda f: f[2] * f[3])
                nfx = min(1.0, max(0.0, (x + w / 2 - cw / 2) / max(fw - cw, 1e-6))) if fw > cw + 1 else 0.5
                nfy = min(1.0, max(0.0, (y + h / 2 - ch / 2) / max(fh - ch, 1e-6))) if fh > ch + 1 else 0.5
                rep.add(finding("QC02", "subject_cut", "WARNING", "ai", "Khuôn mặt bị cắt khỏi khung khi reframe",
                                t0=c["start"], t1=P.clip_end(c), track=tr["id"], clip=c["id"],
                                evidence=f"YuNet: mặt (điểm {sc:.2f}) chỉ {inside:.0%} nằm trong vùng crop",
                                measured={"faces": len(faces), "inside": round(inside, 2)}, threshold="≥ 75% mặt trong khung",
                                confidence=round(min(0.95, sc), 2), fix=f"Dời tâm khung về mặt (focus {nfx:.2f}, {nfy:.2f})",
                                autofix={"op": "reframe_focus", "safe": False, "clip": c["id"], "focus_x": round(nfx, 3),
                                         "focus_y": round(nfy, 3), "affects": [c["id"]]}))
    rep.ran("Chủ thể bị cắt khi reframe (khuôn mặt)", "QC02", "ok", f"đo {n} clip")


# ------------------------------------------------------------------ QC03 / QC04
def _ebur(video) -> dict:
    r = _run(_ff("-nostats", "-i", str(video), "-vn", "-filter_complex", "ebur128=peak=true", "-f", "null", "-"))
    txt = r.stderr.decode("utf-8", "replace")
    summ = txt[txt.rfind("Summary:"):] if "Summary:" in txt else ""
    mi = re.search(r"I:\s*(-?[\d.]+|-inf)\s*LUFS", summ)
    mt = re.search(r"True peak:\s*Peak:\s*(-?[\d.]+|-inf)\s*dBFS", summ, re.S)
    f = lambda m: None if not m or m.group(1) == "-inf" else float(m.group(1))
    if not summ:
        raise RuntimeError("ebur128 không trả kết quả: " + txt[-200:])
    return {"I": f(mi), "TP": f(mt)}


def audible_intervals(p) -> list[tuple[float, float, dict, dict]]:
    from .static import _audible
    out = []
    for tr in p["tracks"]:
        if tr["kind"] not in ("video", "audio"):
            continue
        for c in tr["clips"]:
            if "src_in" in c and _audible(p, tr, c):
                out.append((float(c["start"]), P.clip_end(c), tr, c))
    return out


def check_audio(rep, p, video, tmpdir: Path, scope=None):
    from .static import _role
    info = probe(video)
    D = P.timeline_duration(p)
    aud = audible_intervals(p)
    if not info.get("audio"):
        if aud:
            rep.add(finding("QC03", "no_audio", "BLOCKER", "verified", "File dựng KHÔNG có âm thanh dù timeline có tiếng",
                            evidence=f"{len(aud)} clip có tiếng trên timeline; ffprobe: không có audio stream",
                            fix="Dựng lại; kiểm tra track tắt tiếng"))
        rep.ran("Âm thanh (mức, đỉnh, mất tiếng, nhiễu, che lời)", "QC03")
        return
    lv = _ebur(video)
    tgt = p["settings"].get("loudness")
    if lv["TP"] is not None and lv["TP"] > TP_MAX:
        rep.add(finding("QC03", "clipping", "ERROR", "verified", "Đỉnh âm thanh vượt ngưỡng — nguy cơ vỡ tiếng (clipping)",
                        evidence=f"true peak {lv['TP']:.1f} dBTP", measured=lv, threshold=f"≤ {TP_MAX} dBTP",
                        fix="Bật chuẩn hóa âm lượng dự án (-14 LUFS, đỉnh -1,5 dBTP)",
                        autofix={"op": "set_loudness", "safe": True, "lufs": -14.0, "affects": ["settings"]}
                        if tgt is None else None))
    if lv["I"] is None:
        if aud:
            rep.add(finding("QC03", "silent_output", "BLOCKER", "verified", "Bản dựng hoàn toàn im lặng",
                            evidence="ebur128: -inf LUFS", fix="Kiểm tra mute/âm lượng"))
    elif tgt is not None and abs(lv["I"] - float(tgt)) > LUFS_TOL and D >= 3:
        rep.add(finding("QC03", "loudness", "WARNING", "threshold", "Âm lượng tổng lệch mục tiêu",
                        evidence=f"{lv['I']:.1f} LUFS, mục tiêu {float(tgt):.1f}", measured=lv,
                        threshold=f"±{LUFS_TOL} LU", fix="Xuất lại (bộ trộn tự chuẩn hóa); kiểm tra đoạn quá ngắn / quá ồn"))
    elif tgt is None and (lv["I"] > -9 or lv["I"] < -24):
        rep.add(finding("QC03", "loudness", "WARNING", "threshold", "Âm lượng tổng quá " + ("lớn" if lv["I"] > -9 else "nhỏ"),
                        evidence=f"{lv['I']:.1f} LUFS (dự án tắt chuẩn hóa)", measured=lv, threshold="-24…-9 LUFS",
                        fix="Bật chuẩn hóa -14 LUFS",
                        autofix={"op": "set_loudness", "safe": True, "lufs": -14.0, "affects": ["settings"]}))
    # mất tiếng ngoài ý muốn: im lặng trong khi timeline có clip phát tiếng mà nguồn KHÔNG im
    r = _run(_ff("-i", str(video), "-vn", "-af", f"silencedetect=noise={SIL_DB}dB:d=0.7", "-f", "null", "-"))
    txt = r.stderr.decode("utf-8", "replace")
    st = [float(x) for x in re.findall(r"silence_start:\s*(-?[\d.]+)", txt)]
    en = [float(x) for x in re.findall(r"silence_end:\s*(-?[\d.]+)", txt)]
    sil = list(zip(st, en + [D] * (len(st) - len(en))))
    for a, b in sil:
        a = max(a, 0.0)
        for s, e, tr, c in aud:
            lo, hi = max(a, s), min(b, e)
            if hi - lo < 0.7:
                continue
            m = p["media"][c["media"]]
            try:
                x = pcm(m["path"], src_time(c, lo), (hi - lo) * float(c.get("speed", 1)))
            except RuntimeError:
                continue
            lvl = _db(np.sqrt((x ** 2).mean() + 1e-12)) + _db(max(float(c.get("volume", 1)), 1e-6))
            if lvl > SIL_DB + 8:
                rep.add(finding("QC03", "audio_dropout", "ERROR", "verified", "Mất tiếng ngoài ý muốn",
                                t0=lo, t1=hi, track=tr["id"], clip=c["id"],
                                evidence=f"bản dựng im lặng {hi - lo:.2f}s, nguồn tại đó {lvl:.0f} dBFS (có tiếng)",
                                threshold=f"im lặng < {SIL_DB} dB", fix="Kiểm tra mute/âm lượng clip; dựng lại"))
                break
    has_speech = any(_role(tr, c) == "speech" for _, _, tr, c in aud)
    if has_speech:
        for a, b in sil:
            if b - a >= 2.5 and a > 1.0 and b < D - 1.0 and not any(min(b, e) - max(a, s) > 0.3 for s, e, _, _ in aud):
                rep.add(finding("QC04", "long_silence", "WARNING", "threshold", "Khoảng lặng dài giữa video",
                                t0=a, t1=b, evidence=f"im lặng {b - a:.1f}s, không có clip tiếng", threshold="< 2,5 s",
                                fix="Thêm nhạc nền / rút ngắn đoạn"))
    # mức giọng từng clip, vỡ tiếng nguồn, nhiễu nền
    speech = [(s, e, tr, c) for s, e, tr, c in aud if _role(tr, c) == "speech"]
    if scope and scope.get("t0") is not None:
        a0, b0 = float(scope["t0"]), float(scope.get("t1") or 1e9)
        speech_sc = [x for x in speech if x[1] >= a0 and x[0] <= b0]
    else:
        speech_sc = speech
    levels = []
    for s, e, tr, c in speech[:80]:
        m = p["media"][c["media"]]
        try:
            x = pcm(m["path"], float(c["src_in"]), float(c["src_out"]) - float(c["src_in"]), sr=48000)
        except RuntimeError:
            continue
        if len(x) < 4800:
            continue
        fr = frames_rms(x, 48000)
        act = fr[fr > 10 ** (SPEECH_DB / 20)]
        if len(act) < 5:
            continue
        lvl = _db(np.sqrt((act ** 2).mean())) + _db(max(float(c.get("volume", 1)), 1e-6))
        levels.append((lvl, s, e, tr, c))
        if (s, e, tr, c) in speech_sc:
            clipped = float((np.abs(x) >= 0.999).mean())
            if clipped > 0.001:
                rep.add(finding("QC03", "source_clipping", "WARNING", "verified", "Âm nguồn đã bị vỡ (clipping) từ lúc ghi",
                                t0=s, t1=e, track=tr["id"], clip=c["id"], evidence=f"{clipped:.2%} mẫu chạm 0 dBFS",
                                threshold="≤ 0,1%", fix="Không sửa được bằng gain — thay đoạn khác / thu lại"))
            floor = _db(np.percentile(fr, 10))
            peak = _db(np.percentile(fr, 95))
            if floor > NOISE_FLOOR_DB and peak - floor < 20:
                rep.add(finding("QC03", "noise", "WARNING", "threshold", "Tiếng nền / rè cao so với lời",
                                t0=s, t1=e, track=tr["id"], clip=c["id"],
                                evidence=f"nền {floor:.0f} dBFS, lời {peak:.0f} dBFS (chênh {peak - floor:.0f} dB)",
                                threshold=f"nền ≤ {NOISE_FLOOR_DB} dBFS hoặc chênh ≥ 20 dB", confidence=0.7,
                                fix="Lọc ồn trong Voice Studio / thay đoạn"))
    if len(levels) >= 3:
        med = float(np.median([x[0] for x in levels]))
        for lvl, s, e, tr, c in levels:
            if (s, e, tr, c) not in speech_sc:
                continue
            dv = lvl - med
            if abs(dv) > LEVEL_SPREAD_DB:
                vol = float(c.get("volume", 1.0))
                gain = 10 ** (-dv / 20)
                gain = min(2.0, max(0.5, gain))                    # giới hạn an toàn ±6 dB
                rep.add(finding("QC03", "level_uneven", "WARNING", "threshold",
                                "Giọng clip này " + ("to" if dv > 0 else "nhỏ") + " hơn các đoạn khác",
                                t0=s, t1=e, track=tr["id"], clip=c["id"],
                                evidence=f"mức lời {lvl:.1f} dBFS, trung vị {med:.1f} dBFS (lệch {dv:+.1f} dB)",
                                measured=round(dv, 1), threshold=f"±{LEVEL_SPREAD_DB} dB",
                                fix=f"Chỉnh âm lượng clip {vol:.2f} → {min(2.0, vol * gain):.2f} (trong giới hạn ±6 dB)",
                                autofix={"op": "gain_clip", "safe": True, "clip": c["id"],
                                         "volume": round(min(2.0, vol * gain), 3), "from": vol, "affects": [c["id"]]}))
    # nhạc che lời + phụ đề khớp lời: so stem giọng với mix (không loudnorm)
    music = [x for x in aud if _role(x[2], x[3]) != "speech"]
    caps = p["captions"]["items"]
    if speech and (music or caps):
        sp = pcm(render_mix(p, tmpdir / "qc_speech.wav", {"speech"}))
        sp_r = frames_rms(sp)
        act = sp_r > 10 ** (SPEECH_DB / 20)
        if music:
            mx = pcm(render_mix(p, tmpdir / "qc_mix.wav"))
            n = min(len(sp), len(mx))
            res_r = frames_rms(mx[:n] - sp[:n])
            k = min(len(sp_r), len(res_r))
            win = np.where(act[:k])[0]
            if len(win) >= 10:
                ratio = 20 * np.log10(sp_r[win] / np.maximum(res_r[win], 1e-9))
                bad = float((ratio < MASK_DB).mean())
                if bad > 0.25:
                    t_bad = win[ratio < MASK_DB] * 0.05
                    mus = [x for x in music if x[2]["kind"] == "audio"]
                    c0 = mus[0][3] if mus else None
                    rep.add(finding("QC03", "music_masking", "WARNING", "verified", "Nhạc / tiếng nền che lời thoại",
                                    t0=float(t_bad.min()), t1=float(t_bad.max()), track=mus[0][2]["id"] if mus else None,
                                    clip=c0["id"] if c0 else None,
                                    evidence=f"{bad:.0%} thời gian có lời: lời chỉ hơn nền < {MASK_DB} dB (trung vị "
                                    f"{float(np.median(ratio)):.1f} dB)", measured=round(bad, 3),
                                    threshold=f"lời > nền {MASK_DB} dB ở ≥ 75% thời gian",
                                    fix="Giảm âm lượng nhạc nền 30% (cần duyệt — đổi bản phối)",
                                    autofix={"op": "gain_clip", "safe": False, "clip": c0["id"],
                                             "volume": round(float(c0.get("volume", 1)) * 0.7, 3),
                                             "from": float(c0.get("volume", 1)), "affects": [c0["id"]]} if c0 else None))
        for i, it in enumerate(caps):
            s, e = float(it["start"]), float(it["end"])
            if e - s < 0.6:
                continue
            if scope and scope.get("t0") is not None and (e < float(scope["t0"]) or s > float(scope.get("t1") or 1e9)):
                continue
            a, b = int(s / 0.05), int(e / 0.05)
            seg = act[a:b]
            if len(seg) and float(seg.mean()) < 0.3:
                rep.add(finding("QC04", "caption_no_speech", "WARNING", "threshold", "Phụ đề hiện khi KHÔNG có lời nói",
                                t0=s, t1=e, track="captions", clip=f"cap{i}",
                                evidence=f"chỉ {float(seg.mean()):.0%} thời gian hiện chữ có tiếng nói (stem giọng)",
                                threshold="≥ 30%", confidence=0.7, fix="Kiểm tra mốc phụ đề / nguồn lời"))
    rep.ran("Âm thanh (mức, đỉnh, mất tiếng, nhiễu, che lời)", "QC03")
    rep.ran("Đồng bộ lời ↔ phụ đề (stem giọng)", "QC04", "ok" if speech and caps else "skipped",
            "" if speech and caps else "không có cặp lời + phụ đề để đối chiếu")
    rep.ran("Khẩu hình (lip-sync)", "QC04", "skipped", "chưa có bộ đo khẩu hình đủ khả năng xác minh — KHÔNG kết luận")


def check_text_faces(rep, p, video, scope=None):
    """QC05: chữ / phụ đề che khuôn mặt (YuNet trên khung bản dựng + mặt nạ lớp chữ)."""
    from ..quickedit import deep as DP
    from ..smartscene.qc import render_text_frames
    from .static import text_layer_times
    if DP.yunet_path() is None:
        rep.ran("Chữ che khuôn mặt", "QC05", "skipped", "máy không có model YuNet — không đo")
        return
    pts = text_layer_times(p, scope)[:24]
    if not pts:
        rep.ran("Chữ che khuôn mặt", "QC05", "ok", "không có chữ")
        return
    frames, (w, h) = render_text_frames(p, [x[0] for x in pts], scale=0.5)
    n = 0
    for (t, trk, cid), (_t, mk) in zip(pts, frames):
        if mk is None or not mk.any():
            continue
        fr = DP._frames_bgr(str(video), [t], h)
        if not fr:
            continue
        img = fr[0]
        if img.shape[0] != mk.shape[0] or abs(img.shape[1] - mk.shape[1]) > 2:
            continue
        n += 1
        for (x, y, fw, fh, sc) in DP.detect_faces(img):
            x0, y0 = int(max(0, x)), int(max(0, y))
            x1, y1 = int(min(mk.shape[1], x + fw)), int(min(mk.shape[0], y + fh))
            if x1 <= x0 or y1 <= y0 or fw * fh < 0.004 * w * h:
                continue
            cov = float(mk[y0:y1, x0:x1].mean())
            if cov > 0.12:
                rep.add(finding("QC05", "text_on_face", "WARNING", "ai", "Chữ / phụ đề che khuôn mặt", t0=t, track=trk,
                                clip=cid, evidence=f"YuNet: mặt (điểm {sc:.2f}) bị chữ che {cov:.0%} diện tích",
                                threshold="≤ 12% diện tích mặt", confidence=round(min(0.9, sc), 2),
                                fix="Đổi vị trí phụ đề (trên / giữa / dưới) cho đoạn này"))
                break
    rep.ran("Chữ che khuôn mặt", "QC05", "ok", f"đo {n} khung")


def run_all(rep, p, video, *, final: bool, draft: bool, scope=None, qe_analysis=None, has_gap=None):
    v = Path(video)
    ss = max(0.0, float(scope["t0"]) - 0.5) if scope and scope.get("t0") is not None else 0.0
    with tempfile.TemporaryDirectory(prefix="klacut_qc_") as tmp:
        steps = [("Giải mã toàn bộ file", "QC01", lambda: check_decode(rep, v, final)),
                 ("Khung đen / đứng hình", "QC01", lambda: check_black_freeze(rep, p, v, scope, ss, has_gap)),
                 ("Độ sáng / độ nét", "QC02", lambda: check_picture(rep, p, v, scope, draft)),
                 ("Rung hình", "QC02", lambda: check_shake(rep, p, qe_analysis)),
                 ("Chủ thể bị cắt khi reframe", "QC02", lambda: check_reframe(rep, p, scope)),
                 ("Âm thanh", "QC03", lambda: check_audio(rep, p, v, Path(tmp), scope)),
                 ("Chữ che khuôn mặt", "QC05", lambda: check_text_faces(rep, p, v, scope))]
        for name, qc, fn in steps:
            t0 = time.time()
            try:
                fn()
            except Exception as e:                       # phép đo hỏng -> QC_LOI, không coi là đạt
                rep.ran(name, qc, "error", f"{type(e).__name__}: {e}", time.time() - t0)
